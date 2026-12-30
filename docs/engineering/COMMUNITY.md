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

New content defaults to `pending`; public feeds must select only `visible` rows. This is deliberate fail-closed moderation. Reports and feedback are not public.

The database role receives access only through the API. These tables do not expose direct database credentials or an unauthenticated database interface.

## Input contracts

`src/satory/community.py` defines strict Pydantic request models:
- Thread title: 1–180 characters; body: 1–8,000.
- Comment body: 1–8,000 characters and a required parent UUID.
- Report reasons: spam, harassment, illegal, privacy, other.
- Feedback categories: bug, idea, general; message max 8,000; optional page path max 500.
- Unknown fields and blank text are rejected.

## Abuse controls still required before public launch

- Shared Redis rate limits for thread creation, comments, reports and feedback, with separate quotas.
- Duplicate-content throttling and per-token report deduplication.
- Adaptive CAPTCHA/challenge for suspicious activity.
- Moderation queue and authenticated moderator actions; pending content must never appear in public feeds.
- Uploads disabled in the first MVP; when added, enforce MIME/size limits, malware scanning and isolated object storage.
- No public IP, email or device fingerprint display. Minimize retention and avoid raw IP logging for these endpoints.

## Implementation status

Implemented in this increment:
- PostgreSQL migration and indexes.
- Strict request validation contracts and focused tests.

Not implemented yet:
- HTTP routes and public UI.
- Session/token issuance and rate-limit wiring.
- Moderator queue/actions, CAPTCHA and attachment pipeline.
- Runtime PostgreSQL/CI verification.

Do not describe the board as live until the API, moderation path and abuse controls are implemented and tested.


## API increment — 30 December 2026

Implemented in code:
- `POST /api/v1/community/session` issues a stateless HMAC-signed anonymous token (30-day TTL); only its SHA-256 digest is stored with submissions.
- `GET /api/v1/community/threads` and `GET /api/v1/community/threads/{id}/comments` return visible content only.
- `POST /api/v1/community/threads`, `POST /api/v1/community/comments`, `POST /api/v1/community/threads/{id}/reports`, and `POST /api/v1/feedback` accept anonymous session tokens.
- Redis-backed independent limits: session issuance 10/hour per client network subject; threads 3/5 min per anonymous identity; comments 20/5 min; reports 10/hour; feedback 5/hour. Redis failure or missing configuration fails closed with 503.
- Duplicate thread content is rejected for the same anonymous identity within one hour. Reports are unique per post and anonymous identity.
- Required configuration: `SATORY_COMMUNITY_SESSION_SECRET` with at least 32 characters and `SATORY_REDIS_URL`. CORS allows POST and the guest-session header.

Not yet implemented:
- Authenticated moderator queue/actions and any way to approve pending posts; therefore no submitted content is publicly visible yet.
- CAPTCHA, frontend screens, attachments, feedback status lookup, and integration/runtime verification.
- Trust the request client IP only when the reverse proxy is configured to set it safely; Redis stores a digest, not the raw subject.
