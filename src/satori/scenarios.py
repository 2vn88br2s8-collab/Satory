"""User-directed scenario modelling API.

Scenario runs are created explicitly by the user. The system never runs
scenarios autonomously. Each run stores assumptions, outputs and linked
evidence so conclusions remain traceable to source documents.
"""

from datetime import datetime
from typing import Annotated, Any
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy import text

from satori.auth import AuthenticatedRequest, get_request_context
from satori.schemas import (
    ScenarioAssumptionCreate,
    ScenarioCreate,
    ScenarioOutputCreate,
)

router = APIRouter(prefix="/api/v1/scenarios", tags=["scenarios"])


def _require_active_user(request: AuthenticatedRequest) -> AuthenticatedRequest:
    if request.workspace_id is None:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="X-Workspace-ID header is required",
        )
    return request


@router.get("", tags=["scenarios"])
def list_scenarios(
    request: Annotated[AuthenticatedRequest, Depends(get_request_context)],
    limit: Annotated[int, Query(ge=1, le=100)] = 50,
    offset: Annotated[int, Query(ge=0, le=10_000)] = 0,
) -> dict[str, Any]:
    """List scenario runs visible in the current workspace."""
    _require_active_user(request)
    rows = request.connection.execute(
        text(
            """
            SELECT
                sr.id,
                sr.question,
                sr.scope,
                sr.horizon_start,
                sr.horizon_end,
                sr.baseline_as_of,
                sr.status,
                sr.created_at,
                sr.completed_at,
                sr.model_methodology_version,
                sr.requested_by,
                au.display_name AS requested_by_name
            FROM osint.scenario_runs AS sr
            JOIN osint.app_users AS au ON au.id = sr.requested_by
            WHERE sr.workspace_id = :workspace_id
            ORDER BY sr.created_at DESC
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
                "scenario_id": str(row["id"]),
                "question": row["question"],
                "scope": row["scope"],
                "horizon_start": row["horizon_start"].isoformat()
                if row["horizon_start"] else None,
                "horizon_end": row["horizon_end"].isoformat()
                if row["horizon_end"] else None,
                "baseline_as_of": row["baseline_as_of"].isoformat()
                if row["baseline_as_of"] else None,
                "status": row["status"],
                "created_at": row["created_at"].isoformat(),
                "completed_at": row["completed_at"].isoformat()
                if row["completed_at"] else None,
                "model_methodology_version": row["model_methodology_version"],
                "requested_by": str(row["requested_by"]),
                "requested_by_name": row["requested_by_name"],
            }
            for row in rows
        ],
    }


@router.post("", tags=["scenarios"])
def create_scenario(
    payload: ScenarioCreate,
    request: Annotated[AuthenticatedRequest, Depends(get_request_context)],
) -> dict[str, Any]:
    """Create a new scenario run (user-directed, not autonomous)."""
    _require_active_user(request)

    horizon_start = payload.horizon_start
    horizon_end = payload.horizon_end
    baseline_as_of = payload.baseline_as_of or datetime.utcnow()

    row = request.connection.execute(
        text(
            """
            INSERT INTO osint.scenario_runs (
                workspace_id, requested_by, question, scope,
                horizon_start, horizon_end, baseline_as_of,
                status, model_methodology_version
            )
            VALUES (
                :workspace_id, :requested_by, :question, :scope,
                :horizon_start, :horizon_end, :baseline_as_of,
                'queued', :model_methodology_version
            )
            RETURNING id, created_at
            """
        ),
        {
            "workspace_id": request.workspace_id,
            "requested_by": request.user_id,
            "question": payload.question.strip(),
            "scope": str(payload.scope),
            "horizon_start": horizon_start,
            "horizon_end": horizon_end,
            "baseline_as_of": baseline_as_of,
            "model_methodology_version": payload.model_methodology_version,
        },
    ).mappings().first()

    return {
        "scenario_id": str(row["id"]),
        "status": "queued",
        "created_at": row["created_at"].isoformat(),
        "note": "Scenario is queued. Execute it explicitly through the worker or planning service.",
    }


@router.get("/{scenario_id}", tags=["scenarios"])
def get_scenario(
    scenario_id: UUID,
    request: Annotated[AuthenticatedRequest, Depends(get_request_context)],
) -> dict[str, Any]:
    """Get a scenario run with its assumptions and outputs."""
    _require_active_user(request)

    run = request.connection.execute(
        text(
            """
            SELECT
                sr.id, sr.question, sr.scope, sr.horizon_start, sr.horizon_end,
                sr.baseline_as_of, sr.status, sr.created_at, sr.completed_at,
                sr.model_methodology_version, sr.requested_by
            FROM osint.scenario_runs AS sr
            WHERE sr.id = :scenario_id
              AND sr.workspace_id = :workspace_id
            """
        ),
        {
            "scenario_id": scenario_id,
            "workspace_id": request.workspace_id,
        },
    ).mappings().first()

    if run is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Scenario not found",
        )

    assumptions = request.connection.execute(
        text(
            """
            SELECT
                id, parameter_key, parameter_value, assumption_type,
                source_claim_id, user_supplied, description
            FROM osint.scenario_assumptions
            WHERE scenario_run_id = :scenario_id
            ORDER BY parameter_key
            """
        ),
        {"scenario_id": scenario_id},
    ).mappings().all()

    outputs = request.connection.execute(
        text(
            """
            SELECT
                id, scenario_key, title, narrative, probability,
                probability_method, uncertainty, risk_summary, created_at
            FROM osint.scenario_outputs
            WHERE scenario_run_id = :scenario_id
            ORDER BY scenario_key
            """
        ),
        {"scenario_id": scenario_id},
    ).mappings().all()

    return {
        "scenario_id": str(run["id"]),
        "question": run["question"],
        "scope": run["scope"],
        "horizon_start": run["horizon_start"].isoformat()
        if run["horizon_start"] else None,
        "horizon_end": run["horizon_end"].isoformat()
        if run["horizon_end"] else None,
        "baseline_as_of": run["baseline_as_of"].isoformat()
        if run["baseline_as_of"] else None,
        "status": run["status"],
        "created_at": run["created_at"].isoformat(),
        "completed_at": run["completed_at"].isoformat()
        if run["completed_at"] else None,
        "model_methodology_version": run["model_methodology_version"],
        "requested_by": str(run["requested_by"]),
        "assumptions": [
            {
                "id": str(a["id"]),
                "parameter_key": a["parameter_key"],
                "parameter_value": a["parameter_value"],
                "assumption_type": a["assumption_type"],
                "source_claim_id": str(a["source_claim_id"])
                if a["source_claim_id"] else None,
                "user_supplied": a["user_supplied"],
                "description": a["description"],
            }
            for a in assumptions
        ],
        "outputs": [
            {
                "id": str(o["id"]),
                "scenario_key": o["scenario_key"],
                "title": o["title"],
                "narrative": o["narrative"],
                "probability": float(o["probability"])
                if o["probability"] is not None else None,
                "probability_method": o["probability_method"],
                "uncertainty": o["uncertainty"],
                "risk_summary": o["risk_summary"],
                "created_at": o["created_at"].isoformat(),
            }
            for o in outputs
        ],
    }


@router.post("/{scenario_id}/assumptions", tags=["scenarios"])
def add_scenario_assumption(
    scenario_id: UUID,
    payload: ScenarioAssumptionCreate,
    request: Annotated[AuthenticatedRequest, Depends(get_request_context)],
) -> dict[str, Any]:
    """Add a user-supplied assumption to a scenario run."""
    _require_active_user(request)

    exists = request.connection.execute(
        text(
            """
            SELECT 1 FROM osint.scenario_runs
            WHERE id = :scenario_id AND workspace_id = :workspace_id
            """
        ),
        {"scenario_id": scenario_id, "workspace_id": request.workspace_id},
    ).scalar_one_or_none()
    if exists is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Scenario not found",
        )

    try:
        row = request.connection.execute(
            text(
                """
                INSERT INTO osint.scenario_assumptions (
                    scenario_run_id, parameter_key, parameter_value,
                    assumption_type, source_claim_id, user_supplied, description
                )
                VALUES (
                    :scenario_id, :parameter_key, :parameter_value,
                    :assumption_type, :source_claim_id, true, :description
                )
                RETURNING id
                """
            ),
            {
                "scenario_id": scenario_id,
                "parameter_key": payload.parameter_key,
                "parameter_value": payload.parameter_value,
                "assumption_type": payload.assumption_type,
                "source_claim_id": payload.source_claim_id,
                "description": payload.description,
            },
        ).scalar_one()
    except Exception as exc:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Assumption key already exists for this scenario",
        ) from exc

    return {
        "id": str(row),
        "scenario_id": str(scenario_id),
        "parameter_key": payload.parameter_key,
        "status": "added",
    }


@router.post("/{scenario_id}/outputs", tags=["scenarios"])
def add_scenario_output(
    scenario_id: UUID,
    payload: ScenarioOutputCreate,
    request: Annotated[AuthenticatedRequest, Depends(get_request_context)],
) -> dict[str, Any]:
    """Record a scenario output (probabilistic, not a truth verdict)."""
    _require_active_user(request)

    exists = request.connection.execute(
        text(
            """
            SELECT 1 FROM osint.scenario_runs
            WHERE id = :scenario_id AND workspace_id = :workspace_id
            """
        ),
        {"scenario_id": scenario_id, "workspace_id": request.workspace_id},
    ).scalar_one_or_none()
    if exists is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Scenario not found",
        )

    try:
        row = request.connection.execute(
            text(
                """
                INSERT INTO osint.scenario_outputs (
                    scenario_run_id, scenario_key, title, narrative,
                    probability, probability_method, uncertainty, risk_summary
                )
                VALUES (
                    :scenario_id, :scenario_key, :title, :narrative,
                    :probability, :probability_method, :uncertainty,
                    :risk_summary
                )
                RETURNING id, created_at
                """
            ),
            {
                "scenario_id": scenario_id,
                "scenario_key": payload.scenario_key,
                "title": payload.title,
                "narrative": payload.narrative,
                "probability": payload.probability,
                "probability_method": payload.probability_method,
                "uncertainty": str(payload.uncertainty),
                "risk_summary": payload.risk_summary,
            },
        ).mappings().first()
    except Exception as exc:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Scenario key already exists for this run",
        ) from exc

    return {
        "id": str(row["id"]),
        "scenario_id": str(scenario_id),
        "scenario_key": payload.scenario_key,
        "created_at": row["created_at"].isoformat(),
        "note": "Outputs are probabilistic scenarios, not verified predictions.",
    }
