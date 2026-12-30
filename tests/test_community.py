from pydantic import ValidationError
import pytest

from satory.community import (
    CommentCreate,
    CommunityReportCreate,
    FeedbackCreate,
    ThreadCreate,
)


def test_thread_create_normalizes_whitespace_and_validates_lengths():
    item = ThreadCreate(title="  Hello  ", body="  First post  ")
    assert item.title == "Hello"
    assert item.body == "First post"


@pytest.mark.parametrize(
    "payload",
    [
        {"title": " ", "body": "body"},
        {"title": "title", "body": " "},
        {"title": "x" * 181, "body": "body"},
        {"title": "title", "body": "x" * 8001},
        {"title": "title", "body": "body", "unexpected": True},
    ],
)
def test_thread_create_rejects_invalid_or_unexpected_input(payload):
    with pytest.raises(ValidationError):
        ThreadCreate.model_validate(payload)


def test_comment_requires_a_parent_and_nonblank_body():
    item = CommentCreate(
        parent_post_id="6d420c3a-2f7a-4c19-a02d-7cb2e676e7b0",
        body=" reply ",
    )
    assert str(item.parent_post_id) == "6d420c3a-2f7a-4c19-a02d-7cb2e676e7b0"
    assert item.body == "reply"


@pytest.mark.parametrize(
    "reason", ["spam", "harassment", "illegal", "privacy", "other"]
)
def test_report_reason_is_allowlisted(reason):
    assert CommunityReportCreate(reason=reason).reason == reason


def test_report_rejects_unknown_reason():
    with pytest.raises(ValidationError):
        CommunityReportCreate(reason="not-a-real-reason")


def test_feedback_accepts_supported_categories_and_strips_message():
    item = FeedbackCreate(
        category="idea",
        message="  Add a timeline  ",
        page_path="/map",
    )
    assert item.message == "Add a timeline"
    assert item.page_path == "/map"


@pytest.mark.parametrize("category", ["bug", "idea", "general"])
def test_feedback_category_allowlist(category):
    assert FeedbackCreate(category=category, message="A useful message").category == category


def test_feedback_rejects_blank_or_oversized_messages():
    with pytest.raises(ValidationError):
        FeedbackCreate(category="bug", message="   ")
    with pytest.raises(ValidationError):
        FeedbackCreate(category="bug", message="x" * 8001)
