"""Research module — user-directed evidence collection.

Research runs are created explicitly by the user. Steps and evidence are
recorded with provenance so every conclusion remains traceable to its
source. The system does not generate reports autonomously.
"""

from datetime import datetime
from typing import Annotated, Any
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy import text

from satori.auth import AuthenticatedRequest, get_request_context
from satori.schemas import (
    ResearchEvidenceCreate,
    ResearchReportCreate,
    ResearchRunCreate,
    ResearchStepCreate,
)

router = APIRouter(prefix="/api/v1/research", tags=["research"])


def _require_active_user(request: AuthenticatedRequest) -> AuthenticatedRequest:
    if request.workspace_id is None:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="X-Workspace-ID header is required",
        )
    return request


@router.get("", tags=["research"])
def list_research_runs(
    request: Annotated[AuthenticatedRequest, Depends(get_request_context)],
    limit: Annotated[int, Query(ge=1, le=100)] = 50,
    offset: Annotated[int, Query(ge=0, le=10_000)] = 0,
) -> dict[str, Any]:
    """List research runs visible in the current workspace."""
    _require_active_user(request)
    rows = request.connection.execute(
        text(
            """
            SELECT
                rr.id,
                rr.title,
                rr.objective,
                rr.scope,
                rr.status,
                rr.created_at,
                rr.completed_at,
                rr.created_by,
                au.display_name AS created_by_name
            FROM osint.research_runs AS rr
            JOIN osint.app_users AS au ON au.id = rr.created_by
            WHERE rr.workspace_id = :workspace_id
            ORDER BY rr.created_at DESC
            LIMIT :limit OFFSET :offset
            """
        ),
        {
            "workspace_id": request.workspace_id,
            "limit": limit,
            "offset": offset,
        },
    ).mappings().all()

    return {
        "workspace_id": str(request.workspace_id),
        "count": len(rows),
        "items": [
            {
                "research_id": str(row["id"]),
                "title": row["title"],
                "objective": row["objective"],
                "scope": row["scope"],
                "status": row["status"],
                "created_at": row["created_at"].isoformat(),
                "completed_at": row["completed_at"].isoformat()
                if row["completed_at"] else None,
                "created_by": str(row["created_by"]),
                "created_by_name": row["created_by_name"],
            }
            for row in rows
        ],
    }


@router.post("", tags=["research"])
def create_research_run(
    payload: ResearchRunCreate,
    request: Annotated[AuthenticatedRequest, Depends(get_request_context)],
) -> dict[str, Any]:
    """Create a new research run (user-directed)."""
    _require_active_user(request)

    row = request.connection.execute(
        text(
            """
            INSERT INTO osint.research_runs (
                workspace_id, created_by, title, objective,
                scope, status
            )
            VALUES (
                :workspace_id, :created_by, :title, :objective,
                :scope, 'open'
            )
            RETURNING id, created_at
            """
        ),
        {
            "workspace_id": request.workspace_id,
            "created_by": request.user_id,
            "title": payload.title.strip(),
            "objective": payload.objective.strip(),
            "scope": str(payload.scope),
        },
    ).mappings().first()

    return {
        "research_id": str(row["id"]),
        "status": "open",
        "created_at": row["created_at"].isoformat(),
        "note": "Research run is open. Add steps and evidence explicitly.",
    }


@router.get("/{research_id}", tags=["research"])
def get_research_run(
    research_id: UUID,
    request: Annotated[AuthenticatedRequest, Depends(get_request_context)],
) -> dict[str, Any]:
    """Get a research run with its steps and evidence."""
    _require_active_user(request)

    run = request.connection.execute(
        text(
            """
            SELECT
                rr.id, rr.title, rr.objective, rr.scope, rr.status,
                rr.created_at, rr.completed_at, rr.created_by
            FROM osint.research_runs AS rr
            WHERE rr.id = :research_id
              AND rr.workspace_id = :workspace_id
            """
        ),
        {"research_id": research_id, "workspace_id": request.workspace_id},
    ).mappings().first()

    if run is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Research run not found",
        )

    steps = request.connection.execute(
        text(
            """
            SELECT
                id, step_key, title, description, status, result_summary,
                created_at
            FROM osint.research_steps
            WHERE research_run_id = :research_id
            ORDER BY step_key
            """
        ),
        {"research_id": research_id},
    ).mappings().all()

    evidence = request.connection.execute(
        text(
            """
            SELECT
                id, evidence_key, source_url, source_claim_id,
                content_hash, retrieval_method, fetched_at, summary
            FROM osint.research_evidence
            WHERE research_run_id = :research_id
            ORDER BY evidence_key
            """
        ),
        {"research_id": research_id},
    ).mappings().all()

    reports = request.connection.execute(
        text(
            """
            SELECT
                id, report_key, title, summary, created_at
            FROM osint.research_reports
            WHERE research_run_id = :research_id
            ORDER BY report_key
            """
        ),
        {"research_id": research_id},
    ).mappings().all()

    return {
        "research_id": str(run["id"]),
        "title": run["title"],
        "objective": run["objective"],
        "scope": run["scope"],
        "status": run["status"],
        "created_at": run["created_at"].isoformat(),
        "completed_at": run["completed_at"].isoformat()
        if run["completed_at"] else None,
        "created_by": str(run["created_by"]),
        "steps": [
            {
                "id": str(s["id"]),
                "step_key": s["step_key"],
                "title": s["title"],
                "description": s["description"],
                "status": s["status"],
                "result_summary": s["result_summary"],
                "created_at": s["created_at"].isoformat(),
            }
            for s in steps
        ],
        "evidence": [
            {
                "id": str(e["id"]),
                "evidence_key": e["evidence_key"],
                "source_url": e["source_url"],
                "source_claim_id": str(e["source_claim_id"])
                if e["source_claim_id"] else None,
                "content_hash": e["content_hash"],
                "retrieval_method": e["retrieval_method"],
                "fetched_at": e["fetched_at"].isoformat()
                if e["fetched_at"] else None,
                "summary": e["summary"],
            }
            for e in evidence
        ],
        "reports": [
            {
                "id": str(r["id"]),
                "report_key": r["report_key"],
                "title": r["title"],
                "summary": r["summary"],
                "created_at": r["created_at"].isoformat(),
            }
            for r in reports
        ],
    }


@router.post("/{research_id}/steps", tags=["research"])
def add_research_step(
    research_id: UUID,
    payload: ResearchStepCreate,
    request: Annotated[AuthenticatedRequest, Depends(get_request_context)],
) -> dict[str, Any]:
    """Add a step to a research run."""
    _require_active_user(request)

    exists = request.connection.execute(
        text(
            """
            SELECT 1 FROM osint.research_runs
            WHERE id = :research_id AND workspace_id = :workspace_id
            """
        ),
        {"research_id": research_id, "workspace_id": request.workspace_id},
    ).scalar_one_or_none()
    if exists is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Research run not found",
        )

    try:
        row = request.connection.execute(
            text(
                """
                INSERT INTO osint.research_steps (
                    research_run_id, step_key, title, description, status
                )
                VALUES (
                    :research_id, :step_key, :title, :description, 'pending'
                )
                RETURNING id, created_at
                """
            ),
            {
                "research_id": research_id,
                "step_key": payload.step_key,
                "title": payload.title,
                "description": payload.description,
            },
        ).mappings().first()
    except Exception as exc:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Step key already exists for this research run",
        ) from exc

    return {
        "id": str(row["id"]),
        "research_id": str(research_id),
        "step_key": payload.step_key,
        "created_at": row["created_at"].isoformat(),
    }


@router.post("/{research_id}/evidence", tags=["research"])
def add_research_evidence(
    research_id: UUID,
    payload: ResearchEvidenceCreate,
    request: Annotated[AuthenticatedRequest, Depends(get_request_context)],
) -> dict[str, Any]:
    """Add evidence with provenance to a research run.

    content_hash is required so the evidence can be verified for
    immutability later.
    """
    _require_active_user(request)

    exists = request.connection.execute(
        text(
            """
            SELECT 1 FROM osint.research_runs
            WHERE id = :research_id AND workspace_id = :workspace_id
            """
        ),
        {"research_id": research_id, "workspace_id": request.workspace_id},
    ).scalar_one_or_none()
    if exists is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Research run not found",
        )

    fetched_at = payload.fetched_at or datetime.utcnow()

    try:
        row = request.connection.execute(
            text(
                """
                INSERT INTO osint.research_evidence (
                    research_run_id, evidence_key, source_url,
                    source_claim_id, content_hash, retrieval_method,
                    summary, fetched_at
                )
                VALUES (
                    :research_id, :evidence_key, :source_url,
                    :source_claim_id, :content_hash, :retrieval_method,
                    :summary, :fetched_at
                )
                RETURNING id, created_at
                """
            ),
            {
                "research_id": research_id,
                "evidence_key": payload.evidence_key,
                "source_url": payload.source_url,
                "source_claim_id": payload.source_claim_id,
                "content_hash": payload.content_hash,
                "retrieval_method": payload.retrieval_method,
                "summary": payload.summary,
                "fetched_at": fetched_at,
            },
        ).mappings().first()
    except Exception as exc:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Evidence key already exists for this research run",
        ) from exc

    return {
        "id": str(row["id"]),
        "research_id": str(research_id),
        "evidence_key": payload.evidence_key,
        "content_hash": payload.content_hash,
        "fetched_at": fetched_at.isoformat(),
        "note": "Evidence is stored with provenance. content_hash enables integrity verification.",
    }


@router.post("/{research_id}/reports", tags=["research"])
def add_research_report(
    research_id: UUID,
    payload: ResearchReportCreate,
    request: Annotated[AuthenticatedRequest, Depends(get_request_context)],
) -> dict[str, Any]:
    """Save a research report (human-authored, not system-generated)."""
    _require_active_user(request)

    exists = request.connection.execute(
        text(
            """
            SELECT 1 FROM osint.research_runs
            WHERE id = :research_id AND workspace_id = :workspace_id
            """
        ),
        {"research_id": research_id, "workspace_id": request.workspace_id},
    ).scalar_one_or_none()
    if exists is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Research run not found",
        )

    try:
        row = request.connection.execute(
            text(
                """
                INSERT INTO osint.research_reports (
                    research_run_id, report_key, title, summary
                )
                VALUES (
                    :research_id, :report_key, :title, :summary
                )
                RETURNING id, created_at
                """
            ),
            {
                "research_id": research_id,
                "report_key": payload.report_key,
                "title": payload.title,
                "summary": payload.summary,
            },
        ).mappings().first()
    except Exception as exc:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Report key already exists for this research run",
        ) from exc

    return {
        "id": str(row["id"]),
        "research_id": str(research_id),
        "report_key": payload.report_key,
        "created_at": row["created_at"].isoformat(),
        "note": (
            "Reports are human-authored. The system does not generate "
            "conclusions autonomously."
        ),
    }
