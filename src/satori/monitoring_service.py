"""Monitoring service: rule evaluation, alert generation, structured logging.

Rules are user-defined. The engine evaluates them on demand (fail-closed)
and produces review-candidate alerts. It never acts autonomously.
"""

from __future__ import annotations

import json
import logging
import sys
import time
from collections import deque
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import text

logger = logging.getLogger("satori.monitoring")


def configure_structured_logging(level: int = logging.INFO) -> None:
    """Configure JSON-structured logging to stdout (no secrets)."""
    handler = logging.StreamHandler(sys.stdout)
    handler.setFormatter(_JsonFormatter())
    root = logging.getLogger("satori")
    root.setLevel(level)
    root.handlers = [handler]
    root.propagate = False


class _JsonFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        payload: dict[str, Any] = {
            "ts": datetime.now(UTC).isoformat(),
            "level": record.levelname,
            "logger": record.name,
            "msg": record.getMessage(),
        }
        if record.exc_info:
            payload["exc"] = self.formatException(record.exc_info)
        for key in ("user_id", "workspace_id", "rule_id", "alert_id", "provider_id"):
            if hasattr(record, key):
                payload[key] = getattr(record, key)
        return json.dumps(payload, ensure_ascii=False)


@dataclass
class MetricPoint:
    name: str
    value: float
    labels: dict[str, str] = field(default_factory=dict)
    timestamp: float = field(default_factory=time.time)


class MetricsRegistry:
    """In-memory Prometheus-compatible metrics registry (no external dep)."""

    def __init__(self) -> None:
        self._points: deque[MetricPoint] = deque(maxlen=10_000)

    def inc(self, name: str, value: float = 1.0, labels: dict[str, str] | None = None) -> None:
        self._points.append(MetricPoint(name=name, value=value, labels=labels or {}))

    def gauge(self, name: str, value: float, labels: dict[str, str] | None = None) -> None:
        self._points.append(MetricPoint(name=name, value=value, labels=labels or {}))

    def render(self) -> str:
        lines: list[str] = []
        seen: set[tuple[str, frozenset]] = set()
        for point in self._points:
            labels_sorted = sorted(point.labels.items())
            key = (point.name, frozenset(labels_sorted))
            if key in seen:
                continue
            seen.add(key)
            label_str = ""
            if labels_sorted:
                label_str = "{" + ",".join(
                    f'{k}="{v}"' for k, v in labels_sorted
                ) + "}"
            lines.append(f'{point.name}{label_str} {point.value}')
        return "\n".join(lines) + ("\n" if lines else "")


_metrics = MetricsRegistry()


def metrics() -> MetricsRegistry:
    return _metrics


def metric_inc(name: str, value: float = 1.0, labels: dict[str, str] | None = None) -> None:
    _metrics.inc(name, value, labels)


def metric_gauge(name: str, value: float, labels: dict[str, str] | None = None) -> None:
    _metrics.gauge(name, value, labels)


@dataclass
class AlertCandidate:
    severity: str
    summary: str
    evidence_refs: list[dict[str, Any]]


class MonitoringEngine:
    """Evaluates user-defined monitoring rules and emits alert candidates.

    Fail-closed: on error the rule is not evaluated and no alert is created.
    """

    def __init__(self, connection: Any) -> None:
        self._conn = connection

    def evaluate_rule(
        self,
        rule_id: str,
        query_kind: str,
        query_spec: dict[str, Any],
    ) -> list[AlertCandidate]:
        """Run one rule and return alert candidates (never more than 5 per run)."""
        candidates: list[AlertCandidate] = []
        try:
            if query_kind == "news_volume":
                candidates = self._eval_news_volume(query_spec)
            elif query_kind == "event_count":
                candidates = self._eval_event_count(query_spec)
            elif query_kind == "geo_event":
                candidates = self._eval_geo_event(query_spec)
            elif query_kind == "source_health":
                candidates = self._eval_source_health(query_spec)
            else:
                logger.warning(
                    "unknown query_kind",
                    extra={"rule_id": rule_id, "query_kind": query_kind},
                )
        except Exception as exc:  # fail-closed
            logger.exception(
                "rule evaluation failed",
                extra={"rule_id": rule_id, "error": str(exc)},
            )
            metric_inc(
                "monitoring_rule_errors_total",
                labels={"rule_id": rule_id, "kind": query_kind},
            )
        metric_inc(
            "monitoring_rule_evaluations_total",
            labels={"rule_id": rule_id, "kind": query_kind},
        )
        metric_gauge("monitoring_rule_last_evaluation", time.time(), labels={"rule_id": rule_id})
        return candidates[:5]

    # --- rule evaluators -------------------------------------------------

    def _eval_news_volume(self, spec: dict[str, Any]) -> list[AlertCandidate]:
        threshold = int(spec.get("threshold", 100))
        window_minutes = int(spec.get("window_minutes", 60))
        row = self._conn.execute(
            text(
                """
                SELECT COUNT(*) AS cnt
                FROM osint.documents dv
                WHERE dv.created_at >= now() - (:window * interval '1 minute')
                """
            ),
            {"window": window_minutes},
        ).scalar_one()
        cnt = int(row or 0)
        metric_gauge(
            "monitoring_news_volume_count",
            float(cnt),
            labels={"window_minutes": str(window_minutes)},
        )
        if cnt > threshold:
            return [AlertCandidate(
                severity="medium",
                summary=f"News volume {cnt} exceeds threshold {threshold} in {window_minutes} min",
                evidence_refs=[{"kind": "news_count", "value": cnt}],
            )]
        return []

    def _eval_event_count(self, spec: dict[str, Any]) -> list[AlertCandidate]:
        threshold = int(spec.get("threshold", 10))
        row = self._conn.execute(
            text("SELECT COUNT(*) AS cnt FROM osint.events")
        ).scalar_one()
        cnt = int(row or 0)
        metric_gauge("monitoring_event_count", float(cnt))
        if cnt > threshold:
            return [AlertCandidate(
                severity="low",
                summary=f"Event count {cnt} exceeds threshold {threshold}",
                evidence_refs=[{"kind": "event_count", "value": cnt}],
            )]
        return []

    def _eval_geo_event(self, spec: dict[str, Any]) -> list[AlertCandidate]:
        # Placeholder: geo event detection requires PostGIS; always empty until wired.
        return []

    def _eval_source_health(self, spec: dict[str, Any]) -> list[AlertCandidate]:
        # Placeholder: source health check requires ingestion state; empty until wired.
        return []
