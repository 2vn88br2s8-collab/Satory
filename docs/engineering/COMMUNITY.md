# Anonymous community and product feedback

Updated: 2026-12-30

## Scope
The first data-model slice supports:
- Anonymous discussion threads and comments.
- Reports on individual posts.
- Separate Satory product feedback: bug reports, ideas, and general feedback.

No Satory account is required to read or submit. Anonymous tokens are represented in storage only by SHA-256 digests; raw IP addresses are not part of the schema.

## Data model
Migration `0015_community_feedback` adds:
- `osint.community_posts`: thread/comment hierarchy, content digest, moderation state and anonymous author digest.
- `osint.community_reports`: one report per post and anonymous reporter digest, allowlisted reason and review status.
- `osint.feedback_submissions`: separate feedback queue with category and status.

New content defaults to `pending`; public feeds must select only `visible` rows. Reports and feedback remain private.

## API
Implemented:
- `POST /api/v1/community/session`: stateless HMAC-signed anonymous session (30-day TTL).
- `GET /api/v1/community/threads` and `GET /api/v1/community/threads/{id}/comments`: visible-only public reads.
- Anonymous thread/comment creation, reports and separate feedback submission.
- Shared Redis sliding-window quotas. Missing/unavailable Redis fails closed with 503.
- Duplicate thread submission and duplicate report protections.

Required settings:
- `SATORY_COMMUNITY_SESSION_SECRET`: at least 32 characters.
- `SATORY_REDIS_URL`: shared Redis service.

## Moderation security boundary
- Satory platform administration is distinct from workspace owner/admin membership.
- Added `SATORY_PLATFORM_ADMIN_USER_IDS`, an explicit set of provisioned Satory user UUIDs. Empty by default; an ordinary workspace administrator is not elevated.
- Added `require_platform_admin` as a fail-closed authorization primitive. It is not yet wired to moderation routes.
- The two intended platform administrators must be mapped to their exact provisioned Satory user UUIDs during deployment. Do not populate this allowlist from model/provider claims, workspace roles, display names or email text.
- Until the identity mapping and moderator endpoints are completed, pending content remains invisible and no moderation UI is available.

## Remaining before public launch
- Authenticated moderator queue/actions, with audit records and tests.
- Explicit deployment mapping for the two platform administrators.
- CAPTCHA/adaptive challenge.
- Frontend imageboard and feedback screens.
- Feedback status/reference lookup.
- Uploads disabled in MVP; future uploads require MIME/size limits, malware scanning and isolated object storage.
- Runtime PostgreSQL/API verification and exact-head CI.

Do not describe the board as live until moderation, abuse controls, frontend and required integration checks are complete.
