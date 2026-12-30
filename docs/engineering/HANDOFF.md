

## Community moderation API — 30 December 2026

- Added Alembic migration `0016_community_moderation_audit`, creating append-only `osint.community_moderation_audit` with actor FK, target type/ID, action, old/new status, optional reason and timestamp. App DB role has SELECT/INSERT only.
- Added authenticated platform-admin queues for posts/comments, reports and feedback; added typed actions to approve/hide/remove posts, advance/resolve/dismiss reports, and advance/resolve/close feedback.
- Every successful action updates the target and inserts its audit record in the same transaction. Public endpoints still return visible-only content; pending items remain hidden.
- All six moderator endpoints call the explicit platform-admin allowlist guard. Workspace admin membership alone is denied. The allowlist remains empty until the owner's and Irisha's provisioned UUIDs are confirmed in deployment.
- Added focused tests for action payload allowlists and denial of every moderator endpoint to a non-platform workspace admin.
- Commits: migration `9daa32fae5038d672bc360549f4a8992bc247257`, moderation contracts `0bb49dd11d5f54b117885d6682eb9bf60e885f74`, API `7cba0379635da64ff4e6aadf9e3386c635866e1a`, tests `e8c61d1f0663bf3b3c8a935c8f6830db3f94435e`, environment config `a429e5b84455cdcfe30ab590e44803b3294ee6ce`.
- No frontend moderator interface, CAPTCHA, feedback status lookup or upload support yet. Runtime migration/API tests and exact-head CI remain outstanding; do not claim validation.
- PR #2 remains Draft/open/unmerged.


- Follow-up hardening: split report and feedback moderation payloads into distinct action allowlists so reports cannot receive the feedback-only `close` action and feedback cannot receive report-only `dismiss`. Added regression tests. Commits: `8df4e87827164d99783d85356ca830cbc99821b2`, `f045cb58da5313264283bb3a647f4be33cbd26e0`, `4a329be25b33d5b074ca54634e8965f394856db8`.
