"""Anonymous community API and platform-admin moderation endpoints."""

import hashlib
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Header, HTTPException, Query, Request
from redis.exceptions import RedisError
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError

from satori.auth import AuthenticatedRequest, get_request_context, require_platform_admin
from satori.community import (
    AnonymousSessionError,
    AnonymousSessionTokens,
    CommentCreate,
    CommunityReportCreate,
    FeedbackCreate,
    FeedbackQueueAction,
    PostModerationAction,
    ReportQueueAction,
    ThreadCreate,
)
from satori.core.config import get_settings
from satori.db import get_engine
from satori.redis_rate_limit import RedisSlidingWindowRateLimiter

settings = get_settings()
router = APIRouter()
tokens = (
    AnonymousSessionTokens(settings.community_session_secret)
    if settings.community_session_secret
    else None
)
limiters = {
    name: RedisSlidingWindowRateLimiter(
        settings.redis_url,
        limit=limit,
        window_seconds=window,
        namespace="community-" + name,
    )
    for name, limit, window in (
        ("session", 10, 3600),
        ("thread", 3, 300),
        ("comment", 20, 300),
        ("report", 10, 3600),
        ("feedback", 5, 3600),
    )
} if settings.redis_url else {}


def _limit(name: str, subject: str) -> None:
    limiter = limiters.get(name)
    if limiter is None:
        raise HTTPException(503, "community abuse protection is not configured")
    try:
        retry = limiter.check(subject)
    except RedisError as exc:
        raise HTTPException(503, "community abuse protection is unavailable") from exc
    if retry is not None:
        raise HTTPException(
            429, "community rate limit exceeded", headers={"Retry-After": str(retry)}
        )


def _identity(token: str | None) -> bytes:
    if tokens is None:
        raise HTTPException(503, "anonymous community sessions are not configured")
    try:
        return tokens.identity_digest(token or "")
    except AnonymousSessionError as exc:
        raise HTTPException(401, "valid anonymous session required") from exc


def _admin(request: AuthenticatedRequest) -> AuthenticatedRequest:
    return require_platform_admin(request)


def _audit(
    conn,
    *,
    actor: UUID,
    target_type: str,
    target_id: UUID,
    action: str,
    previous_status: str | None,
    new_status: str,
    reason: str | None,
) -> None:
    conn.execute(
        text(
            """
            INSERT INTO osint.community_moderation_audit
                (actor_user_id, target_type, target_id, action,
                 previous_status, new_status, reason)
            VALUES
                (:actor, :target_type, :target_id, :action,
                 :previous_status, :new_status, :reason)
            """
        ),
        {
            "actor": actor,
            "target_type": target_type,
            "target_id": target_id,
            "action": action,
            "previous_status": previous_status,
            "new_status": new_status,
            "reason": reason,
        },
    )


@router.post("/api/v1/community/session", tags=["community"])
def create_session(request: Request) -> dict[str, object]:
    if tokens is None:
        raise HTTPException(503, "anonymous community sessions are not configured")
    _limit("session", request.client.host if request.client else "unknown")
    return {"token": tokens.issue(), "expires_in": tokens.ttl_seconds}


@router.get("/api/v1/community/threads", tags=["community"])
def list_threads(
    limit: Annotated[int, Query(ge=1, le=50)] = 20,
    offset: Annotated[int, Query(ge=0, le=10000)] = 0,
) -> dict[str, object]:
    with get_engine().begin() as conn:
        rows = conn.execute(
            text(
                """
                SELECT id, title, body, created_at FROM osint.community_posts
                WHERE post_type='thread' AND moderation_status='visible'
                ORDER BY created_at DESC, id DESC LIMIT :limit OFFSET :offset
                """
            ),
            {"limit": limit, "offset": offset},
        ).mappings().all()
    return {"items": [dict(row) for row in rows], "limit": limit, "offset": offset}


@router.get("/api/v1/community/threads/{thread_id}/comments", tags=["community"])
def list_comments(
    thread_id: UUID, limit: Annotated[int, Query(ge=1, le=100)] = 50
) -> dict[str, object]:
    with get_engine().begin() as conn:
        exists = conn.execute(
            text(
                """
                SELECT 1 FROM osint.community_posts
                WHERE id=:id AND post_type='thread' AND moderation_status='visible'
                """
            ),
            {"id": thread_id},
        ).scalar_one_or_none()
        if exists is None:
            raise HTTPException(404, "thread not found")
        rows = conn.execute(
            text(
                """
                SELECT id, body, created_at FROM osint.community_posts
                WHERE parent_post_id=:id AND post_type='comment'
                  AND moderation_status='visible'
                ORDER BY created_at, id LIMIT :limit
                """
            ),
            {"id": thread_id, "limit": limit},
        ).mappings().all()
    return {"items": [dict(row) for row in rows]}


@router.post("/api/v1/community/threads", status_code=202, tags=["community"])
def create_thread(
    payload: ThreadCreate,
    guest_session: Annotated[str | None, Header(alias="X-Satory-Guest-Session")] = None,
) -> dict[str, str]:
    identity = _identity(guest_session)
    _limit("thread", identity.hex())
    digest = hashlib.sha256((payload.title + "\n" + payload.body).encode()).digest()
    with get_engine().begin() as conn:
        duplicate = conn.execute(
            text(
                """
                SELECT 1 FROM osint.community_posts WHERE author_token_hash=:identity
                AND content_sha256=:digest AND created_at > now()-interval '1 hour' LIMIT 1
                """
            ),
            {"identity": identity, "digest": digest},
        ).scalar_one_or_none()
        if duplicate:
            raise HTTPException(409, "duplicate recent submission")
        post_id = conn.execute(
            text(
                """
                INSERT INTO osint.community_posts
                    (post_type,author_token_hash,title,body,content_sha256)
                VALUES ('thread',:identity,:title,:body,:digest) RETURNING id
                """
            ),
            {
                "identity": identity,
                "title": payload.title,
                "body": payload.body,
                "digest": digest,
            },
        ).scalar_one()
    return {"id": str(post_id), "status": "pending"}


@router.post("/api/v1/community/comments", status_code=202, tags=["community"])
def create_comment(
    payload: CommentCreate,
    guest_session: Annotated[str | None, Header(alias="X-Satory-Guest-Session")] = None,
) -> dict[str, str]:
    identity = _identity(guest_session)
    _limit("comment", identity.hex())
    digest = hashlib.sha256(payload.body.encode()).digest()
    with get_engine().begin() as conn:
        parent = conn.execute(
            text(
                """
                SELECT 1 FROM osint.community_posts
                WHERE id=:id AND post_type='thread' AND moderation_status='visible'
                """
            ),
            {"id": payload.parent_post_id},
        ).scalar_one_or_none()
        if parent is None:
            raise HTTPException(404, "visible thread not found")
        post_id = conn.execute(
            text(
                """
                INSERT INTO osint.community_posts
                    (post_type,parent_post_id,author_token_hash,body,content_sha256)
                VALUES ('comment',:parent,:identity,:body,:digest) RETURNING id
                """
            ),
            {
                "parent": payload.parent_post_id,
                "identity": identity,
                "body": payload.body,
                "digest": digest,
            },
        ).scalar_one()
    return {"id": str(post_id), "status": "pending"}


@router.post("/api/v1/community/threads/{thread_id}/reports", status_code=202, tags=["community"])
def report_thread(
    thread_id: UUID,
    payload: CommunityReportCreate,
    guest_session: Annotated[str | None, Header(alias="X-Satory-Guest-Session")] = None,
) -> dict[str, str]:
    identity = _identity(guest_session)
    _limit("report", identity.hex())
    with get_engine().begin() as conn:
        try:
            report_id = conn.execute(
                text(
                    """
                    INSERT INTO osint.community_reports
                        (post_id,reporter_token_hash,reason,details)
                    SELECT id,:identity,:reason,:details FROM osint.community_posts
                    WHERE id=:post AND post_type='thread' RETURNING id
                    """
                ),
                {
                    "post": thread_id,
                    "identity": identity,
                    "reason": payload.reason,
                    "details": payload.details,
                },
            ).scalar_one_or_none()
        except IntegrityError as exc:
            raise HTTPException(409, "already reported") from exc
        if report_id is None:
            raise HTTPException(404, "thread not found")
    return {"id": str(report_id), "status": "open"}


@router.post("/api/v1/feedback", status_code=202, tags=["feedback"])
def submit_feedback(
    payload: FeedbackCreate,
    guest_session: Annotated[str | None, Header(alias="X-Satory-Guest-Session")] = None,
) -> dict[str, str]:
    identity = _identity(guest_session)
    _limit("feedback", identity.hex())
    with get_engine().begin() as conn:
        item_id = conn.execute(
            text(
                """
                INSERT INTO osint.feedback_submissions
                    (submitter_token_hash,category,message,page_path)
                VALUES (:identity,:category,:message,:path) RETURNING id
                """
            ),
            {
                "identity": identity,
                "category": payload.category,
                "message": payload.message,
                "path": payload.page_path,
            },
        ).scalar_one()
    return {"id": str(item_id), "status": "new"}


# Moderator-only queues. Each endpoint authenticates a Satory identity and then
# checks the explicit platform-admin UUID allowlist; workspace roles are ignored.
@router.get("/api/v1/community/moderation/posts", tags=["community-moderation"])
def moderation_posts(
    request: Annotated[AuthenticatedRequest, Depends(get_request_context)],
    moderation_status: Annotated[
        str, Query(pattern="^(pending|visible|hidden|removed)$")
    ] = "pending",
    limit: Annotated[int, Query(ge=1, le=100)] = 50,
    offset: Annotated[int, Query(ge=0, le=10000)] = 0,
) -> dict[str, object]:
    _admin(request)
    with get_engine().begin() as conn:
        rows = conn.execute(
            text(
                """
                SELECT id, post_type, parent_post_id, title, body,
                       moderation_status, created_at
                FROM osint.community_posts
                WHERE moderation_status=:state
                ORDER BY created_at, id LIMIT :limit OFFSET :offset
                """
            ),
            {"state": moderation_status, "limit": limit, "offset": offset},
        ).mappings().all()
    return {"items": [dict(row) for row in rows], "limit": limit, "offset": offset}


@router.post("/api/v1/community/moderation/posts/{post_id}", tags=["community-moderation"])
def moderate_post(
    post_id: UUID,
    payload: PostModerationAction,
    request: Annotated[AuthenticatedRequest, Depends(get_request_context)],
) -> dict[str, str]:
    admin = _admin(request)
    new_status = {"approve": "visible", "hide": "hidden", "remove": "removed"}[
        payload.action
    ]
    with get_engine().begin() as conn:
        current = conn.execute(
            text(
                """
                SELECT moderation_status FROM osint.community_posts
                WHERE id=:id FOR UPDATE
                """
            ),
            {"id": post_id},
        ).scalar_one_or_none()
        if current is None:
            raise HTTPException(404, "community post not found")
        conn.execute(
            text(
                """
                UPDATE osint.community_posts
                SET moderation_status=:new_status, updated_at=now()
                WHERE id=:id
                """
            ),
            {"id": post_id, "new_status": new_status},
        )
        _audit(
            conn, actor=admin.user_id, target_type="post", target_id=post_id,
            action=payload.action, previous_status=current, new_status=new_status,
            reason=payload.reason,
        )
    return {"id": str(post_id), "status": new_status}


@router.get("/api/v1/community/moderation/reports", tags=["community-moderation"])
def moderation_reports(
    request: Annotated[AuthenticatedRequest, Depends(get_request_context)],
    queue_status: Annotated[str, Query(pattern="^(open|reviewing|resolved|dismissed)$")] = "open",
    limit: Annotated[int, Query(ge=1, le=100)] = 50,
    offset: Annotated[int, Query(ge=0, le=10000)] = 0,
) -> dict[str, object]:
    _admin(request)
    with get_engine().begin() as conn:
        rows = conn.execute(
            text(
                """
                SELECT r.id, r.post_id, r.reason, r.details, r.status, r.created_at,
                       p.title AS post_title
                FROM osint.community_reports r
                JOIN osint.community_posts p ON p.id=r.post_id
                WHERE r.status=:state
                ORDER BY r.created_at, r.id LIMIT :limit OFFSET :offset
                """
            ),
            {"state": queue_status, "limit": limit, "offset": offset},
        ).mappings().all()
    return {"items": [dict(row) for row in rows], "limit": limit, "offset": offset}


@router.post("/api/v1/community/moderation/reports/{report_id}", tags=["community-moderation"])
def moderate_report(
    report_id: UUID,
    payload: ReportQueueAction,
    request: Annotated[AuthenticatedRequest, Depends(get_request_context)],
) -> dict[str, str]:
    admin = _admin(request)
    new_status = {
        "mark_reviewing": "reviewing",
        "resolve": "resolved",
        "dismiss": "dismissed",
    }[payload.action]
    with get_engine().begin() as conn:
        current = conn.execute(
            text("SELECT status FROM osint.community_reports WHERE id=:id FOR UPDATE"),
            {"id": report_id},
        ).scalar_one_or_none()
        if current is None:
            raise HTTPException(404, "community report not found")
        conn.execute(
            text("UPDATE osint.community_reports SET status=:state WHERE id=:id"),
            {"id": report_id, "state": new_status},
        )
        _audit(
            conn, actor=admin.user_id, target_type="report", target_id=report_id,
            action=payload.action, previous_status=current, new_status=new_status,
            reason=payload.reason,
        )
    return {"id": str(report_id), "status": new_status}


@router.get("/api/v1/community/moderation/feedback", tags=["community-moderation"])
def moderation_feedback(
    request: Annotated[AuthenticatedRequest, Depends(get_request_context)],
    queue_status: Annotated[str, Query(pattern="^(new|reviewing|resolved|closed)$")] = "new",
    limit: Annotated[int, Query(ge=1, le=100)] = 50,
    offset: Annotated[int, Query(ge=0, le=10000)] = 0,
) -> dict[str, object]:
    _admin(request)
    with get_engine().begin() as conn:
        rows = conn.execute(
            text(
                """
                SELECT id, category, message, page_path, status, created_at
                FROM osint.feedback_submissions
                WHERE status=:state
                ORDER BY created_at, id LIMIT :limit OFFSET :offset
                """
            ),
            {"state": queue_status, "limit": limit, "offset": offset},
        ).mappings().all()
    return {"items": [dict(row) for row in rows], "limit": limit, "offset": offset}


@router.post("/api/v1/community/moderation/feedback/{feedback_id}", tags=["community-moderation"])
def moderate_feedback(
    feedback_id: UUID,
    payload: FeedbackQueueAction,
    request: Annotated[AuthenticatedRequest, Depends(get_request_context)],
) -> dict[str, str]:
    admin = _admin(request)
    if payload.action == "mark_reviewing":
        new_status = "reviewing"
    elif payload.action == "resolve":
        new_status = "resolved"
    else:
        new_status = "closed"
    with get_engine().begin() as conn:
        current = conn.execute(
            text("SELECT status FROM osint.feedback_submissions WHERE id=:id FOR UPDATE"),
            {"id": feedback_id},
        ).scalar_one_or_none()
        if current is None:
            raise HTTPException(404, "feedback item not found")
        conn.execute(
            text("UPDATE osint.feedback_submissions SET status=:state WHERE id=:id"),
            {"id": feedback_id, "state": new_status},
        )
        _audit(
            conn, actor=admin.user_id, target_type="feedback", target_id=feedback_id,
            action=payload.action, previous_status=current, new_status=new_status,
            reason=payload.reason,
        )
    return {"id": str(feedback_id), "status": new_status}
