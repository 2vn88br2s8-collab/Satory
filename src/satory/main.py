from fastapi import FastAPI, HTTPException
from sqlalchemy.exc import SQLAlchemyError

from satory.core.config import get_settings
from satory.db import check_database

settings = get_settings()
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
