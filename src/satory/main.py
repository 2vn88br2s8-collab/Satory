from typing import Annotated

from fastapi import Depends, FastAPI, HTTPException, Query, status
from sqlalchemy.exc import SQLAlchemyError

from satory.auth import AuthenticatedRequest, get_request_context
from satory.core.config import get_settings
from satory.db import check_database
from satory.search import PostgresSearchService

settings = get_settings()
search_service = PostgresSearchService()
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



@app.get("/api/v1/search", tags=["search"])
def search_documents(
    request: Annotated[AuthenticatedRequest, Depends(get_request_context)],
    q: Annotated[str, Query(min_length=1, max_length=500)],
    limit: Annotated[int, Query(ge=1, le=50)] = 20,
) -> dict[str, object]:
    results = search_service.search(request.connection, q, limit=limit)
    return {"query": q.strip(), "count": len(results), "results": results}
