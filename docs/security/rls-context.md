# Database row-level security context

The second Alembic revision enables RLS on user/workspace-owned tables. The
application connects as the non-owner `satory_app` role; schema migrations use
the separate `satory_admin` connection.

Before querying workspace-owned data, an authenticated API transaction must:

1. Validate the user's identity with the configured authentication provider.
2. Verify that the user is a member of the selected workspace.
3. Begin a database transaction.
4. Call `satory.db.set_rls_context(connection, user_id=..., workspace_id=...)`.
5. Perform all scoped queries in that same transaction, then commit or roll back.

Never derive these identifiers from untrusted request headers or query parameters.
The database role and credentials must remain server-side. Transaction-local
settings prevent context leaking through pooled connections after commit/rollback.

The current API has no authentication endpoints and does not yet set this
context. It therefore must not expose workspace data until authentication,
membership validation, and request-scoped transaction handling are implemented
and tested. RLS is defense in depth; it does not protect against a compromised
application process or arbitrary SQL execution using the shared application role.

The initial development bootstrap creates `satory_app` only when PostgreSQL
initializes a fresh data volume. If an existing volume predates the role-init
script, create/update the role manually before applying the RLS migration.


Current visibility defaults are intentionally conservative: research, scenario,
and planning runs are visible to their creator and workspace administrators;
monitoring rules are shared with workspace members; subscriptions and alert
deliveries are scoped to the individual user. Broader team sharing should be
introduced only with explicit product rules and corresponding policy tests.
