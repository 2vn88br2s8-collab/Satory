from collections.abc import Iterator
from dataclasses import dataclass
from functools import lru_cache
from typing import Annotated
from uuid import UUID

import jwt
from fastapi import Depends, Header, HTTPException, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from jwt.exceptions import InvalidTokenError, PyJWKClientError
from sqlalchemy import text
from sqlalchemy.engine import Connection

from satori.core.config import Settings, get_settings
from satori.db import get_engine, set_rls_context

_bearer = HTTPBearer(auto_error=False)
_bearer_dependency = Depends(_bearer)
_workspace_header = Header(default=None, alias="X-Workspace-ID")


@dataclass(frozen=True, slots=True)
class AuthenticatedRequest:
    user_id: UUID
    display_name: str | None
    workspace_id: UUID | None
    workspace_role: str | None
    connection: Connection


def require_platform_admin(
    request: AuthenticatedRequest, settings: Settings | None = None
) -> AuthenticatedRequest:
    """Require an explicitly configured Satory platform-admin user ID.

    Workspace owner/admin roles and provider/model claims never grant this role.
    An empty or missing allowlist denies access.
    """
    configured = settings or get_settings()
    if request.user_id not in configured.platform_admin_user_ids:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Satory platform administrator privileges are required",
        )
    return request


@lru_cache(maxsize=8)
def _jwks_client(url: str) -> jwt.PyJWKClient:
    return jwt.PyJWKClient(url, cache_keys=True, lifespan=300)


def verify_access_token(token: str, settings: Settings) -> dict:
    if not all((settings.oidc_issuer, settings.oidc_audience, settings.oidc_jwks_url)):
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="OIDC authentication is not configured",
        )
    try:
        signing_key = _jwks_client(settings.oidc_jwks_url).get_signing_key_from_jwt(token)
        claims = jwt.decode(
            token,
            signing_key.key,
            algorithms=["RS256"],
            audience=settings.oidc_audience,
            issuer=settings.oidc_issuer,
            options={"require": ["exp", "iat", "sub"]},
        )
    except (InvalidTokenError, PyJWKClientError, ValueError) as exc:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="invalid access token",
            headers={"WWW-Authenticate": "Bearer"},
        ) from exc
    if not isinstance(claims.get("sub"), str) or not claims["sub"]:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="access token has no subject",
            headers={"WWW-Authenticate": "Bearer"},
        )
    return claims


def get_request_context(
    credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(_bearer)],
    workspace_id: Annotated[UUID | None, Header(alias="X-Workspace-ID")] = None,
) -> Iterator[AuthenticatedRequest]:
    if credentials is None or credentials.scheme.lower() != "bearer":
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="bearer access token required",
            headers={"WWW-Authenticate": "Bearer"},
        )

    claims = verify_access_token(credentials.credentials, get_settings())
    subject = claims["sub"]

    # Keep the transaction open for the request so transaction-local RLS context
    # applies to every query made through this connection and is cleared on exit.
    with get_engine().begin() as connection:
        user_id = connection.execute(
            text("SELECT osint.resolve_user_id(:external_subject)"),
            {"external_subject": subject},
        ).scalar_one_or_none()
        if user_id is None:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="authenticated identity is not provisioned in Satory",
            )

        set_rls_context(
            connection,
            user_id=str(user_id),
            workspace_id=str(workspace_id) if workspace_id else "",
        )
        user = connection.execute(
            text(
                """
                SELECT id, display_name, status
                FROM osint.app_users
                WHERE id = :user_id
                """
            ),
            {"user_id": user_id},
        ).mappings().first()
        if user is None or user["status"] != "active":
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Satory user is disabled or unavailable",
            )

        role = None
        if workspace_id is not None:
            role = connection.execute(
                text(
                    """
                    SELECT role
                    FROM osint.workspace_members
                    WHERE workspace_id = :workspace_id
                      AND user_id = :user_id
                    """
                ),
                {"workspace_id": workspace_id, "user_id": user_id},
            ).scalar_one_or_none()
            if role is None:
                raise HTTPException(
                    status_code=status.HTTP_403_FORBIDDEN,
                    detail="user is not a member of the selected workspace",
                )

        yield AuthenticatedRequest(
            user_id=user["id"],
            display_name=user["display_name"],
            workspace_id=workspace_id,
            workspace_role=role,
            connection=connection,
        )
