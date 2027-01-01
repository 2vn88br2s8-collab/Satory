# Anonymous community and product feedback

Updated: 2026-12-30

## Scope
The first data-model slice supports anonymous discussion threads and comments, reports on posts, and separate Satori product feedback (bugs, ideas, general feedback). No Satori account is required to read or submit. Anonymous tokens are stored only as SHA-256 digests; raw IP addresses are not part of the schema.

## Data model
Migration `0015_community_feedback` adds:
- `osint.community_posts`: thread/comment hierarchy, content digest, moderation state and anonymous author digest.
- `osint.community_reports`: one report per post and anonymous reporter digest, allowlisted reason and review status.
- `osint.feedback_submissions`: separate feedback queue with category and status.

Migration `0016_community_moderation_audit` adds an append-only moderation audit table with actor, target, action, previous/new state, optional reason and timestamp. The application role receives SELECT/INSERT only on this audit table.

## Public API
- `POST /api/v1/community/session`: stateless HMAC-signed anonymous session (30-day TTL).
- `GET /api/v1/community/threads` and `GET /api/v1/community/threads/{id}/comments`: visible-only public reads.
- Anonymous thread/comment creation, reports and separate feedback submission.
- Shared Redis sliding-window quotas. Missing/unavailable Redis fails closed with 503.
- Duplicate thread submission and duplicate report protections.
- New posts/comments remain pending and do not appear publicly until approved.

## Platform-admin moderation API
Moderator endpoints require both a verified OIDC-backed Satory identity and membership in the explicit `SATORY_PLATFORM_ADMIN_USER_IDS` UUID allowlist. Workspace owner/admin roles and model/provider claims never grant platform-admin access. The allowlist is empty by default.

Queues:
- `GET /api/v1/community/moderation/posts` — pending/visible/hidden/removed posts and comments.
- `GET /api/v1/community/moderation/reports` — open/reviewing/resolved/dismissed reports.
- `GET /api/v1/community/moderation/feedback` — new/reviewing/resolved/closed feedback.

Actions:
- `POST /api/v1/community/moderation/posts/{id}` — approve, hide or remove.
- `POST /api/v1/community/moderation/reports/{id}` — mark_reviewing, resolve or dismiss.
- `POST /api/v1/community/moderation/feedback/{id}` — mark_reviewing, resolve or close.

Every successful action and state transition is recorded in `osint.community_moderation_audit` within the same database transaction as the state update. The audit table is append-only for the application DB role. Queue reads and actions are bounded and use typed inputs.

## Required configuration
- `SATORY_COMMUNITY_SESSION_SECRET`: at least 32 characters.
- `SATORY_REDIS_URL`: shared Redis service.
- `SATORY_PLATFORM_ADMIN_USER_IDS`: JSON array of verified, provisioned Satory user UUIDs. Keep `[]` until the owner's and Irisha's identities have been confirmed.

## Frontend

- The existing Cesium globe shell now includes a community panel with approved-thread feed, anonymous thread/comment submission, thread reports, and separate bug/idea/general feedback.
- The moderation tab uses the authenticated platform-admin API for post, report and feedback queues/actions. It does not infer admin rights from workspace roles.
- Guest tokens are held only in page memory; user-generated text is escaped before DOM rendering.
- File uploads remain disabled. Playwright coverage was added for XSS-safe rendering, anonymous session headers, feedback references and non-admin denial.

## Remaining before public launch
- Map and verify the two platform-admin UUIDs in deployment; no IDs are assumed or populated here.
- Frontend imageboard, moderation and feedback screens.
- CAPTCHA/adaptive challenge.
- Feedback status/reference lookup.
- Uploads disabled in MVP; future uploads require MIME/size limits, malware scanning and isolated object storage.
- Runtime PostgreSQL/API verification and exact-head CI.

Do not describe the board as live until moderation, abuse controls, frontend and required integration checks are complete.
