"""Unit tests for newly added API modules (scenarios, planning, research, monitoring, ai_chat).

Tests mock the database connection and auth context so they run without
PostgreSQL/Redis. Integration tests against a real DB should be added once
Docker is available.
"""

from __future__ import annotations

from types import SimpleNamespace

import pytest
from pydantic import ValidationError

from satori.ai_chat import router as ai_chat_router
from satori.monitoring import router as monitoring_router
from satori.planning import router as planning_router
from satori.research import router as research_router
from satori.scenarios import router as scenarios_router

# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------


class FakeConnection:
    """Stand-in for SQLAlchemy Connection with execute() returning a mock result."""

    def __init__(self, rows=None, scalar_one_or_none=None, scalar_one=None):
        self._rows = rows or []
        self._scalar_one_or_none = scalar_one_or_none
        self._scalar_one = scalar_one

    def execute(self, *args, **kwargs):  # noqa: ARG002
        return FakeResult(self._rows, self._scalar_one_or_none, self._scalar_one)

    def begin(self):
        return self


class FakeResult:
    def __init__(self, rows, scalar_one_or_none=None, scalar_one=None):
        self._rows = rows
        self._scalar_one_or_none = scalar_one_or_none
        self._scalar_one = scalar_one

    def mappings(self):
        return self

    def all(self):
        return [SimpleNamespace(**r) if isinstance(r, dict) else r for r in self._rows]

    def first(self):
        if self._rows:
            row = self._rows[0]
            return SimpleNamespace(**row) if isinstance(row, dict) else row
        return None

    def scalar_one_or_none(self):
        return self._scalar_one_or_none

    def scalar_one(self):
        if self._scalar_one is not None:
            return self._scalar_one
        if self._rows:
            row = self._rows[0]
            return SimpleNamespace(**row) if isinstance(row, dict) else row
        raise RuntimeError("no rows")


def _make_request(connection, user_id="00000000-0000-4000-8000-000000000101",
                  workspace_id="00000000-0000-4000-8000-000000000110"):
    return SimpleNamespace(
        user_id=user_id,
        workspace_id=workspace_id,
        connection=connection,
    )


# ---------------------------------------------------------------------------
# Scenarios
# ---------------------------------------------------------------------------


def test_scenarios_router_is_registered():
    routes = [getattr(r, "path", "") for r in scenarios_router.routes]
    assert any("/scenarios" in r for r in routes)
    assert any("assumptions" in r for r in routes)
    assert any("outputs" in r for r in routes)


def test_list_scenarios_empty():
    from satori.scenarios import list_scenarios

    req = _make_request(FakeConnection(rows=[]))
    result = list_scenarios(request=req, limit=10, offset=0)
    assert result["count"] == 0
    assert result["items"] == []


# ---------------------------------------------------------------------------
# Planning
# ---------------------------------------------------------------------------


def test_planning_router_is_registered():
    routes = [getattr(r, "path", "") for r in planning_router.routes]
    assert any("/planning" in r for r in routes)
    assert any("options" in r for r in routes)
    assert any("evaluations" in r for r in routes)


# ---------------------------------------------------------------------------
# Research
# ---------------------------------------------------------------------------


def test_research_router_is_registered():
    routes = [getattr(r, "path", "") for r in research_router.routes]
    assert any("/research" in r for r in routes)
    assert any("evidence" in r for r in routes)
    assert any("steps" in r for r in routes)
    assert any("reports" in r for r in routes)


def test_research_create_run_rejects_empty_title():
    from satori.schemas import ResearchRunCreate

    with pytest.raises(ValidationError):
        ResearchRunCreate(title="", objective="test")
    # Empty title is rejected before reaching the endpoint handler


# ---------------------------------------------------------------------------
# Monitoring
# ---------------------------------------------------------------------------


def test_monitoring_router_is_registered():
    routes = [getattr(r, "path", "") for r in monitoring_router.routes]
    assert any("/monitoring/rules" in r for r in routes)
    assert any("/monitoring/alerts" in r for r in routes)
    assert any("resolve" in r for r in routes)


# ---------------------------------------------------------------------------
# AI Chat
# ---------------------------------------------------------------------------


def test_ai_chat_router_is_registered():
    routes = [getattr(r, "path", "") for r in ai_chat_router.routes]
    assert any("/chat" in r for r in routes)


def test_ai_chat_missing_provider_id_returns_422():
    from satori.schemas import AIChatRequest

    with pytest.raises(ValidationError):
        AIChatRequest(messages=[{"role": "user", "content": "hi"}])


def test_ai_chat_missing_messages_returns_422():
    from satori.schemas import AIChatRequest

    with pytest.raises(ValidationError):
        AIChatRequest(provider_id="openai", messages=[])
