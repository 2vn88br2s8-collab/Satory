from datetime import datetime
from typing import Annotated, Literal

import httpx
from fastapi import Depends, FastAPI, HTTPException, Query, status
from fastapi.concurrency import run_in_threadpool
from fastapi.encoders import jsonable_encoder
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from redis.exceptions import RedisError
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError, SQLAlchemyError

from satori.ai_chat import router as ai_chat_router
from satori.ai_credentials import AICredentialInput, AICredentialVault, CredentialVaultError
from satori.ai_gateway import AIProviderRegistry
from satori.auth import AuthenticatedRequest, get_request_context
from satori.community_api import router as community_router
from satori.core.config import get_settings
from satori.db import check_database
from satori.factcheck_api import router as factcheck_router
from satori.ingestion.embeddings import HttpEmbeddingProvider
from satori.ingestion.models import SourceFetchError
from satori.map import PostgresMapService
from satori.monitoring import router as monitoring_router
from satori.news_api import router as news_router
from satori.overpass import OverpassService, RedisOverpassResponseCache
from satori.planning import router as planning_router
from satori.rate_limit import SlidingWindowRateLimiter
from satori.redis_rate_limit import RedisSlidingWindowRateLimiter
from satori.research import router as research_router
from satori.scenarios import router as scenarios_router
from satori.search import BGE_M3_MODEL_KEY, PostgresSearchService
from satori.shade_control_client import ShadeControlClient, ShadeControlClientError
from satori.shadow_api import create_shade_router
from satori.shadow_redis import RedisShadowSessionBroker

settings = get_settings()
search_service = PostgresSearchService()
map_service = PostgresMapService()
shadow_session_broker = (
    RedisShadowSessionBroker(settings.redis_url) if settings.redis_url else None
)
shade_control_client = (
    ShadeControlClient(
        settings.shade_control_url,
        settings.shade_control_secret.get_secret_value(),
        timeout_seconds=settings.shade_control_timeout_seconds,
        ca_file=settings.shade_control_ca_file,
        client_cert_file=settings.shade_control_client_cert_file,
        client_key_file=settings.shade_control_client_key_file,
    )
    if settings.shade_control_url and settings.shade_control_secret
    else None
)
overpass_service = OverpassService(
    cache=(RedisOverpassResponseCache(settings.redis_url) if settings.redis_url else None)
)
osm_rate_limiter = (
    RedisSlidingWindowRateLimiter(
        settings.redis_url,
        limit=settings.osm_rate_limit_requests,
        window_seconds=settings.osm_rate_limit_window_seconds,
    )
    if settings.redis_url
    else SlidingWindowRateLimiter(
        limit=settings.osm_rate_limit_requests,
        window_seconds=settings.osm_rate_limit_window_seconds,
    )
)
app = FastAPI(
    title=settings.app_name,
    version="0.1.0",
    description="Initial API foundation for the Satori platform.",
)
app.include_router(community_router)
app.include_router(news_router)
app.include_router(factcheck_router)
app.include_router(scenarios_router)
app.include_router(planning_router)
app.include_router(research_router)
app.include_router(monitoring_router)
app.include_router(ai_chat_router)
if shadow_session_broker is not None and shade_control_client is not None:
    app.include_router(
        create_shade_router(
            shadow_session_broker,
            shade_control_client,
            allowed_origins=set(settings.cors_allowed_origins),
        )
    )
if shade_control_client is not None:
    app.add_event_handler("shutdown", shade_control_client.aclose)
if settings.cors_allowed_origins:
    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_allowed_origins,
        allow_credentials=shade_control_client is not None,
        allow_methods=["GET", "POST", "PUT", "DELETE"],
        allow_headers=[
            "Accept", "Authorization", "Content-Type", "X-Workspace-ID",
            "X-Satory-Guest-Session",
        ],
        max_age=600,
    )

@app.exception_handler(RequestValidationError)
async def redact_ai_credential_validation_errors(
    request, exc: RequestValidationError
) -> JSONResponse:
    errors = exc.errors()
    if request.url.path.startswith("/api/v1/ai/credentials"):
        for error in errors:
            if error.get("loc", ())[-1:] == ("api_key",):
                error["input"] = "[REDACTED]"
    return JSONResponse(
        status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
        content={"detail": jsonable_encoder(errors)},
    )



@app.get("/health/live", tags=["health"])
def live() -> dict[str, str]:
    return {"status": "ok"}


@app.get("/health/ready", tags=["health"])
async def ready() -> dict[str, str]:
    try:
        check_database()
    except SQLAlchemyError as exc:
        raise HTTPException(status_code=503, detail="database unavailable") from exc
    if isinstance(osm_rate_limiter, RedisSlidingWindowRateLimiter):
        try:
            osm_rate_limiter.ping()
        except RedisError as exc:
            raise HTTPException(
                status_code=503,
                detail="shared rate-limit service unavailable",
            ) from exc
    if shadow_session_broker is not None:
        try:
            shadow_session_broker.ping()
        except RedisError as exc:
            raise HTTPException(
                status_code=503,
                detail="shared Shade session service unavailable",
            ) from exc
    if shade_control_client is not None:
        try:
            await shade_control_client.ping()
        except ShadeControlClientError as exc:
            raise HTTPException(
                status_code=503,
                detail="private Shade controller unavailable",
            ) from exc
    return {"status": "ready", "database": "ok"}


@app.get("/api/v1/me", tags=["identity"])
def me(
    request: Annotated[AuthenticatedRequest, Depends(get_request_context)],
) -> dict[str, str | None]:
    return {
        "user_id": str(request.user_id),
        "display_name": request.display_name,
        "workspace_id": str(request.workspace_id) if request.workspace_id else None,
        "workspace_role": request.workspace_role,
    }


@app.get("/api/v1/workspace-context", tags=["identity"])
def workspace_context(
    request: Annotated[AuthenticatedRequest, Depends(get_request_context)],
) -> dict[str, str]:
    if request.workspace_id is None or request.workspace_role is None:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="X-Workspace-ID header is required",
        )
    return {
        "workspace_id": str(request.workspace_id),
        "user_id": str(request.user_id),
        "role": request.workspace_role,
    }


@app.get("/api/v1/ai/providers", tags=["ai"])
def ai_providers(
    request: Annotated[AuthenticatedRequest, Depends(get_request_context)],
) -> dict[str, object]:
    encryption_key = getattr(settings, "ai_credentials_encryption_key", None)
    registry = AIProviderRegistry(
        settings.ai_providers,
        zero_cost=settings.ai_zero_cost,
        include_uncredentialed=bool(
            encryption_key and encryption_key.get_secret_value()
        ),
    )
    return {
        "zero_cost": registry.zero_cost,
        "providers": registry.list_available(),
    }


@app.get("/api/v1/ai/credentials", tags=["ai"])
def list_ai_credentials(
    request: Annotated[AuthenticatedRequest, Depends(get_request_context)],
) -> dict[str, object]:
    if request.workspace_id is not None:
        rows = request.connection.execute(
            text(
                """
                SELECT provider_id, key_last_four, created_at, updated_at
                FROM osint.ai_provider_credentials
                WHERE workspace_id = :workspace_id
                ORDER BY provider_id
                """
            ),
            {"workspace_id": request.workspace_id},
        ).mappings()
        scope = "workspace"
    else:
        rows = request.connection.execute(
            text(
                """
                SELECT provider_id, key_last_four, created_at, updated_at
                FROM osint.ai_provider_credentials
                WHERE user_id = :user_id
                ORDER BY provider_id
                """
            ),
            {"user_id": request.user_id},
        ).mappings()
        scope = "user"
    return {
        "scope": scope,
        "credentials": [
            {
                "provider_id": row["provider_id"],
                "key_last_four": row["key_last_four"],
                "created_at": row["created_at"],
                "updated_at": row["updated_at"],
            }
            for row in rows
        ],
    }


@app.put("/api/v1/ai/credentials", tags=["ai"])
def save_ai_credential(
    payload: AICredentialInput,
    request: Annotated[AuthenticatedRequest, Depends(get_request_context)],
) -> dict[str, str]:
    provider = next(
        (
            item
            for item in settings.ai_providers
            if item.id == payload.provider_id
            and item.enabled
            and item.kind == "cloud"
            and item.requires_api_key
        ),
        None,
    )
    if provider is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="AI provider is not available for user credentials",
        )
    if (
        request.workspace_id is not None
        and request.workspace_role not in {"owner", "admin"}
    ):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="workspace owner or admin role is required to manage shared credentials",
        )
    try:
        vault = AICredentialVault(settings.ai_credentials_encryption_key)
        encrypted = vault.encrypt(
            payload.api_key.get_secret_value(),
            provider_id=payload.provider_id,
            user_id=request.user_id if request.workspace_id is None else None,
            workspace_id=request.workspace_id,
        )
    except CredentialVaultError as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="AI credential vault is unavailable or misconfigured",
        ) from exc

    scope_filter = (
        "user_id IS NOT DISTINCT FROM :user_id "
        "AND workspace_id IS NOT DISTINCT FROM :workspace_id"
    )
    params = {
        "provider_id": payload.provider_id,
        "user_id": request.user_id if request.workspace_id is None else None,
        "workspace_id": request.workspace_id,
        "ciphertext": encrypted.ciphertext,
        "nonce": encrypted.nonce,
        "key_version": encrypted.key_version,
        "key_last_four": payload.api_key.get_secret_value()[-4:],
        "created_by": request.user_id,
    }
    existing_id = request.connection.execute(
        text(
            f"""
            SELECT id
            FROM osint.ai_provider_credentials
            WHERE provider_id = :provider_id AND {scope_filter}
            FOR UPDATE
            """
        ),
        params,
    ).scalar_one_or_none()
    try:
        if existing_id is None:
            row = request.connection.execute(
                text(
                    """
                    INSERT INTO osint.ai_provider_credentials (
                        user_id, workspace_id, provider_id, ciphertext, nonce,
                        key_version, key_last_four, created_by
                    )
                    VALUES (
                        :user_id, :workspace_id, :provider_id, :ciphertext, :nonce,
                        :key_version, :key_last_four, :created_by
                    )
                    RETURNING id
                    """
                ),
                params,
            ).scalar_one()
        else:
            row = request.connection.execute(
                text(
                    """
                    UPDATE osint.ai_provider_credentials
                    SET ciphertext = :ciphertext,
                        nonce = :nonce,
                        key_version = :key_version,
                        key_last_four = :key_last_four,
                        updated_at = now()
                    WHERE id = :credential_id
                    RETURNING id
                    """
                ),
                {**params, "credential_id": existing_id},
            ).scalar_one()
    except IntegrityError as exc:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="AI credential changed concurrently; retry the request",
        ) from exc
    return {
        "status": "stored",
        "credential_id": str(row),
        "provider_id": payload.provider_id,
        "scope": "workspace" if request.workspace_id else "user",
        "key_last_four": payload.api_key.get_secret_value()[-4:],
    }


@app.delete("/api/v1/ai/credentials/{provider_id}", tags=["ai"])
def delete_ai_credential(
    provider_id: str,
    request: Annotated[AuthenticatedRequest, Depends(get_request_context)],
) -> dict[str, str]:
    if (
        request.workspace_id is not None
        and request.workspace_role not in {"owner", "admin"}
    ):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="workspace owner or admin role is required to manage shared credentials",
        )
    result = request.connection.execute(
        text(
            """
            DELETE FROM osint.ai_provider_credentials
            WHERE provider_id = :provider_id
              AND user_id IS NOT DISTINCT FROM :user_id
              AND workspace_id IS NOT DISTINCT FROM :workspace_id
            RETURNING provider_id
            """
        ),
        {
            "provider_id": provider_id,
            "user_id": request.user_id if request.workspace_id is None else None,
            "workspace_id": request.workspace_id,
        },
    ).scalar_one_or_none()
    if result is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="AI credential not found",
        )
    return {"status": "deleted", "provider_id": result}


@app.get("/api/v1/map/events", tags=["map"])
def map_events(
    request: Annotated[AuthenticatedRequest, Depends(get_request_context)],
    west: Annotated[float, Query(ge=-180, le=180)],
    south: Annotated[float, Query(ge=-90, le=90)],
    east: Annotated[float, Query(ge=-180, le=180)],
    north: Annotated[float, Query(ge=-90, le=90)],
    start_at: datetime | None = None,
    end_at: datetime | None = None,
    event_type: Annotated[str | None, Query(max_length=60)] = None,
    limit: Annotated[int, Query(ge=1, le=5000)] = 1000,
) -> dict[str, object]:
    if south >= north:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="south must be less than north",
        )
    if start_at is not None and end_at is not None and start_at > end_at:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="start_at must not be after end_at",
        )
    return map_service.events(
        request.connection,
        west=west,
        south=south,
        east=east,
        north=north,
        start_at=start_at,
        end_at=end_at,
        event_type=event_type,
        limit=limit,
    )


@app.get("/api/v1/map/osm", tags=["map"])
async def osm_map_layer(
    request: Annotated[AuthenticatedRequest, Depends(get_request_context)],
    layer: Annotated[
        Literal[
            "industrial-sites",
            "government-institutions",
            "places-and-landmarks",
            "telephone-directory",
        ],
        Query(),
    ],
    west: Annotated[float, Query(ge=-180, le=180)],
    south: Annotated[float, Query(ge=-90, le=90)],
    east: Annotated[float, Query(ge=-180, le=180)],
    north: Annotated[float, Query(ge=-90, le=90)],
) -> dict[str, object]:
    if west >= east or south >= north:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="Invalid map bounding box",
        )
    try:
        retry_after = await run_in_threadpool(
            osm_rate_limiter.check, str(request.user_id)
        )
    except RedisError as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="shared rate-limit service unavailable",
        ) from exc
    if retry_after is not None:
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail="OSM map request rate limit exceeded",
            headers={"Retry-After": str(retry_after)},
        )
    try:
        result = await overpass_service.fetch(
            layer, west=west, south=south, east=east, north=north
        )
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=str(exc)
        ) from exc
    except SourceFetchError as exc:
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail="OpenStreetMap data source unavailable",
        ) from exc
    return {
        "type": "OSMElementCollection",
        "source": "OpenStreetMap",
        "layer": layer,
        "cache_hit": result.cache_hit,
        "candidate_count": result.candidate_count,
        "truncated": result.truncated,
        "elements": result.elements,
    }


@app.get("/api/v1/search", tags=["search"])
async def search_documents(
    request: Annotated[AuthenticatedRequest, Depends(get_request_context)],
    q: Annotated[str, Query(min_length=1, max_length=500)],
    limit: Annotated[int, Query(ge=1, le=50)] = 20,
    mode: Annotated[Literal["lexical", "semantic", "hybrid"], Query()] = "lexical",
) -> dict[str, object]:
    normalized_query = q.strip()
    if not normalized_query:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="search query must contain non-whitespace characters",
        )
    if mode == "lexical":
        results = search_service.search(
            request.connection, normalized_query, limit=limit
        )
    else:
        if not settings.embedding_endpoint:
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail="semantic search is not configured",
            )
        if (
            settings.embedding_model_key != BGE_M3_MODEL_KEY
            or settings.embedding_dimension != 1024
        ):
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail="configured embedding model does not match the active vector index",
            )
        try:
            async with httpx.AsyncClient(
                timeout=httpx.Timeout(120.0, connect=5.0)
            ) as client:
                provider = HttpEmbeddingProvider(
                    client,
                    settings.embedding_endpoint,
                    model_key=settings.embedding_model_key,
                    dimension=settings.embedding_dimension,
                    api_key=settings.embedding_api_key,
                )
                query_vector = (await provider.embed([normalized_query]))[0]
        except (httpx.HTTPError, ValueError) as exc:
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail="embedding provider unavailable",
            ) from exc

        if mode == "semantic":
            results = search_service.semantic_search(
                request.connection, query_vector, limit=limit
            )
        else:
            results = search_service.hybrid_search(
                request.connection, normalized_query, query_vector, limit=limit
            )
    return {
        "query": normalized_query,
        "mode": mode,
        "count": len(results),
        "results": results,
    }
