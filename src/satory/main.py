from datetime import datetime
from typing import Annotated, Literal

import httpx
from fastapi import Depends, FastAPI, HTTPException, Query, Response, status
from sqlalchemy.exc import SQLAlchemyError

from satory.auth import AuthenticatedRequest, get_request_context
from satory.core.config import get_settings
from satory.db import check_database
from satory.ingestion.embeddings import HttpEmbeddingProvider
from satory.ingestion.models import SourceFetchError
from satory.map import PostgresMapService
from satory.search import BGE_M3_MODEL_KEY, PostgresSearchService
from satory.webcams import WindyWebcamsClient

settings = get_settings()
search_service = PostgresSearchService()
map_service = PostgresMapService()
app = FastAPI(
    title=settings.app_name,
    version="0.1.0",
    description="Initial API foundation for the Satory platform.",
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


@app.get("/api/v1/map/webcams", tags=["map"])
async def map_webcams(
    request: Annotated[AuthenticatedRequest, Depends(get_request_context)],
    west: Annotated[float, Query(ge=-180, le=180)],
    south: Annotated[float, Query(ge=-90, le=90)],
    east: Annotated[float, Query(ge=-180, le=180)],
    north: Annotated[float, Query(ge=-90, le=90)],
    zoom: Annotated[int, Query(ge=0, le=4)] = 2,
    response: Response = None,
) -> dict[str, object]:
    if south >= north or west >= east:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="webcam viewport must be a non-crossing WGS84 bounding box",
        )
    if not settings.windy_webcams_api_key:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Windy Webcams provider is not configured",
        )
    try:
        provider = WindyWebcamsClient(settings.windy_webcams_api_key)
        result = await provider.fetch_map(
            west=west,
            south=south,
            east=east,
            north=north,
            zoom=zoom,
        )
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="invalid webcam viewport",
        ) from exc
    except SourceFetchError as exc:
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail="webcam provider is temporarily unavailable",
        ) from exc
    if response is not None:
        response.headers["Cache-Control"] = "no-store"
    return result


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
