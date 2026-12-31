FROM debian:bookworm-slim

ENV DEBIAN_FRONTEND=noninteractive \
    PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1

RUN apt-get update \
    && apt-get install -y --no-install-recommends \
       tor python3-minimal netcat-openbsd ca-certificates obfs4proxy snowflake-client \
    && rm -rf /var/lib/apt/lists/* \
    && install -d -o debian-tor -g debian-tor /opt/shade

COPY --chown=debian-tor:debian-tor infra/shade/tor/torrc /etc/tor/torrc
COPY --chown=debian-tor:debian-tor src/satori/shade_socks_guard.py /opt/shade/socks_guard.py
COPY --chown=debian-tor:debian-tor src/satori/shade_tor_config.py /opt/shade/shade_tor_config.py
COPY --chown=debian-tor:debian-tor infra/shade/tor/tor_entrypoint.py /opt/shade/tor_entrypoint.py

USER debian-tor
WORKDIR /opt/shade

EXPOSE 9050
HEALTHCHECK --interval=10s --timeout=3s --start-period=30s --retries=12 \
  CMD nc -z 127.0.0.1 9050 || exit 1

ENTRYPOINT ["python3", "/opt/shade/tor_entrypoint.py"]
