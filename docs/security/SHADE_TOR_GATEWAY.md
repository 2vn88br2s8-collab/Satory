# Satori Shade — Tor gateway and session network

**Status:** isolated Chromium image and private browser-agent foundation implemented. The controller-to-browser relay, public/mobile rendering transport, and production network policy remain incomplete. No public onion browsing is available.

## Gateway behavior

The `shade-tor` image contains a Tor client and a small SOCKS5 guard:

- The guard accepts SOCKS5 `CONNECT` only.
- It accepts domain-name requests only; IPv4 and IPv6 address requests are rejected.
- The destination must be an exact 56-character base32 v3 `.onion` hostname.
- Only ports 80 and 443 are accepted.
- The guard forwards accepted requests to Tor's SOCKS listener on
  `127.0.0.1:9051`.
- Tor's SOCKS listener is loopback-only. The public-in-session guard listens on
  port 9050 and checks the connecting address against `SHADE_SESSION_CIDR`.
- UDP ASSOCIATE, BIND, clearnet hostnames, arbitrary ports and direct DNS are
  not supported by the guard.
- Destination hostnames, client addresses, session identifiers and page data
  are not logged by the guard. Tor logs are limited to warnings and discarded
  by the container entrypoint.

The application must still call `validate_onion_url` before creating a browser
navigation request. The gateway is a second, independent enforcement boundary.

## Docker network layout

The optional Compose profile `shade-infra` defines:

- `shade_session`: internal-only bridge network, with the fixed development
  subnet `172.30.80.0/28`.
- `shade_egress`: ordinary bridge network, attached only to the Tor gateway.
- `shade-tor`: a hardened, non-root, read-only container with all Linux
  capabilities dropped, a no-new-privileges policy and volatile `/tmp`.

A browser container must attach only to `shade_session`; it must never join
`shade_egress`, the default Compose network, or any control-plane network.
Within the Shade session path, the Tor gateway is the only component with an
external route; Compose gives its egress network the default-gateway priority.
Its SOCKS guard rejects clients outside the configured session subnet.

The checked-in Compose network is a **single-session development fixture**,
not a multi-user deployment. Before any multi-session runtime is enabled, the
orchestrator must create a unique internal network and a dedicated Tor gateway
for every browser session, assign a non-overlapping private subnet, configure
the gateway's `SHADE_SESSION_CIDR`, and attach exactly one disposable browser
container to that network. No browser containers may share a session network.
Session networks, browser containers, Tor gateways and volatile state must be
removed together on expiry or revocation.

## Start the development gateway

```bash
docker compose --profile shade-infra build shade-tor
docker compose --profile shade-infra up -d shade-tor
docker compose --profile shade-infra ps shade-tor
```

This starts only the Tor gateway. It does not start a browser, expose port 9050
on the host, add a navigation endpoint, or make the `/shade` prototype browse.
Do not connect ordinary application services to either Shade network.

## Pluggable transports

The gateway image includes Debian's `obfs4proxy` and `snowflake-client` packages.
A fail-closed configuration builder accepts only the selected transport's Bridge
lines, validates IPv4 endpoints and ports, bounds the number and length of lines,
and rejects control characters or arbitrary torrc directives. The entrypoint writes
the resulting configuration to volatile `/tmp` with mode 0600 before execing Tor.
Direct mode rejects bridge lines; obfs4 and Snowflake require an explicit bridge.

Bridge lines are now delivered through the Docker Engine archive API into a volatile `/run/shade` tmpfs file, read by the Tor entrypoint, and unlinked immediately after parsing. They are not included in container environment metadata. Docker daemon access remains privileged and must be restricted. This is configuration support, not a guarantee that a bridge will connect or evade a particular censorship system.

## Remaining release gates

1. Implement a per-session container/network orchestrator with strict lifecycle,
   capacity limits, expiry and revocation cleanup.
2. Build a disposable, patched browser image with no host mounts, no Docker
   socket, no credentials and no access to internal Satori services.
3. Configure browser SOCKS as `socks5h://shade-tor:9050`; do not resolve onion
   names locally. Disable UDP/WebRTC and verify IPv4/IPv6/DNS cannot bypass Tor.
4. Prove browser-to-browser and browser-to-control-plane isolation with network
   tests. Verify the Tor gateway cannot reach the control plane or storage.
5. Audit proxy, Docker, Tor, browser, crash and observability logs and retention.
6. Add browser process limits, read-only filesystem, seccomp/AppArmor policy,
   download denial and session teardown verification.
7. Complete independent security review before public launch.

A Tor gateway being healthy is not evidence that the full Shade browser is
anonymous or production-safe. The HTTPS ingress still observes connecting
network metadata, and Satori infrastructure can technically observe destination
and page content in memory while servicing a session.


## Browser image and egress boundary — 31 December 2026

- The dedicated browser image is \`infra/shade/browser/Dockerfile\`; it runs Chromium and the authenticated session-local browser agent as UID 10001.
- The browser container attaches only to its private internal session network. It has no published ports, host mounts, Docker socket, or attachment to the Tor egress bridge.
- Chromium is explicitly configured for the session SOCKS guard. Local hostname resolution is blocked except for the \`shade-tor\` service alias; if a client attempts an IP-address SOCKS request, the guard rejects it. UDP/WebRTC is restricted, and the gateway remains the independent network policy enforcement point.
- The browser agent only accepts v3 onion navigation on HTTP(S) ports 80/443, denies downloads, bounds input and screenshot payloads, and authenticates every control request.
- These are code-level controls, not yet verified production isolation. Confirm Chromium's sandbox under the target host's user-namespace/AppArmor policy, DNS behavior, IPv4/IPv6 routing and UDP denial with real container tests before launch.
- The browser agent binds to container loopback only. The host controller has no private Docker-exec transport into it yet; no screenshot stream or mobile input relay has been implemented. Do not publish the browser agent port or connect the public API to session networks.
