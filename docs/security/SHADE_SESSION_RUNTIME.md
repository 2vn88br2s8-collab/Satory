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

## New identity and Tor transport foundation

- `replace_identity(old_capability, new_capability, expires_at)` validates the
  replacement capability, tears down the old browser and Tor gateway, then
  provisions a fresh browser and Tor process. It does not reuse the old browser
  profile or Tor data directory. If replacement provisioning fails, the old
  runtime remains destroyed (fail closed).
- The control plane must rotate/revoke the Redis capability as part of the same
  user-visible operation. That transaction and the public "New identity" API
  endpoint are not wired yet; the runtime method alone is not a usable product
  feature.
- Direct, obfs4 and Snowflake Tor modes have a bounded configuration builder.
  Bridge directives are validated; arbitrary torrc fragments are rejected.
- Bridge lines currently pass through Docker environment metadata. Private bridge
  secret delivery is not approved until an ephemeral injection path is implemented.

## Isolated controller and capability lifecycle

- `src/satori/shade_controller.py` coordinates the Redis capability broker with the
  disposable runtime orchestrator. It provisions before returning a capability,
  atomically rotates the Redis capability before destructive identity replacement,
  and revokes capabilities before teardown. Failed provisioning revokes the newly
  created capability; failed identity replacement revokes the replacement capability.
- `src/satori/shade_control_api.py` exposes a separate private control-plane router.
  It requires a 256-bit-or-stronger bearer secret, returns capabilities only over
  no-store responses, and accepts capabilities in request bodies rather than URLs
  to avoid routine URL/access-log leakage.
- These modules are not included in the public API app. Deploy them only in a
  separate controller process on a private network with TLS and narrowly scoped
  Docker access. Never mount the Docker socket into the public API.
- The current controller lock is process-local. Until a distributed lease/fencing
  mechanism is implemented and tested, run exactly one active controller instance.
  Redis capability rotation is atomic; Docker lifecycle operations are not a
  cross-system transaction. On partial failure, the new capability is revoked and
  orphan cleanup remains the expiry janitor's responsibility.
- The internal bearer secret is a shared control-plane credential and must be
  delivered through a secret manager, rotated, and excluded from logs. The private
  API is not yet wired to the public Shade cookie endpoints.

## Explicitly incomplete

- No browser image or remote rendering/control transport is implemented yet.
- The orchestrator is not wired to /api/v1/shade/session; no runtime can be
  started through the public API.
- Docker socket access is not configured for the Satori API. Do not mount the
  host Docker socket into the public API container; it is effectively a host
  administrative interface. A separately isolated runtime controller is still
  required.
- Runtime creation and identity replacement have not been exercised against a real Docker daemon.
- Network-level DNS/WebRTC bypass verification, browser sandbox review, resource
  teardown under daemon failure, and independent security review remain gates.
- The existing shade-infra Compose profile remains a development-only single
  gateway fixture, not the multi-session runtime described here.

Unit tests of the orchestrator do not prove container or network isolation.
Do not advertise public onion browsing until the remaining controls are tested
against a real Docker environment.


## Distributed controller lease — 31 December 2026

- Redis now provides an exclusive renewable controller lease with a 5-minute TTL,
  owner-token compare-and-renew/release scripts, an ownership assertion, and a
  monotonic fencing generation.
- Controller create, identity replacement and revoke operations acquire the shared
  lease and check ownership around capability/runtime mutations. Redis contention
  or lease loss fails closed; no process-local fallback is used.
- The lease heartbeat renews while an operation is active. Tests cover successful
  acquisition/release, competing-controller rejection, lost ownership and controller
  fail-closed behavior.
- **Remaining fencing limitation:** Docker Engine does not yet validate the fencing
  generation on every individual Engine request. A paused process could theoretically
  resume after lease expiry while a replacement owner is active. Therefore this
  increment does not authorize multiple active controller replicas in production;
  keep one controller replica until per-operation fence validation or an equivalent
  externally enforced single-writer boundary is added.
- The controller lease is coordination metadata only. It contains no user, session
  capability, onion destination or browsing information.


## Runtime recovery worker — 31 December 2026

- Added a Docker inventory method that accepts only correctly named session/egress
  networks carrying the Satori Shade management labels and a valid capability digest.
- The orchestrator can now find and remove labelled orphan networks left behind
  before a browser or Tor container was successfully created. Attached networks
  that Docker refuses to remove remain for the next retry.
- Added `ShadeRuntimeJanitor`: bounded 10–3600 second polling, expired-runtime
  cleanup, orphan-network cleanup, stop-event support and a minimal pass/failure
  state without logging capabilities, URLs or destinations.
- The janitor must use the same Redis controller lease as create/replace/revoke;
  cleanup without the shared lease is intentionally unsupported because it could
  race a live provisioning operation.
- Recovery remains best-effort and requires deployment as a private worker with
  Docker access. No service entrypoint or Compose deployment is enabled yet.


## Public API integration and private controller service — 31 December 2026

- Added `ShadeControlClient`, an HTTPX client for the private controller. It requires
  HTTPS (plain HTTP is accepted only for loopback development), verifies TLS using
  the system trust store, disables redirects and ambient proxy settings, bounds
  request timeouts, and never retries non-idempotent session mutations.
- Capabilities are sent in JSON request bodies, never in URLs. The client validates
  returned capability format and finite expiry values before the public API sets a
  cookie.
- Public `/api/v1/shade/session` create, `/session/identity` New Identity and
  `DELETE /session` revoke routes now call the private controller. The public API
  uses Redis only to validate the HttpOnly cookie for status; it no longer creates
  or revokes runtime capabilities directly.
- The public API mounts Shade routes only when shared Redis and both private
  controller URL and 256-bit bearer secret are configured. Readiness fails if the
  private controller is unavailable. The API process has no Docker client or socket.
- Added standalone `satori-shade-controller` service factory/entrypoint. It owns
  the Docker Engine adapter, capability broker, session orchestrator and leased
  janitor. Its readiness endpoint checks Redis and Docker; its janitor runs under
  the same Redis lease as lifecycle mutations.
- The private controller must be deployed behind private TLS/mTLS ingress with
  network access limited to the public API. The bearer secret belongs in a secret
  manager. The controller process alone receives narrowly scoped host access to
  the Docker socket; Docker socket access is effectively host-administrative.
- Added configuration validation, Compose pass-through for public API settings,
  environment examples, and tests for client auth, request-body handling, redirects,
  response validation, cookie rotation/revocation, controller startup and readiness.
- **Not production-ready yet:** no controller deployment profile or TLS ingress
  configuration is enabled; no browser image/remote rendering transport exists.
  Configure fixed immutable image digests and deploy the controller separately
  before setting the public API's `SATORI_SHADE_CONTROL_URL` and
  `SATORI_SHADE_CONTROL_SECRET`. Keep the endpoint private; do not publish port
  8081. Real Docker and browser tests remain mandatory.


### Follow-up hardening

- The controller validates capability request bodies as bounded base64url-like
  strings (32–256 characters) and returns HTTP 410 for an expired/unknown identity
  capability, distinct from HTTP 401 control-plane authentication failure.
- The public API clears the stale cookie on HTTP 410; revocation remains idempotent
  for an invalid capability. Controller errors do not cause the browser to receive
  a replacement cookie.
- Controller readiness now checks both Redis and the Docker daemon. The janitor
  starts with the private controller process and performs leased recovery passes.
- Production controller startup rejects mutable image tags; both browser and
  gateway image references must include immutable `@sha256:` digests.


### Revoked-session reconciliation

- Redis now exposes a digest-only active-capability check; it accepts only a strict
  64-character lowercase SHA-256 digest and never receives a raw capability.
- The orchestrator can remove any managed runtime whose digest is no longer present
  and unexpired in Redis. The leased janitor now runs three passes: expiry cleanup,
  inactive/revoked capability cleanup, then orphan-network cleanup.
- This recovers containers left behind when the controller crashes after capability
  revocation or when Docker teardown partially fails. Redis unavailability fails the
  reconciliation pass closed; it never interprets all sessions as inactive.


## Chromium image and private browser agent — 31 December 2026

- Added \`infra/shade/browser/Dockerfile\`, a dedicated non-root Chromium image. The browser has a read-only root filesystem, no host mounts, no published ports, dropped capabilities, no-new-privileges, bounded memory/CPU/PIDs and volatile profile/tmpfs storage.
- Chromium starts headless with a SOCKS5 proxy to the session's \`shade-tor:9050\` guard, local resolver blocking, WebRTC restrictions, background network features disabled and browser downloads denied through CDP. The guard remains the independent egress policy: it accepts only v3 onion hostnames on ports 80/443.
- Added \`src/satori/shade_browser_agent.py\`, a private per-session HTTP control agent. It exposes bounded tab creation/list/close, onion navigation, JPEG screenshot capture and mouse/text/key/scroll input over Chromium DevTools Protocol. It does not expose the DevTools port outside the container.
- Every agent operation requires a constant-time-checked bearer token. The token is derived from the high-entropy capability digest already used as the private runtime identity, then injected into a browser tmpfs file through Docker's archive API. It is not placed in Docker environment metadata.
- Tor bridge lines are now injected into a volatile \`/run/shade/bridges\` file and removed by the Tor entrypoint after configuration generation; they are no longer passed in Docker environment metadata.
- The browser agent binds to container loopback only; it is not reachable from the Tor gateway or other session-network peers. Its control token is private. **The host controller still has no authenticated route into that isolated network, and no public/mobile screenshot streaming or input relay is wired.** Do not treat the agent endpoints as a complete remote browser product.
- Required next work: implement a narrowly scoped private controller relay that can reach exactly one session agent at a time without attaching the controller or public API to browser session networks; add authenticated screenshot streaming and input forwarding; verify isolation against a real Docker daemon and host firewall.
- Build the image for local development with \`docker build -f infra/shade/browser/Dockerfile -t satori-shade-browser:dev .\`. Production configuration must continue to pin both browser and gateway images by immutable SHA-256 digest.
- Unit tests cover onion-only URL policy, input validation, container hardening and tmpfs secret injection. These tests do not prove Chromium sandbox behavior, proxy DNS semantics or real network isolation.


## Crash recovery for partially provisioned sessions

The Docker inventory groups managed browser and Tor gateway containers by the
SHA-256 session-capability digest. A normal runtime must contain exactly one
browser and one gateway. A controller crash between gateway startup and browser
creation can leave a gateway-only runtime while its Redis capability is still
active. The janitor now removes any incomplete managed runtime before checking
expiry or capability activity. This is safe because every janitor pass holds the
same distributed controller lease as provisioning and identity rotation; an
active provisioning operation cannot overlap the reconciliation pass.

Cleanup remains idempotent and best-effort. If container or network removal
fails, the next leased janitor pass retries. The janitor records incomplete
runtime removals separately from expired sessions, revoked sessions, and orphan
networks. This does not replace the single-controller release constraint: Docker
operations still do not enforce fencing tokens individually.


## Browser transport and runtime inventory hardening

- Browser control-token loading uses an O_NOFOLLOW file descriptor and validates the opened descriptor with fstat; this closes the check-then-open symlink race. The file must still be a regular file owned by the browser-agent UID with no group/world permissions and a 256-bit lowercase-hex token.
- Screenshot decoding validates bounded base64, the JPEG SOI marker and EOI marker at both the browser agent and controller transport boundaries. Invalid, truncated, oversized or non-JPEG responses fail closed.
- Docker runtime discovery rejects duplicate browser/gateway containers for one capability and mismatched expiry metadata instead of silently overwriting inventory entries. It also records running/health state, so an exited or unhealthy browser or gateway is reconciled as an incomplete runtime even while its Redis capability remains active. Malformed label types are ignored safely; only exact managed names and labels enter reconciliation.
- Regression coverage includes both gateway-only and browser-only partial sessions, lease loss before janitor mutation, duplicate container identities, inconsistent expiry metadata, malformed Docker labels, and malformed screenshot framing.
- CI #1159 on the intermediate head collected and ran 624 tests: 622 passed and two screenshot tests failed because of the JPEG marker escaping defect. The binary marker fix and additional hardening were committed after that run; the latest exact-head CI must complete before declaring this package green.


## Shade staged-request and Docker inventory recovery hardening — 31 December 2026

- The private Docker-exec browser transport now performs controller-side best-effort deletion of each staged request file in the browser container's /run/shade tmpfs, even when Docker exec creation or startup fails before the in-container relay can consume and unlink the request.
- The relay's own unlink remains in place; controller cleanup is an idempotent fallback. The request filename is generated from a cryptographically random UUID and is passed only to the fixed relay command.
- Managed Docker network inventory now rejects duplicate network kinds for one session digest and inconsistent expiry labels across the session and egress networks. This prevents ambiguous inventory from being treated as a valid runtime cleanup target.
- Added regression tests for staged-request cleanup after exec creation failure, the cleanup helper, duplicate managed network identities, and mismatched network expiry metadata.
- Commits: 55d0d4c2e01486ef6c06cb57fb31e9b14d362be0, 59961dc71c1bb90af4d5742f96a0595c867bd10a, 0c12862f4fc2b5638e04626a74ad0a3873c33ca0, 3df885c19397e6cd334ddb341d9d9418ebd96cca, 1776dbff9d9a750d7f0246e721058082e647ca04, 2618537c4604ca3ac7ec22617df78e9e44d3d53d.
- Exact-head CI for this increment is pending; no local test run is claimed. PR #2 remains open, Draft and unmerged.


## Shade provisioning retry classification — 31 December 2026

- Fixed a retry-loop hazard in runtime provisioning: any exception from the first Docker network create previously triggered up to 4,096 subnet attempts, including daemon outages, permission failures and duplicate-name conflicts.
- Added an explicit retryable subnet-conflict exception. The Docker adapter classifies only the Docker address-pool overlap response as retryable; all other network creation failures now fail immediately with a bounded error.
- On an ambiguous transport failure during network creation, the orchestrator makes a best-effort removal of the deterministic session network name and relies on the existing orphan-network janitor if Docker is still unavailable.
- Added tests for one-attempt failure on generic Docker errors, actual subnet-overlap retry, and distinguishing duplicate-name conflicts from pool overlap.
- Commits: a9c1527e5fb736141e1d7b18373dba6c7609ce8a, 6a9004f096b59b2342b224c09d56a54935c686d4, 264908a05455f9c21561a42eff59ec374d8fbc87, 4b6af4124e4538b11f990ac41c27c174980f7c77, 251c974fcd16352f8aaeade936e04c14c99425d7.
- Exact-head CI is pending; no local test run is claimed.


## Shade fail-closed Docker inventory validation — 31 December 2026

- Docker inventory previously skipped malformed rows carrying the explicit Shade managed label. That could hide a damaged managed container/network from cleanup and capacity accounting.
- Managed rows now require valid 64-character lowercase session digests, recognized resource kinds, exact deterministic resource names, positive decimal expiry metadata, and valid container identity fields. Malformed managed records fail the inventory operation instead of being silently ignored.
- Container health is now fail-closed: a container is considered running only when Docker reports State=running and a valid Status string without the unhealthy marker.
- Unmanaged Docker resources continue to be ignored. Duplicate identities and cross-resource expiry mismatches remain hard errors.
- Added regressions for malformed digest/kind/expiry metadata and missing container status; updated malformed-label tests to assert fail-closed behavior.
- Commits: ec54b88d835b45dd22801ce18c243069474ab9ff, 25b83b2621742495aa00e253f3b42ca2ade6a823, bd29eeb3c8d95b7085a1b69584d14a9bbfb472e6.
- Exact-head CI is pending; no local test run is claimed.


## Shade ambiguous Docker network-create recovery safety — 31 December 2026

- Removed best-effort deletion by deterministic network name after an ambiguous Docker create failure. A failed HTTP response may mean that Docker created the network before the connection dropped or that the name already belonged to a pre-existing resource.
- Deleting by name without validating ownership could remove a resource that this provisioning attempt did not create. The controller now fails the attempt without destructive cleanup; the leased orphan-network janitor later discovers only resources carrying valid Shade management labels and reconciles them safely.
- Added a regression assertion that generic network-create failures do not trigger name-based deletion.


## Satori Shade — strict Docker identity bounds (31 December 2026)
- Corrected the regression fixture so malformed metadata on an explicitly unmanaged network remains ignored; malformed managed resources still fail closed.
- Managed container inventory now rejects ambiguous multi-name records and deterministic-name mismatches instead of silently skipping them.
- Container and network expiry labels are bounded to 1–12 decimal digits before integer conversion, avoiding oversized-integer parsing failures and unbounded metadata work.
- Added regressions for oversized expiry labels, unexpected managed container names and ambiguous multiple names.
- Commits: 66eb93e36479ade7f00fd1a995ca308c32f83490, e88e26226788948c3cc0c97e9988cbb6b45d6d69.
- CI for the corrected increment is pending; no local test run is claimed.


## Satori Shade — canonical Docker inventory response validation (31 December 2026)
- Container and network inventory now reject malformed response rows and non-object label maps rather than silently skipping them. Explicitly unmanaged resources with a valid label map remain ignored.
- Container names must use Docker's canonical single-leading-slash form and exactly match the deterministic resource name for the session digest and resource kind.
- A container is considered running only when Docker reports State=running and a canonical "Up " status without an unhealthy marker.
- Added regression coverage for malformed row shapes, malformed labels, non-canonical name paths and non-canonical running status.
- Commits: b56ffbd8fd39f64f11b02698092d6a0fa943d2c4, d7e2c4b9d6cbeb6812e55035455abec1e1de98fc, fb5a2c3b23dc9fbb5b2a44f8f0e7b2fa5e6e0ead, efc1f862e0b5ec07fb77f8c2471df82507607540.
- CI for the newest head has not yet returned a workflow run; no test pass is claimed.

## Janitor lease-loss boundary — 31 December 2026

- Janitor cleanup now passes its distributed lease ownership check into each runtime cleanup operation, rather than checking only between broad cleanup phases.
- Before and after each Docker container/network deletion, the orchestrator revalidates lease ownership. A lost lease aborts subsequent destructive operations; already-completed deletions remain retryable through the next reconciliation pass.
- Orphan-network cleanup also checks ownership around inventory reads and each network deletion. Lease failures are not swallowed as ordinary Docker cleanup failures.
- This narrows stale-controller cleanup after lease loss. It does not provide Docker-enforced fencing for an in-flight Engine request; production remains single-controller-replica until per-operation fencing is enforced at the Docker boundary.
- Regression coverage verifies that losing the lease after browser removal prevents the gateway and network deletion sequence from starting.

## Controller lease checks during runtime mutations — 31 December 2026

- The live Redis controller lease guard is now propagated from create, identity replacement and revoke into the runtime orchestrator.
- Provisioning rechecks lease ownership around inventory reads and each Docker create/connect/start/readiness step. If ownership is lost, the stale controller stops issuing further Docker mutations and leaves confirmed resources for the next leased janitor pass.
- Rollback after an ordinary provisioning failure is still attempted only while the lease remains owned; rollback itself is guarded before and after every deletion.
- Identity replacement and explicit stop now guard their inventory and teardown operations with the same lease callback.
- Added regressions for lease loss immediately after session-network creation and before identity replacement teardown, plus controller callback propagation.
- This reduces stale-controller activity but cannot cancel an already in-flight Docker Engine request. Docker-boundary fencing is still required before multiple controller replicas are safe.
- Commits: `35872f57e87290922d92d5a217193010f28fbc49`, `f6a77cb4645d0db8dbac881a72f95ecc5f6a9d63`, `bddb00eedf154d6f20aa4830799e05d76df88c8c`, `ab58336aece5b596c258706ab36ac735913ea962`, `cfc3b1a995cb1e5432742944279f45fb05bcb660`.
- Exact-head CI remains unverified.



## Per-session browser/lifecycle serialization — 31 December 2026

- Added a Redis lease namespace derived from the SHA-256 digest of each anonymous capability. It stores no raw capability and exposes a monotonic fencing generation per session.
- Browser tab, navigation, screenshot and input operations now acquire the session-scoped lease, validate the capability while holding it, and check ownership again after the transport call.
- Create, revoke and identity rotation coordinate with the same session lease. Revoke/rotation wait for an in-flight browser operation on that session before changing the capability or tearing down its containers.
- The global controller lease still serializes lifecycle mutations, while independent browser sessions use independent session leases and do not block each other.
- This closes the controller-level validation-to-browser-operation race for revoke/rotation. It does not make Docker Engine itself fence requests already in flight; the existing single-controller deployment restriction remains.
- Regression coverage checks that session lease keys contain only the digest and that browser operations hold the session lease through validation and transport.
- Exact-head CI and local tests remain unverified.


### Browser lease failure handling — 31 December 2026

- Browser transport entrypoints now map lease acquisition/loss and Redis coordination failures to a fail-closed controller error before any browser-container lookup or transport call.
- Added a regression proving that a lost session lease prevents both container resolution and browser I/O.
- Commits: <code>12294bb7460d72a815851e5c89fa1c5b2e247b9e</code>, <code>716a21efed0a563dd711bd63334300a78913ed6c</code>.
- Exact-head CI remains unverified.


### Docker browser exec stream hardening — 31 December 2026

- Bound the complete accepted Docker exec response as well as retained stdout, preventing oversized stderr framing from bypassing the transport's configured response budget.
- Docker multiplex headers now require zeroed reserved bytes; stream parsing rejects more than 4,096 frames and malformed/non-object exec create or inspect responses.
- Added regressions for reserved-header corruption, excessive frame count, oversized complete responses and non-object exec-create JSON. Corrected the header comparison to use actual NUL bytes.
- Commits: <code>8ebd45cce861478448e89fa7629ad7135907017f</code>, <code>1ddc0195c2eaaf09fca156ae5d1061f20eba3ed2</code>, <code>2fad5e5d0a191b5d7c54c6a56d8ea250b3d1c13d</code>, <code>9708ec9d1d560b843d71713b750020c8ffbd58bb</code>, <code>ce0aa9293117733f8d697a4ee792c9d6c18f6b07</code>.
- Docker response limits are enforced incrementally while streaming chunks, before a complete oversized body is buffered. Exact-head CI remains unverified.
- Streaming implementation and tests: `07547d25dea34458b93342c41ba772519f993abb`, `da3d855bd42e61f2ed0ee2f6d3d5ef45756443a1`, `9905569fb3ea641e6c3225d1c89098493bcb4adf`, `241649b25778a09cfc9ae3e9d95f287faef3a597`.

- Follow-up implementation: `07547d25dea34458b93342c41ba772519f993abb`; streaming-client test adaptation: `da3d855bd42e61f2ed0ee2f6d3d5ef45756443a1`.


## Tor bridge-file loading hardening — 31 December 2026

- The Tor entrypoint opens `/run/shade/bridges` with `O_NOFOLLOW` and validates the opened descriptor using `fstat`: it must be a regular file, root-owned, not group/world writable, and at most 8 KiB.
- Reads are bounded to 8 KiB plus one detection byte. Invalid ASCII, symlinks, unexpected paths, unsafe ownership/mode, and oversized files fail closed.
- Cleanup is constrained to the fixed `/run/shade/bridges` path; an environment override cannot cause an unrelated file to be unlinked.
- The gateway `/run/shade` tmpfs directory is no longer world-writable (mode `0755`); the injected bridge file remains root-owned and read-only.
- Regression assertions cover no-follow loading, descriptor validation, the size cap, fixed-path cleanup and tmpfs mode.
- Commits: 7d88baa552c6c565fbe8c42f78080a96ecd6ccf8, c7d8a3ef6f1f0771ba8e11c575c6b24d238e1756, c03a00be659693f6d727c53bde68bcfad065a5bd, 751f7f1276bb5e8bdd44c5cb4bc8fe66471d84f7, 1ccf4de10628d32ddc87f5646e04f11d09ef65e4, 9dbf9ad80ffd93c307022c188fd399dcb26b07e8.
- CI run #1250 was pending at the latest check; no test pass is claimed.


## Post-start ephemeral secret delivery — 31 December 2026

- Docker creates a container before its tmpfs mounts exist. Copying bridge or browser-control secret files into a stopped container can therefore place them in its writable layer, where the later tmpfs mount hides them. The earlier create-then-copy order was unsafe and could leave bridge transports or browser control unable to start.
- The controller now creates the container, starts it so /run/shade is mounted, and only then uses Docker's archive endpoint to inject the secret into that volatile mount. Bridge lines and control-token bytes remain only in controller process memory until the start step; they are never placed in container environment variables.
- Tor bridge startup waits a bounded 10 seconds for the injected file and does not parse a bridge file until its final newline is visible. The browser agent waits a bounded 10 seconds for the exact 64-byte control token and retries a short/partial archive write.
- Container IDs are validated as lowercase hexadecimal Docker IDs before archive upload. Failed or ambiguous start attempts, failed uploads, container removal and engine shutdown discard pending secret references. Runtime provisioning fails closed and its existing rollback/janitor path removes the started container.
- Regression coverage now checks that neither secret is uploaded before container start, that upload follows start, that failed upload/start drops pending secret state, and that Tor/browser entrypoints wait for complete file delivery.
- Commits: 1943db4e88a0097404723d4a55072ec15d967f82, 7a22084d067ce7c60c2d394371d91fb70221bdf0, 35d27a5dfdb84dc983d319f0de712c326becbc29, 65e39c9bd749ee1a34b86b789d80de81b3fff99f, e57060be9837a60075221004051e84e738547268, 6195cf4f96aeab5ade25ef4496900bc275522951, 6326414271f2054789dc357a689cb7abdb4eddb4, 066e026ac1505309d7c27b39ff1110b12a0cdd50, d78f9c26f8fe6f15a6844fd4034eb25b736a5fc5, 69227157c2b28394d7c3b1fef958a4f30a6acd6e, 3f0074e0db7c22b789dc754911c897f245d281b8, 37a2d42dd1b382713771a029ccd2f9129ac4355b, c4c59ce00786e640b91f95ce69b3d35737c31e5a, e2a0c6a7edfa07636f4a97f772341814d6cb4209.
- Validation: regression tests committed; no local execution or passing CI result is claimed.

## Browser agent readiness gate — 31 December 2026

- Starting the browser container is not treated as proof that the session is usable. The browser agent first waits for its post-start control token, validates its file metadata and token format, then starts Chromium and exposes a health endpoint.
- Runtime provisioning now waits for Docker's browser-container health state to become `healthy` before returning the session capability. Exited or unhealthy agents fail closed; the wait is bounded to 120 seconds.
- This prevents the public session-create flow from returning a capability while the browser control agent is still booting or has rejected its ephemeral token.
- Added Docker adapter tests for healthy, exited, unhealthy and timed-out readiness, plus orchestration coverage confirming the health gate follows token injection and container start.
- Implementation commits: `c4ee66abe5fe35b476b6abaca0d7b19351a91984`, `3f594d991c906619bd1f4f258bd913364c95767b`.
- Regression-test commits: `47510f8cf83de06d6e68654ff39aa991b8497f14`, `c1f811ccf950f35fa6fb4249d1c06224b0bdd365`.
- Ruff cleanup commits: `6a96f6de337912e5deeed8ed95b33d77e83d55eb`, `2d36fb2a227819afd6db4dfb05be066517bfa3b7`.
- CI #1275 is pending on exact head `c1f811ccf950f35fa6fb4249d1c06224b0bdd365`; no test pass is claimed.

## Provisioning expiry and container-state gate — 31 December 2026

- Browser and Tor readiness now require both Docker container state `running` and health state `healthy`; a stale/inconsistent healthy marker on a stopped container is not accepted.
- Runtime creation rejects non-finite expiry values and checks the capability expiry again after the final browser health gate. If the TTL elapsed while Docker resources were starting, provisioning fails and the existing rollback removes the browser, gateway and both networks rather than returning an already-expired capability.
- Added regressions for NaN/infinite expiry, expiry during startup with full rollback, and a stopped container reporting a stale healthy state.
- Commits: `8effc37093e44f5b6d2b568483b5e1b90fd3efbb`, `95cf7e809d46b96f08b482b68b77ba4f639bda27`, `29ae42ec3bffb72416050c4619a9b05271b53cd2`, `46a09c912920fe405aeb40eb302d9d51a7cdac80`.
- Exact-head CI has not yet produced a completed run; earlier runs were cancelled by subsequent pushes. No test pass is claimed.

## Cancellation-safe provisioning and browser health gate — 31 December 2026

- Provisioning rollback now catches task cancellation long enough to remove confirmed browser, gateway and network resources, then re-raises `asyncio.CancelledError` unchanged. This avoids converting shutdown/cancellation into an ordinary runtime error.
- Browser readiness now requires both Docker container state `running` and health `healthy`; a stale healthy marker on an exited container cannot pass the gate.
- Added a runtime cancellation rollback regression. Existing Docker coverage already exercises a stopped container with a stale healthy status.
- Exact-head CI is required; no local test result is claimed.

## Controller cancellation and unreturned capabilities — 31 December 2026

- Redis create/rotate calls run in worker threads and cannot be cancelled directly. The controller now shields those operations, waits for the result after task cancellation, and revokes the newly created capability while it still owns the controller lease.
- Cancellation after capability creation or identity rotation revokes the unreturned new capability; cancellation is re-raised rather than converted into a controller error.
- Added regressions for cancellation during session creation and identity replacement.
- If controller lease ownership is lost, cleanup remains fail-closed and is left to the leased reconciliation path; the single-controller production restriction remains.
- Exact-head CI is pending; no local test result is claimed.


## Cancellation-safe Docker mutation requests — 31 December 2026

- The Docker adapter serializes mutating Engine requests within one process. Network/container create, network connect, container start/remove, network removal and tmpfs secret archive upload all use the same mutation gate.
- Each request runs in a shielded task. If its caller is cancelled, the adapter waits for the request to settle before propagating cancellation, so the caller's rollback cannot race a still-running request from that adapter.
- Added regressions proving that cancellation does not escape while the first mutation remains in flight, and that a second mutation cannot overlap it.
- Commits: 0d0b204235270745086200ccf61016b753cfa01c, 35cdd47b5f10323fb5c9418bca1433a8a7535787, e7cb78960045d4b5e4818821df349086e67c8f16, f02f04035d625bdf6cc1c73f6f1fc5caceaadcf2.
- This is process-local cancellation and serialization hardening, not a Docker-daemon fencing mechanism. An old controller in a separate process can still have a request already accepted by Docker; Redis generations are not checked by the daemon. Keep one controller replica until a true boundary-enforced fencing design is implemented. CI on the latest exact head is pending.


## CI regression follow-up — 31 December 2026

- CI run #1365 on `ada68a2c1617334ceff19da5e9e39a17aff41d72` passed frontend and browser jobs; Python reported 16 failures (713 passed). The failures exposed stale test doubles after broker validation/session-lease additions, outdated readiness fake signatures, and partial Docker inventory acceptance of duplicate managed identities.
- Updated controller test brokers with capability validation and digest-scoped leases; aligned runtime readiness fakes and lease-loss expectations with the current callback contract.
- Docker inventory now raises on duplicate container identities, duplicate network kinds, and inconsistent expiry metadata instead of returning a partial inventory that could conceal resources.
- Regression expectations were updated to require fail-closed inventory errors.
- Commits: `85df549cc8dfc451da33bfbc33d90f63675b1514`, `b1a56c5ea788f0749ad70faea9abbe890395c22c`, `efd47b506142f6707922be94855dc9be58f149fb`, `76c65a20af736ca72b3a2eb4cb6ca6eaa677861c`, `46e43601120dc9c49fe3a7797351696f26c5351c`.
- A new exact-head CI run has not yet appeared. No passing test result is claimed. PR #2 remains Draft and unmerged.


## Docker boundary design review — 31 December 2026

- Reviewed the official Docker Engine authorization-plugin contract before selecting a fencing mechanism: https://docs.docker.com/engine/extend/plugins_authorization/.
- The authorization plugin sees the initial HTTP request, but Docker explicitly excludes upgraded/hijacked connections (including exec streaming) after the initial request. It also does not receive arbitrary non-JSON request bodies for enforcement. Therefore an AuthZ plugin alone cannot prove fencing for the full lifetime of browser exec/stream operations.
- Do not treat a custom epoch header checked only by a Docker AuthZ plugin as complete fencing. It would leave an authorization gap after HTTP upgrade and for non-JSON body operations.
- Preferred next design: a dedicated Docker Engine API gateway/proxy as the sole holder of the daemon socket, with the controller unable to access the socket directly. The proxy must validate a signed/opaque operation grant against a durable monotonic fencing authority, bind the grant to a session and exact resource IDs/actions, and keep the operation grant/lease active for the full lifetime of upgraded streams. Epoch transitions must drain or terminate active streams before a successor epoch is accepted.
- The proxy must deny unrecognized routes/methods, reject redirects/ambient upstream routing, enforce bounded request/response sizes, and fail closed if the fencing authority is unavailable. Its Docker socket and control-plane credentials must not be mounted into the public API or browser containers.
- This is a design constraint, not an implemented control. Current direct Docker-socket controller remains single-replica only; Redis preflight checks and process-local mutation serialization do not close the cross-process TOCTOU window.


## Docker Engine fencing gateway — implementation contract (31 December 2026)

**Status:** architecture contract; not implemented. The controller still owns a direct Docker socket client. This section is a release-blocking design boundary, not a claim of enforced fencing.

### Trust boundary and socket ownership

- Introduce one dedicated private Docker Engine gateway as the only process/container allowed to mount the daemon socket. The Shade controller and browser transport must use the gateway over a private authenticated channel; neither may retain a direct Unix-socket fallback.
- The public API, browser agent, Tor gateway, worker, and ordinary application containers must never receive the daemon socket, gateway admin credential, or fencing-store write credential.
- Gateway ingress is private and mutually authenticated. It accepts only the controller identity and a narrow, versioned operation-grant format. It must not be reachable from the public browser/session networks.
- The gateway owns route/method allowlists and constructs upstream Engine paths itself. Reject unknown paths, query parameters, headers, redirects, oversized bodies, unsupported content types, and ambiguous resource identifiers. Do not expose a generic forward-proxy endpoint.

### Durable fencing and operation admission

- Controller and session epochs are distinct fencing domains. A single global max-seen epoch is invalid because controller ownership and per-session ownership advance independently.
- The gateway must validate both domains against a durable, monotonic fencing authority at operation admission. Caller-supplied epochs are assertions, not authority. Redis AOF with every-second fsync is not, by itself, a strict fencing authority across failover or acknowledged-write loss.
- Admission and epoch transition must be serialized by the authority. Admission registers an operation grant before forwarding; transition prevents new old-epoch admissions and waits for or terminates every registered old-epoch operation before the successor epoch becomes active. If this cannot be established, fail closed.
- Track the logical lifetime of each Docker operation, not merely the initial HTTP response. Hijacked/upgrade streams, exec attach, archive transfers, and streaming bodies remain registered until both directions close or an enforced deadline terminates them. A successful Docker HTTP response does not mean an exec process has completed.
- If the fencing authority is unavailable, stale, or ambiguous, reject new mutations and do not fall back to controller-side checks. On gateway restart, recover the active-operation registry conservatively; do not assume streams ended just because the process restarted.

### Docker API coverage and identity

- Inventory every Engine API path used by the Shade Docker adapter and browser transport, including create/start/inspect/list/connect/disconnect/remove, archive upload/download, exec create/start/inspect, and any hijacked transport. Every path must pass the same grant admission and lifetime tracking.
- Resolve managed names to immutable Docker IDs only after validating exact Satori management labels, session digest, expiry and expected resource kind. Perform destructive actions by immutable ID and revalidate the resource-to-grant binding at admission.
- Keep response parsing bounded and strict. Malformed inventory rows are quarantined/skipped without turning unrelated valid rows into destructive targets; duplicate valid identities and inconsistent metadata fail closed.
- The gateway must not expose daemon-wide inventory to the controller. Return only resources bound to the caller's authorized session or controller operation.

### Required tests and rollout gates

1. Old controller epoch cannot admit a new operation after transition begins.
2. Old session epoch cannot admit a new operation after revoke/rotation begins.
3. A transition waits for or forcibly terminates an already admitted ordinary request and an upgraded exec stream; the successor epoch is not activated early.
4. Disconnect, timeout, gateway restart, fencing-store outage, and partial upstream failure cannot silently release an operation grant while Docker work may still be active.
5. Concurrent admissions and transitions are linearizable under stress; separate controller/session epochs cannot be confused.
6. Public API and controller images have no Docker socket mount; only the gateway has it. Negative tests inspect rendered Compose configuration and runtime mounts.
7. Every allowed Engine path has a positive test and every unlisted method/path has a denial test. Archive and exec stream tests use a real Docker daemon in a dedicated integration job.

### Safe rollout sequence

1. Implement the gateway and durable fencing authority behind a disabled Compose profile; controller remains single-replica and no product traffic is routed through it.
2. Move both controller Engine and browser transport calls behind the gateway; remove direct socket access and prove socket ownership from rendered and live container mounts.
3. Run real-daemon coverage for every path, including long-lived exec streams and interruption/recovery cases.
4. Enable only after all tests pass and independent security review confirms that no operation can outlive its grant. Until then, retain the current single-controller restriction and do not claim Docker-boundary fencing.

## Redis Docker-operation admission barrier — 31 December 2026

- Added a Redis Lua admission primitive for Docker operations. A gateway can register a bounded operation only while the exact lease value is current; registration and lease validation happen atomically.
- Lease acquisition now refuses a successor while registered Docker operations remain in the active-operation sorted set. The operation owner must remove its registration only after the complete Docker response or exec stream has drained.
- Operation records have bounded expiry as crash recovery; the planned gateway must enforce a shorter hard request deadline and fail closed when Redis is unavailable.
- Added regression tests for current-lease admission, stale-lease rejection, and successor acquisition waiting for an active Docker operation to drain.
- Commits: `7b4af466bddc5a190a1510efb365c1ca4b658860`, `db77de84cb07f0cac4dbc66f816a7a83e8b10c03`, `7ae5ea5ad38d9c8671dc3569c6ca17898f3042b5`.
- **Not a completed fencing gateway:** the primitive is not yet connected to Docker HTTP forwarding, controller lease propagation, or stream lifetime management. The controller still talks directly to the Docker socket. Keep one private controller replica; do not claim multi-controller safety.
- Exact-head CI has not returned a run for this commit. No tests are claimed as passed.
