"""Strategic planning API.

User-directed comparison of planning options. The system suggests options
and evaluations; the human operator selects the course of action. Nothing
is executed autonomously.
"""

from typing import Annotated, Any
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy import text

from satori.auth import AuthenticatedRequest, get_request_context
from satori.schemas import (
    PlanningEvaluationCreate,
    PlanningOptionCreate,
    PlanningRunCreate,
)

router = APIRouter(prefix="/api/v1/planning", tags=["planning"])


def _require_active_user(request: AuthenticatedRequest) -> AuthenticatedRequest:
    if request.workspace_id is None:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="X-Workspace-ID header is required",
        )
    return request


@router.get("", tags=["planning"])
def list_planning_runs(
    request: Annotated[AuthenticatedRequest, Depends(get_request_context)],
    limit: Annotated[int, Query(ge=1, le=100)] = 50,
    offset: Annotated[int, Query(ge=0, le=10_000)] = 0,
) -> dict[str, Any]:
    """List planning runs visible in the current workspace."""
    _require_active_user(request)
    rows = request.connection.execute(
        text(
            """
            SELECT
                pr.id,
                pr.title,
                pr.objective,
                pr.scope,
                pr.time_horizon,
                pr.constraints,
                pr.status,
                pr.created_at,
                pr.completed_at,
                pr.requested_by,
                au.display_name AS requested_by_name
            FROM osint.planning_runs AS pr
            JOIN osint.app_users AS au ON au.id = pr.requested_by
            WHERE pr.workspace_id = :workspace_id
            ORDER BY pr.created_at DESC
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
                "planning_id": str(row["id"]),
                "title": row["title"],
                "objective": row["objective"],
                "scope": row["scope"],
                "time_horizon": row["time_horizon"],
                "constraints": row["constraints"],
                "status": row["status"],
                "created_at": row["created_at"].isoformat(),
                "completed_at": row["completed_at"].isoformat()
                if row["completed_at"] else None,
                "requested_by": str(row["requested_by"]),
                "requested_by_name": row["requested_by_name"],
            }
            for row in rows
        ],
    }


@router.post("", tags=["planning"])
def create_planning_run(
    payload: PlanningRunCreate,
    request: Annotated[AuthenticatedRequest, Depends(get_request_context)],
) -> dict[str, Any]:
    """Create a new planning run (user-directed)."""
    _require_active_user(request)

    row = request.connection.execute(
        text(
            """
            INSERT INTO osint.planning_runs (
                workspace_id, requested_by, title, objective,
                scope, time_horizon, constraints, status
            )
            VALUES (
                :workspace_id, :requested_by, :title, :objective,
                :scope, :time_horizon, :constraints, 'draft'
            )
            RETURNING id, created_at
            """
        ),
        {
            "workspace_id": request.workspace_id,
            "requested_by": request.user_id,
            "title": payload.title.strip(),
            "objective": payload.objective.strip(),
            "scope": str(payload.scope),
            "time_horizon": str(payload.time_horizon),
            "constraints": str(payload.constraints),
        },
    ).mappings().first()

    return {
        "planning_id": str(row["id"]),
        "status": "draft",
        "created_at": row["created_at"].isoformat(),
        "note": "Planning run is a draft. Add options and evaluations explicitly.",
    }


@router.get("/{planning_id}", tags=["planning"])
def get_planning_run(
    planning_id: UUID,
    request: Annotated[AuthenticatedRequest, Depends(get_request_context)],
) -> dict[str, Any]:
    """Get a planning run with its options and evaluations."""
    _require_active_user(request)

    run = request.connection.execute(
        text(
            """
            SELECT
                pr.id, pr.title, pr.objective, pr.scope, pr.time_horizon,
                pr.constraints, pr.status, pr.created_at, pr.completed_at,
                pr.requested_by
            FROM osint.planning_runs AS pr
            WHERE pr.id = :planning_id
              AND pr.workspace_id = :workspace_id
            """
        ),
        {"planning_id": planning_id, "workspace_id": request.workspace_id},
    ).mappings().first()

    if run is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Planning run not found",
        )

    options = request.connection.execute(
        text(
            """
            SELECT
                id, option_key, title, description, expected_outcome,
                assumptions, evidence_refs, created_at
            FROM osint.planning_options
            WHERE planning_run_id = :planning_id
            ORDER BY option_key
            """
        ),
        {"planning_id": planning_id},
    ).mappings().all()

    evaluations = request.connection.execute(
        text(
            """
            SELECT
                id, option_id, criterion, score, rationale, evidence,
                created_at
            FROM osint.planning_evaluations
            WHERE option_id IN (
                SELECT id FROM osint.planning_options
                WHERE planning_run_id = :planning_id
            )
            ORDER BY option_id, criterion
            """
        ),
        {"planning_id": planning_id},
    ).mappings().all()

    return {
        "planning_id": str(run["id"]),
        "title": run["title"],
        "objective": run["objective"],
        "scope": run["scope"],
        "time_horizon": run["time_horizon"],
        "constraints": run["constraints"],
        "status": run["status"],
        "created_at": run["created_at"].isoformat(),
        "completed_at": run["completed_at"].isoformat()
        if run["completed_at"] else None,
        "requested_by": str(run["requested_by"]),
        "options": [
            {
                "id": str(o["id"]),
                "option_key": o["option_key"],
                "title": o["title"],
                "description": o["description"],
                "expected_outcome": o["expected_outcome"],
                "assumptions": o["assumptions"],
                "evidence_refs": o["evidence_refs"],
                "created_at": o["created_at"].isoformat(),
            }
            for o in options
        ],
        "evaluations": [
            {
                "id": str(e["id"]),
                "option_id": str(e["option_id"]),
                "criterion": e["criterion"],
                "score": float(e["score"]) if e["score"] is not None else None,
                "rationale": e["rationale"],
                "evidence": e["evidence"],
                "created_at": e["created_at"].isoformat(),
            }
            for e in evaluations
        ],
    }


@router.post("/{planning_id}/options", tags=["planning"])
def add_planning_option(
    planning_id: UUID,
    payload: PlanningOptionCreate,
    request: Annotated[AuthenticatedRequest, Depends(get_request_context)],
) -> dict[str, Any]:
    """Add a planning option to a planning run."""
    _require_active_user(request)

    exists = request.connection.execute(
        text(
            """
            SELECT 1 FROM osint.planning_runs
            WHERE id = :planning_id AND workspace_id = :workspace_id
            """
        ),
        {"planning_id": planning_id, "workspace_id": request.workspace_id},
    ).scalar_one_or_none()
    if exists is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Planning run not found",
        )

    try:
        row = request.connection.execute(
            text(
                """
                INSERT INTO osint.planning_options (
                    planning_run_id, option_key, title, description,
                    expected_outcome, assumptions, evidence_refs
                )
                VALUES (
                    :planning_id, :option_key, :title, :description,
                    :expected_outcome, :assumptions, :evidence_refs
                )
                RETURNING id, created_at
                """
            ),
            {
                "planning_id": planning_id,
                "option_key": payload.option_key,
                "title": payload.title,
                "description": payload.description,
                "expected_outcome": payload.expected_outcome,
                "assumptions": str(payload.assumptions),
                "evidence_refs": str(payload.evidence_refs),
            },
        ).mappings().first()
    except Exception as exc:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Option key already exists for this planning run",
        ) from exc

    return {
        "id": str(row["id"]),
        "planning_id": str(planning_id),
        "option_key": payload.option_key,
        "created_at": row["created_at"].isoformat(),
    }


@router.post("/options/{option_id}/evaluations", tags=["planning"])
def add_planning_evaluation(
    option_id: UUID,
    payload: PlanningEvaluationCreate,
    request: Annotated[AuthenticatedRequest, Depends(get_request_context)],
) -> dict[str, Any]:
    """Score a planning option against a criterion."""
    _require_active_user(request)

    option = request.connection.execute(
        text(
            """
            SELECT po.id, po.planning_run_id, pr.workspace_id
            FROM osint.planning_options AS po
            JOIN osint.planning_runs AS pr ON pr.id = po.planning_run_id
            WHERE po.id = :option_id
            """
        ),
        {"option_id": option_id},
    ).mappings().first()

    if option is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Planning option not found",
        )
    if option["workspace_id"] != request.workspace_id:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Option belongs to a different workspace",
        )

    row = request.connection.execute(
        text(
            """
            INSERT INTO osint.planning_evaluations (
                option_id, criterion, score, rationale, evidence
            )
            VALUES (
                :option_id, :criterion, :score, :rationale, :evidence
            )
            RETURNING id, created_at
            """
        ),
        {
            "option_id": option_id,
            "criterion": payload.criterion,
            "score": payload.score,
            "rationale": payload.rationale,
            "evidence": str(payload.evidence or {}),
        },
    ).mappings().first()

    return {
        "id": str(row["id"]),
        "option_id": str(option_id),
        "criterion": payload.criterion,
        "score": payload.score,
        "created_at": row["created_at"].isoformat(),
        "note": "Scores are human-assigned judgments, not system predictions.",
    }
