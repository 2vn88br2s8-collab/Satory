# Satori Shade — privacy and threat model

**Status:** accepted product requirement; session capability broker and cookie-only HTTP lifecycle implemented; an onion-only Tor SOCKS gateway development foundation is implemented; remote browser, per-session orchestration and production controls remain incomplete.  
**Decision date:** 30 December 2026.

## Privacy promise

Shade must not require or infer a real-world identity. It must not collect personal information unless the user deliberately submits it for a clearly explained feature. The default mode is anonymous, disposable browsing.

This is a data-minimization requirement, not a claim of absolute anonymity. The public HTTPS edge necessarily observes a network connection and may see a source IP unless a separate privacy-preserving access layer is used. The Tor destination sees a Tor exit/relay path, while Satori's gateway can technically observe requested onion destinations unless the design prevents or cryptographically limits that visibility. These limits must be disclosed honestly.

## Default data policy

- No Shade account requirement; no OIDC identity token is requested for anonymous browsing.
- No name, email, phone, advertising ID, device fingerprint or contact-book access.
- No third-party analytics, ad trackers, session replay, behavioural profiling or cross-site identifiers.
- No persistent browsing history, visited URL log, page body, search query, referrer, cookie jar or downloaded-file archive on Satori servers.
- No user-to-destination mapping in application logs, traces, metrics, crash reports or support tooling.
- No persistent session identifier. Session capability tokens are random, short-lived, scoped, revocable and stored only in volatile memory; they are not derived from IP, device or account identifiers.
- Bookmarks and preferences are opt-in. Default storage is on the user's device; server sync, if ever added, must be explicitly enabled and separately documented.
- Operational metrics are aggregate and must not contain session IDs, IP addresses, onion hostnames, full URLs or user-agent strings. Keep only what is needed to protect service availability.
- Reverse proxy, load balancer, CDN, WAF, application, Tor and browser logs must be reviewed together; disabling application logs alone is insufficient.
- Backups, crash dumps, APM, error reporting and security tooling must not silently reintroduce browsing data.

## Network and rendering boundaries

1. Mobile browser connects to the Satori HTTPS edge.
2. A session broker issues an unguessable, short-lived capability without requiring identity.
3. Each session is isolated in a disposable browser container/process.
4. Browser egress is forced through a dedicated Tor SOCKS gateway; direct internet, DNS, UDP, WebRTC and private-network routes are denied.
5. The gateway cannot access the Satori control plane, database, Redis, object storage, host sockets, cloud metadata or other sessions.
6. Browser containers cannot access one another or internal Satori services.
7. Page content is treated as hostile. Downloads are disabled by default; no downloaded file is executed. Browser isolation and patching are mandatory.
8. Session destruction removes its container, volatile state, cookies, cache, temporary files and capability token.

## Threats and controls

| Threat | Required control |
| --- | --- |
| Satori operator or server compromise | Minimize what the server can observe and retain; separate edge, session broker, browser and Tor gateway; restrict privileged access; independent security review. |
| Correlation of ingress and onion egress | Avoid per-session destination logs and stable IDs; consider traffic padding/batching only after performance and threat review; disclose that timing correlation cannot be eliminated. |
| Malicious onion page | Disposable browser isolation, hardened browser, restrictive permissions, script controls, download quarantine and no host filesystem access. |
| SSRF / internal network pivot | Dedicated egress proxy, strict onion-only destination validation, deny private/link-local/reserved ranges and internal DNS; no direct browser network. |
| Browser fingerprinting | Standardized browser profile and reduced entropy; avoid unique per-user configurations. Do not claim fingerprint resistance without testing. |
| IP / DNS / WebRTC leakage | Force all browser egress through Tor; block UDP and direct DNS; test IPv4/IPv6 and WebRTC paths from the container. |
| Session theft | High-entropy capability, short expiry, origin binding, CSRF protection, no URL tokens, strict cookie flags, revocation and rate limits. |
| Logs / backups / telemetry leakage | Explicit field allowlists, redaction tests, short operational retention, no destination-level observability, verify vendor/CDN retention. |
| Malicious downloads | Disabled by default; size/type limits, quarantine and explicit user action; never execute on Satori. |

## Honest limitations

- Satori's public HTTPS edge can observe the user's connecting IP at the network layer unless an additional privacy layer is used.
- A server-side remote browser means Satori infrastructure can technically observe page requests and content in memory. Removing logs reduces retained data but does not remove this technical visibility.
- Tor does not prevent endpoint compromise, account disclosure on a site, user self-identification, traffic correlation or malicious content.
- The user's mobile browser, keyboard, operating system, screenshots and network provider remain outside Satori's control.
- Do not describe Shade as providing guaranteed anonymity or as a full replacement for Tor Browser.

## Release gates

- Threat model and data-flow diagram reviewed.
- All proxy/CDN/WAF/app/browser/Tor logging defaults audited.
- Automated tests prove no URL, onion hostname, referrer, cookie, page body or session identifier enters logs/traces/metrics.
- Network tests prove no non-Tor egress, DNS, UDP, IPv6 or private-network bypass.
- Cross-session isolation, session-token theft, CSRF, SSRF and browser escape tests pass.
- Retention and deletion behavior verified across temporary storage, backups, crash dumps and observability vendors.
- Privacy notice describes the remaining trust in Satori and the limits above.
- No public launch until an independent security review and deployment validation pass.

## Implementation state

This document records requirements and intended architecture. Implemented: volatile cross-replica session capability storage, create/status/revoke HTTP lifecycle, strict cookie flags, exact-Origin checks, per-session runtime orchestration foundation, destructive runtime-level identity replacement, bounded direct/obfs4/Snowflake Tor configuration, an onion-only SOCKS5 guard and focused unit tests. These components are not wired into the public Shade session API and have not been exercised against a real Docker daemon. Not implemented: remote browser runtime, controller/API integration, Redis capability rotation for New Identity, browser isolation, production egress enforcement and bypass testing, log/telemetry deployment audit, edge retention controls, ephemeral private-bridge secret delivery, and production security review. No public browsing functionality is available yet.
