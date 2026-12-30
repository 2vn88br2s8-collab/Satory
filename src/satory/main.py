from datetime import datetime
from typing import Annotated, Literal

import httpx
from fastapi import Depends, FastAPI, HTTPException, Query, status
from fastapi.concurrency import run_in_threadpool
from fastapi.middleware.cors import CORSMiddleware
from redis.exceptions import RedisError
from sqlalchemy.exc import SQLAlchemyError

from satory.ai_gateway import AIProviderRegistry
from satory.auth import AuthenticatedRequest, get_request_context
from satory.core.config import get_settings
from satory.db import check_database
from satory.ingestion.embeddings import HttpEmbeddingProvider
from satory.ingestion.models import SourceFetchError
from satory.map import PostgresMapService
from satory.overpass import OverpassService, RedisOverpassResponseCache
from satory.rate_limit import SlidingWindowRateLimiter
from satory.redis_rate_limit import RedisSlidingWindowRateLimiter
from satory.search import BGE_M3_MODEL_KEY, PostgresSearchService

settings = get_settings()
search_service = PostgresSearchService()
map_service = PostgresMapService()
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
    description="Initial API foundation for the Satory platform.",
)
if settings.cors_allowed_origins:
    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_allowed_origins,
        allow_credentials=False,
        allow_methods=["GET"],
        allow_headers=["Accept", "Authorization"],
        max_age=600,
    )


@app.get("/health/live", tags=["health"])
def live() -> dict[str, str]:
    return {"status": "ok"}


@app.get("/health/ready", tags=["health"])
def ready() -> dict[str, str]:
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
    registry = AIProviderRegistry(
        settings.ai_providers,
        zero_cost=settings.ai_zero_cost,
    )
    return {
        "zero_cost": registry.zero_cost,
        "providers": registry.list_available(),
    }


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
