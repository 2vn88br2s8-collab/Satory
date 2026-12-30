# Satori Shade — disposable session runtime

**Status:** orchestration foundation only; not enabled in the API or public product.

## Resource topology

Each runtime is designed to contain three disposable resources:

1. One internal Docker bridge network with a unique private /28 subnet.
2. One Tor gateway container attached to that internal network and a dedicated
   per-session egress bridge network.
3. One browser container attached only to the internal session network.

The browser never joins the egress network or any Satori control-plane network.
The dedicated Tor gateway is the only session component with an external route.
The browser is configured to use the Tor SOCKS guard with remote hostname
resolution. The guard accepts only v3 onion destinations on ports 80 and 443.

The Docker adapter uses fixed image references and hard-coded container policy:
read-only root filesystem, no host mounts, no published ports, no added Linux
capabilities, no-new-privileges, bounded memory/CPU/process counts, and volatile
tmpfs paths. Browser requests cannot supply Docker settings.

## Lifecycle

- Resource names are derived from a SHA-256 digest of the anonymous capability;
  the raw capability is never written to Docker labels.
- Provisioning order: internal session network, egress network, Tor gateway,
  gateway attachment, gateway start, browser create, browser start.
- Provisioning failure triggers best-effort reverse-order cleanup.
- Revocation removes browser, gateway, then both networks.
- cleanup_expired() is provided for a dedicated janitor worker. It is not yet
  scheduled or wired to Redis expiry events.
- Docker Engine inventory is used to find active resources across API workers.

## Explicitly incomplete

- No browser image or remote rendering/control transport is implemented yet.
- The orchestrator is not wired to /api/v1/shade/session; no runtime can be
  started through the public API.
- Docker socket access is not configured for the Satori API. Do not mount the
  host Docker socket into the public API container; it is effectively a host
  administrative interface. A separately isolated runtime controller is still
  required.
- Runtime creation has not been exercised against a real Docker daemon.
- Network-level DNS/WebRTC bypass verification, browser sandbox review, resource
  teardown under daemon failure, and independent security review remain gates.
- The existing shade-infra Compose profile remains a development-only single
  gateway fixture, not the multi-session runtime described here.

Unit tests of the orchestrator do not prove container or network isolation.
Do not advertise public onion browsing until the remaining controls are tested
against a real Docker environment.
