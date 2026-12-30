FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1

WORKDIR /app

COPY pyproject.toml alembic.ini ./
COPY src ./src
COPY migrations ./migrations
COPY database ./database
COPY scripts ./scripts
RUN pip install --no-cache-dir ".[ingestion]"

RUN useradd --create-home --uid 10001 appuser \
    && mkdir -p /var/lib/satori/raw \
    && chown -R appuser:appuser /var/lib/satori
USER appuser

EXPOSE 8000
CMD ["uvicorn", "satori.main:app", "--host", "0.0.0.0", "--port", "8000"]
