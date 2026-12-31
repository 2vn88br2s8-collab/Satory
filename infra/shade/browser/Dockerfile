FROM python:3.12-slim-bookworm

ENV DEBIAN_FRONTEND=noninteractive \
    PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1

RUN apt-get update \
    && apt-get install -y --no-install-recommends \
       chromium ca-certificates fonts-liberation fonts-noto-color-emoji \
    && rm -rf /var/lib/apt/lists/* \
    && groupadd --system --gid 10001 shade \
    && useradd --system --uid 10001 --gid shade --home-dir /home/shade \
       --create-home --shell /usr/sbin/nologin shade \
    && install -d -o shade -g shade -m 0700 /home/shade/profile /run/shade

RUN pip install --no-cache-dir \
    "fastapi>=0.115,<1.0" \
    "uvicorn>=0.30,<1.0" \
    "httpx>=0.27,<1.0" \
    "websockets>=13,<14"

COPY --chown=shade:shade src/satori/shade_browser_agent.py /opt/shade/browser_agent.py

USER 10001:10001
WORKDIR /home/shade

HEALTHCHECK --interval=10s --timeout=3s --start-period=30s --retries=12 \
  CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8765/health', timeout=2).read()" || exit 1

ENTRYPOINT ["uvicorn", "browser_agent:app", "--app-dir", "/opt/shade", "--host", "127.0.0.1", "--port", "8765", "--no-access-log", "--no-server-header"]
