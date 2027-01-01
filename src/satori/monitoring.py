"""Monitoring and alerting API with structured logging, Prometheus metrics,
and user-defined rule evaluation.

Rules are defined by the user. Change detections and alerts are review
candidates only — the system never acts autonomously on an alert.
Alerts are fail-closed: if delivery fails, the alert remains in the
store for manual review.
"""

from __future__ import annotations

import json
import logging
from datetime import UTC, datetime
from typing import Annotated, Any
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy import text

from satori.auth import AuthenticatedRequest, get_request_context
from satori.monitoring_service import (
    MonitoringEngine,
    configure_structured_logging,
    metric_gauge,
    metric_inc,
    metrics,
)
from satori.schemas import AlertResolve, MonitoringRuleCreate

configure_structured_logging()

_log = logging.getLogger("satori.monitoring")

router = APIRouter(prefix="/api/v1/monitoring", tags=["monitoring"])


def _require_active_user(request: AuthenticatedRequest) -> AuthenticatedRequest:
    if request.workspace_id is None:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="X-Workspace-ID header is required",
        )
    return request


@router.get("/rules", tags=["monitoring"])
def list_monitoring_rules(
    request: Annotated[AuthenticatedRequest, Depends(get_request_context)],
    limit: Annotated[int, Query(ge=1, le=100)] = 50,
    offset: Annotated[int, Query(ge=0, le=10_000)] = 0,
) -> dict[str, Any]:
    """List monitoring rules visible in the current workspace."""
    _require_active_user(request)
    metric_inc("monitoring_rules_listed_total", labels={"workspace_id": str(request.workspace_id)})
    rows = request.connection.execute(
        text(
            """
            SELECT
                mr.id,
                mr.name,
                mr.description,
                mr.query_kind,
                mr.query_spec,
                mr.schedule_cron,
                mr.enabled,
                mr.last_run_at,
                mr.next_run_at,
                mr.created_at,
                mr.created_by,
                au.display_name AS created_by_name
            FROM osint.monitoring_rules AS mr
            JOIN osint.app_users AS au ON au.id = mr.created_by
            WHERE mr.workspace_id = :workspace_id
            ORDER BY mr.created_at DESC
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
                "rule_id": str(row["id"]),
                "name": row["name"],
                "description": row["description"],
                "query_kind": row["query_kind"],
                "query_spec": row["query_spec"],
                "schedule_cron": row["schedule_cron"],
                "enabled": row["enabled"],
                "last_run_at": row["last_run_at"].isoformat()
                if row["last_run_at"] else None,
                "next_run_at": row["next_run_at"].isoformat()
                if row["next_run_at"] else None,
                "created_at": row["created_at"].isoformat(),
                "created_by": str(row["created_by"]),
                "created_by_name": row["created_by_name"],
            }
            for row in rows
        ],
    }


@router.post("/rules", tags=["monitoring"])
def create_monitoring_rule(
    payload: MonitoringRuleCreate,
    request: Annotated[AuthenticatedRequest, Depends(get_request_context)],
) -> dict[str, Any]:
    """Create a new monitoring rule (user-defined)."""
    _require_active_user(request)
    metric_inc("monitoring_rules_created_total", labels={"workspace_id": str(request.workspace_id)})
    _log.info(
        "monitoring rule created",
        extra={
            "workspace_id": str(request.workspace_id),
            "user_id": str(request.user_id),
            "query_kind": payload.query_kind,
        },
    )

    row = request.connection.execute(
        text(
            """
            INSERT INTO osint.monitoring_rules (
                workspace_id, created_by, name, description,
                query_kind, query_spec, schedule_cron, enabled,
                last_run_at, next_run_at
            )
            VALUES (
                :workspace_id, :created_by, :name, :description,
                :query_kind, :query_spec, :schedule_cron, true,
                NULL, NULL
            )
            RETURNING id, created_at
            """
        ),
        {
            "workspace_id": request.workspace_id,
            "created_by": request.user_id,
            "name": payload.name.strip(),
            "description": payload.description or "",
            "query_kind": payload.query_kind,
            "query_spec": str(payload.query_spec),
            "schedule_cron": payload.schedule_cron or "*/15 * * * *",
        },
    ).mappings().first()

    return {
        "rule_id": str(row["id"]),
        "enabled": True,
        "created_at": row["created_at"].isoformat(),
        "note": "Rule is disabled from acting autonomously. It produces review candidates only.",
    }


@router.post("/rules/{rule_id}/evaluate", tags=["monitoring"])
def evaluate_monitoring_rule(
    rule_id: UUID,
    request: Annotated[AuthenticatedRequest, Depends(get_request_context)],
) -> dict[str, Any]:
    """Evaluate one rule on demand and persist alert candidates (human review only)."""
    _require_active_user(request)

    rule = request.connection.execute(
        text(
            """
            SELECT id, workspace_id, query_kind, query_spec, enabled
            FROM osint.monitoring_rules
            WHERE id = :rule_id
            """
        ),
        {"rule_id": rule_id},
    ).mappings().first()

    if rule is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Monitoring rule not found",
        )
    if rule["workspace_id"] != request.workspace_id:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Rule belongs to a different workspace",
        )
    if not rule["enabled"]:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Rule is disabled",
        )

    engine = MonitoringEngine(request.connection)
    candidates = engine.evaluate_rule(
        rule_id=str(rule_id),
        query_kind=rule["query_kind"],
        query_spec=rule["query_spec"] if isinstance(rule["query_spec"], dict) else {},
    )

    created_alerts = []
    now = datetime.now(UTC)
    for candidate in candidates:
        row = request.connection.execute(
            text(
                """
                INSERT INTO osint.alerts (
                    rule_id, workspace_id, severity, status,
                    detected_at, summary, evidence_refs
                )
                VALUES (
                    :rule_id, :workspace_id, :severity, 'open',
                    :detected_at, :summary, :evidence_refs
                )
                RETURNING id, detected_at
                """
            ),
            {
                "rule_id": rule_id,
                "workspace_id": request.workspace_id,
                "severity": candidate.severity,
                "detected_at": now,
                "summary": candidate.summary,
                "evidence_refs": json.dumps(candidate.evidence_refs),
            },
        ).mappings().first()

        metric_inc(
            "monitoring_alerts_created_total",
            labels={
                "rule_id": str(rule_id),
                "severity": candidate.severity,
                "workspace_id": str(request.workspace_id),
            },
        )
        _log.info(
            "monitoring alert created",
            extra={
                "alert_id": str(row["id"]),
                "rule_id": str(rule_id),
                "workspace_id": str(request.workspace_id),
                "severity": candidate.severity,
            },
        )

        created_alerts.append(
            {
                "alert_id": str(row["id"]),
                "severity": candidate.severity,
                "summary": candidate.summary,
                "detected_at": row["detected_at"].isoformat(),
            }
        )

    # update last_run_at
    request.connection.execute(
        text(
            """
            UPDATE osint.monitoring_rules
            SET last_run_at = :now, updated_at = :now
            WHERE id = :rule_id
            """
        ),
        {"now": now, "rule_id": rule_id},
    )

    metric_gauge(
        "monitoring_rule_last_evaluation",
        now.timestamp(),
        labels={"rule_id": str(rule_id)},
    )

    return {
        "rule_id": str(rule_id),
        "evaluated_at": now.isoformat(),
        "alerts_created": len(created_alerts),
        "alerts": created_alerts,
        "note": "Alerts are review candidates. A human must review and resolve them.",
    }


@router.get("/metrics", tags=["monitoring"])
def monitoring_metrics() -> dict[str, str]:
    """Expose Prometheus-compatible metrics text."""
    return {"content_type": "text/plain; version=0.0.4", "body": metrics().render()}


@router.get("/alerts", tags=["monitoring"])
def list_alerts(
    request: Annotated[AuthenticatedRequest, Depends(get_request_context)],
    limit: Annotated[int, Query(ge=1, le=100)] = 50,
    offset: Annotated[int, Query(ge=0, le=10_000)] = 0,
) -> dict[str, Any]:
    """List alerts visible in the current workspace."""
    _require_active_user(request)
    metric_inc("monitoring_alerts_listed_total", labels={"workspace_id": str(request.workspace_id)})
    rows = request.connection.execute(
        text(
            """
            SELECT
                a.id,
                a.rule_id,
                mr.name AS rule_name,
                a.severity,
                a.status,
                a.detected_at,
                a.resolved_at,
                a.resolved_by,
                a.summary,
                a.evidence_refs,
                a.workspace_id
            FROM osint.alerts AS a
            JOIN osint.monitoring_rules AS mr ON mr.id = a.rule_id
            WHERE a.workspace_id = :workspace_id
            ORDER BY a.detected_at DESC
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
                "alert_id": str(row["id"]),
                "rule_id": str(row["rule_id"]),
                "rule_name": row["rule_name"],
                "severity": row["severity"],
                "status": row["status"],
                "detected_at": row["detected_at"].isoformat(),
                "resolved_at": row["resolved_at"].isoformat()
                if row["resolved_at"] else None,
                "resolved_by": str(row["resolved_by"])
                if row["resolved_by"] else None,
                "summary": row["summary"],
                "evidence_refs": row["evidence_refs"],
            }
            for row in rows
        ],
    }


@router.post("/alerts/{alert_id}/resolve", tags=["monitoring"])
def resolve_alert(
    alert_id: UUID,
    request: Annotated[AuthenticatedRequest, Depends(get_request_context)],
    payload: AlertResolve | None = None,
) -> dict[str, Any]:
    """Resolve (dismiss) an alert — human action only."""
    _require_active_user(request)
    metric_inc(
        "monitoring_alerts_resolved_total",
        labels={"workspace_id": str(request.workspace_id)},
    )

    alert = request.connection.execute(
        text(
            """
            SELECT id, workspace_id, status
            FROM osint.alerts
            WHERE id = :alert_id
            """
        ),
        {"alert_id": alert_id},
    ).mappings().first()

    if alert is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Alert not found",
        )
    if alert["workspace_id"] != request.workspace_id:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Alert belongs to a different workspace",
        )
    if alert["status"] == "resolved":
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Alert already resolved",
        )

    resolution_note = payload.resolution_note if payload else None

    request.connection.execute(
        text(
            """
            UPDATE osint.alerts
            SET status = 'resolved',
                resolved_at = :now,
                resolved_by = :resolved_by,
                resolution_note = :resolution_note
            WHERE id = :alert_id
            """
        ),
        {
            "alert_id": alert_id,
            "now": datetime.now(UTC),
            "resolved_by": request.user_id,
            "resolution_note": resolution_note,
        },
    )

    _log.info(
        "monitoring alert resolved",
        extra={
            "alert_id": str(alert_id),
            "workspace_id": str(request.workspace_id),
            "resolved_by": str(request.user_id),
        },
    )

    return {
        "alert_id": str(alert_id),
        "status": "resolved",
        "resolved_at": datetime.now(UTC).isoformat(),
        "resolved_by": str(request.user_id),
        "note": "Alerts are review items. Resolving an alert does not change any source data.",
    }
