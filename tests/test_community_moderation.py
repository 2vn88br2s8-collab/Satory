from types import SimpleNamespace
from uuid import UUID

import pytest
from fastapi import HTTPException

from satory.community import PostModerationAction, QueueItemAction
from satory.community_api import (
    moderate_feedback,
    moderate_post,
    moderate_report,
    moderation_feedback,
    moderation_posts,
    moderation_reports,
)


def _ordinary_user():
    return SimpleNamespace(
        user_id=UUID("a11ce000-0000-4000-8000-000000000099"),
        display_name="Workspace admin",
        workspace_id=UUID("b11ce000-0000-4000-8000-000000000099"),
        workspace_role="admin",
        connection=None,
    )


@pytest.mark.parametrize(
    "endpoint,args",
    [
        (moderation_posts, {}),
        (moderation_reports, {}),
        (moderation_feedback, {}),
        (
            moderate_post,
            {
                "post_id": UUID("c11ce000-0000-4000-8000-000000000001"),
                "payload": PostModerationAction(action="approve"),
            },
        ),
        (
            moderate_report,
            {
                "report_id": UUID("c11ce000-0000-4000-8000-000000000002"),
                "payload": QueueItemAction(action="resolve"),
            },
        ),
        (
            moderate_feedback,
            {
                "feedback_id": UUID("c11ce000-0000-4000-8000-000000000003"),
                "payload": QueueItemAction(action="close"),
            },
        ),
    ],
)
def test_workspace_admin_cannot_access_any_moderation_endpoint(endpoint, args):
    with pytest.raises(HTTPException) as error:
        endpoint(request=_ordinary_user(), **args)
    assert error.value.status_code == 403


@pytest.mark.parametrize("action", ["approve", "hide", "remove"])
def test_post_moderation_action_allowlist(action):
    assert PostModerationAction(action=action).action == action


def test_post_moderation_action_rejects_unknown_action():
    with pytest.raises(ValueError):
        PostModerationAction(action="publish")


@pytest.mark.parametrize(
    "action", ["mark_reviewing", "resolve", "dismiss", "close"]
)
def test_queue_action_allowlist(action):
    assert QueueItemAction(action=action).action == action


def test_queue_action_rejects_unknown_action():
    with pytest.raises(ValueError):
        QueueItemAction(action="delete_everything")
