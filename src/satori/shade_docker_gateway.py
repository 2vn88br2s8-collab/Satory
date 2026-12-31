"""Private Docker Engine fencing gateway for Satori Shade.

The gateway is intended to become the only holder of docker.sock. It validates
both controller and session leases in Redis and keeps operation registrations
alive until the complete upstream response body has been consumed.
"""
from __future__ import annotations

import asyncio
import contextvars
import hmac
import ipaddress
import io
import json
import re
import secrets
import tarfile
import time
import uuid
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager, contextmanager
from urllib.parse import parse_qs, quote, unquote, urlsplit

import httpx
from fastapi import FastAPI, Header, HTTPException, Request
from fastapi.responses import StreamingResponse
from redis.asyncio import Redis

_OPERATION_BEGIN = """
-- Both fencing domains are admitted atomically. Prune expired entries before
-- checking for a reused operation ID, and never overwrite an existing member.
local controller = redis.call('GET', KEYS[1])
local session = redis.call('GET', KEYS[2])
if not controller or controller ~= ARGV[1] then return 0 end
if not session or session ~= ARGV[2] then return 0 end
local now = redis.call('TIME')
local now_ms = now[1] * 1000 + math.floor(now[2] / 1000)
local expires = now_ms + tonumber(ARGV[4])
for i = 3, 4 do
  redis.call('ZREMRANGEBYSCORE', KEYS[i], '-inf', now_ms)
  if redis.call('ZSCORE', KEYS[i], ARGV[3]) then return 0 end
end
if redis.call('ZADD', KEYS[3], 'NX', expires, ARGV[3]) ~= 1 then return 0 end
if redis.call('ZADD', KEYS[4], 'NX', expires, ARGV[3]) ~= 1 then
  redis.call('ZREM', KEYS[3], ARGV[3])
  return 0
end
for i = 3, 4 do
  local latest = redis.call('ZREVRANGE', KEYS[i], 0, 0, 'WITHSCORES')
  local ttl = tonumber(latest[2]) - now_ms + 30000
  if ttl > 0 then redis.call('PEXPIRE', KEYS[i], ttl) end
end
return 1
"""

_BROWSER_RELAY = r"""
import base64,json,os,sys,urllib.error,urllib.request
method,path,request_name=sys.argv[1],sys.argv[2],sys.argv[3]
token=open('/run/shade/control.token',encoding='ascii').read().strip()
request_file='/run/shade/'+request_name
try:
 data=open(request_file,'rb').read() if request_name != '-' else None
finally:
 if request_name != '-':
  try: os.unlink(request_file)
  except OSError: pass
request=urllib.request.Request('http://127.0.0.1:8765'+path,data=data,method=method,
 headers={'Authorization':'Bearer '+token,'Content-Type':'application/json'})
try:
 with urllib.request.urlopen(request,timeout=12) as response:
  body=response.read(5_500_001)
  if len(body)>5_500_000: raise RuntimeError('response too large')
  if response.headers.get_content_type()=='image/jpeg':
   print(json.dumps({'image':base64.b64encode(body).decode('ascii')}))
  else:
   sys.stdout.write(body.decode('utf-8'))
except urllib.error.HTTPError as error:
 print(json.dumps({'error':error.code}))
 sys.exit(20)
"""

_OPERATION_END = """
redis.call('ZREM', KEYS[1], ARGV[1])
redis.call('ZREM', KEYS[2], ARGV[1])
return 1
"""


async def _close_upstream_and_release(
    upstream: object,
    redis: Redis,
    controller_active_key: str,
    session_active_key: str,
    operation_id: str,
) -> None:
    """Close the Docker stream and always attempt to release both admissions."""
    try:
        await upstream.aclose()
    finally:
        # Redis expiry remains the crash-recovery backstop if release is unavailable.
        await redis.eval(
            _OPERATION_END, 2, controller_active_key, session_active_key, operation_id
        )

_DIGEST = re.compile(r"^[0-9a-f]{64}$")
_TOKEN = re.compile(r"^[A-Za-z0-9_-]{20,160}:[0-9]{1,20}$")
_ALLOWED_QUERY = {"all", "filters", "limit", "since", "until", "size", "force", "v",
                  "path", "name", "detach", "tty", "stdout", "stderr", "stdin",
                  "stream", "logs", "follow", "tail", "timestamps", "details"}


_FENCING_CONTEXT: contextvars.ContextVar[tuple[str, str, str] | None] = (
    contextvars.ContextVar("shade_docker_fencing_context", default=None)
)


@contextmanager
def shade_docker_fencing_context(
    controller_lease: object, session_lease: object, session_digest: str
):
    """Bind exact live Redis leases to Docker calls in this async task context."""
    missing = object()
    controller_value = getattr(controller_lease, "lease_value", missing)
    session_value = getattr(session_lease, "lease_value", missing)
    # Test doubles and alternate non-gateway engines do not expose Redis leases.
    # The gateway client itself still fails closed because no context is installed.
    if controller_value is missing and session_value is missing:
        yield
        return
    if not isinstance(controller_value, str) or not isinstance(session_value, str):
        raise RuntimeError("Shade fencing lease is not active")
    if not _DIGEST.fullmatch(session_digest):
        raise RuntimeError("Shade session digest is invalid")
    token = _FENCING_CONTEXT.set((controller_value, session_value, session_digest))
    try:
        yield
    finally:
        _FENCING_CONTEXT.reset(token)


_SESSION_FENCING_CONTEXT: contextvars.ContextVar[tuple[str, str, str] | None] = (
    contextvars.ContextVar("shade_docker_session_fencing_context", default=None)
)


@contextmanager
def shade_docker_session_context(
    controller_lease: object, session_lease: object, session_digest: str
):
    """Bind both process-controller and per-session leases for browser relay calls."""
    missing = object()
    controller_value = getattr(controller_lease, "lease_value", missing)
    session_value = getattr(session_lease, "lease_value", missing)
    if controller_value is missing and session_value is missing:
        yield
        return
    if not isinstance(controller_value, str) or not isinstance(session_value, str):
        raise RuntimeError("Shade fencing lease is not active")
    if not _DIGEST.fullmatch(session_digest):
        raise RuntimeError("Shade session digest is invalid")
    token = _SESSION_FENCING_CONTEXT.set((controller_value, session_value, session_digest))
    try:
        yield
    finally:
        _SESSION_FENCING_CONTEXT.reset(token)


class ShadeDockerGatewayClient:
    """HTTPX-compatible Docker adapter that sends all Engine calls through the gateway."""

    def __init__(
        self, gateway_url: str, shared_secret: str, *, api_version: str = "v1.45",
        timeout_seconds: float = 15.0,
        verify: bool | str = True,
        client_cert: tuple[str, str] | None = None,
    ) -> None:
        from urllib.parse import urlsplit
        parsed = urlsplit(gateway_url)
        if (
            parsed.scheme not in {"http", "https"} or not parsed.netloc
            or parsed.username is not None or parsed.password is not None
            or parsed.path not in {"", "/"} or parsed.query or parsed.fragment
            or not shared_secret or len(shared_secret) < 32
        ):
            raise ValueError("Shade Docker gateway configuration is invalid")
        self._api_version = api_version
        self._secret = shared_secret
        self._client = httpx.AsyncClient(
            base_url=gateway_url.rstrip("/") + "/",
            timeout=httpx.Timeout(timeout_seconds, connect=2.0),
            trust_env=False,
            follow_redirects=False,
            verify=verify,
            cert=client_cert,
        )

    def _gateway_args(self, path: str, **kwargs):
        parsed = urlsplit(path)
        if parsed.scheme or parsed.netloc or parsed.fragment:
            raise ValueError("Docker Engine path must be relative")
        prefix = f"/{self._api_version}/"
        if not parsed.path.startswith(prefix):
            raise ValueError("Docker Engine API version is invalid")
        target = parsed.path[len(prefix) - 1:] + (("?" + parsed.query) if parsed.query else "")
        fencing = _FENCING_CONTEXT.get()
        if fencing is None:
            raise RuntimeError("Docker operation has no active fencing context")
        controller, session, digest = fencing
        headers = dict(kwargs.pop("headers", {}) or {})
        headers.update({
            "X-Shade-Docker-Target": target,
            "X-Shade-Gateway-Token": self._secret,
            "X-Shade-Controller-Lease": controller,
            "X-Shade-Session-Lease": session,
            "X-Shade-Session-Digest": digest,
        })
        return "/v1/engine", {"headers": headers, **kwargs}

    async def request(self, method: str, path: str, **kwargs):
        endpoint, args = self._gateway_args(path, **kwargs)
        return await self._client.request(method, endpoint, **args)

    def stream(self, method: str, path: str, **kwargs):
        endpoint, args = self._gateway_args(path, **kwargs)
        return self._client.stream(method, endpoint, **args)


    async def browser_relay(
        self, container_id: str, method: str, path: str,
        payload: dict | None = None,
    ) -> dict:
        fencing = _SESSION_FENCING_CONTEXT.get()
        if fencing is None:
            raise RuntimeError("Browser relay has no active session fencing context")
        controller_lease, session_lease, digest = fencing
        response = await self._client.post(
            "/v1/browser/relay",
            json={
                "container_id": container_id,
                "method": method,
                "path": path,
                "payload": payload,
            },
            headers={
                "X-Shade-Gateway-Token": self._secret,
                "X-Shade-Controller-Lease": controller_lease,
                "X-Shade-Session-Lease": session_lease,
                "X-Shade-Session-Digest": digest,
            },
            timeout=httpx.Timeout(30.0, connect=2.0),
        )
        if response.status_code != 200:
            raise RuntimeError("Shade browser relay rejected operation")
        data = response.json()
        if not isinstance(data, dict):
            raise RuntimeError("Shade browser relay returned invalid data")
        return data

    async def ping(self) -> bool:
        response = await self._client.get("/health/ready")
        return response.status_code == 200

    async def aclose(self) -> None:
        await self._client.aclose()

class GatewayConfigError(RuntimeError):
    pass


def _owned_session_labels(labels: object, session_digest: str) -> bool:
    """Accept only resources explicitly managed for this exact session digest."""
    return (
        isinstance(labels, dict)
        and labels.get("io.satori.shade.managed") == "true"
        and labels.get("io.satori.shade.session") == session_digest
    )


def _filter_owned_listing(payload: object, session_digest: str) -> list[dict]:
    """Prevent a session from enumerating another tenant's Docker resources."""
    if not isinstance(payload, list):
        raise ValueError("Docker resource listing is not an array")
    return [
        item for item in payload
        if isinstance(item, dict) and _owned_session_labels(item.get("Labels"), session_digest)
    ]

def _system_inventory_route_allowed(method: str, path: str, session_digest: str) -> bool:
    """Reserve the zero digest for controller-fenced, read-only janitor inventory."""
    if session_digest != "0" * 64:
        return True
    return method == "GET" and path in {"/containers/json", "/networks"}


def _filter_managed_listing(payload: object, *, resource_kind: str) -> list[dict]:
    """Return strictly valid Shade resources; malformed managed rows fail closed."""
    if not isinstance(payload, list) or resource_kind not in {"container", "network"}:
        raise ValueError("Docker managed inventory is invalid")
    visible: list[dict] = []
    expected_kinds = {"browser", "gateway"} if resource_kind == "container" else {
        "session", "egress"
    }
    for item in payload:
        if not isinstance(item, dict):
            raise ValueError("Docker managed inventory contains an invalid row")
        labels = item.get("Labels")
        if labels is None:
            continue
        if not isinstance(labels, dict):
            raise ValueError("Docker managed inventory contains invalid labels")
        if labels.get("io.satori.shade.managed") != "true":
            continue
        digest = labels.get("io.satori.shade.session")
        kind = labels.get("io.satori.shade.kind")
        if (
            set(labels) != {
                "io.satori.shade.managed", "io.satori.shade.session",
                "io.satori.shade.kind", "io.satori.shade.expires-at",
            }
            or not isinstance(digest, str) or not _DIGEST.fullmatch(digest)
            or not isinstance(kind, str) or kind not in expected_kinds
            or not re.fullmatch(r"[0-9]{1,12}", str(labels.get("io.satori.shade.expires-at", "")))
        ):
            raise ValueError("Docker managed inventory contains malformed Shade labels")
        suffix = digest[:24]
        if resource_kind == "container":
            names = item.get("Names")
            expected = (
                f"/satori-shade-browser-{suffix}"
                if kind == "browser" else f"/satori-shade-tor-{suffix}"
            )
            if not isinstance(names, list) or names != [expected]:
                raise ValueError("Docker managed container name violates Shade policy")
        else:
            expected = (
                f"satori-shade-net-{suffix}"
                if kind == "session" else f"satori-shade-egress-{suffix}"
            )
            if item.get("Name") != expected:
                raise ValueError("Docker managed network name violates Shade policy")
        visible.append(item)
    return visible


def _browser_relay_method_allowed(method: object) -> bool:
    return isinstance(method, str) and method in {"GET", "POST", "DELETE"}


def _container_matches_session_policy(
    inspected: object,
    session_digest: str,
    *,
    browser_image: str | None = None,
    gateway_image: str | None = None,
) -> bool:
    """Require an inspected container's exact Shade role, name, labels and image."""
    if not isinstance(inspected, dict):
        return False
    config = inspected.get("Config")
    if not isinstance(config, dict):
        return False
    labels = config.get("Labels")
    if (
        not isinstance(labels, dict)
        or set(labels) != {
            "io.satori.shade.managed", "io.satori.shade.session",
            "io.satori.shade.kind", "io.satori.shade.expires-at",
        }
        or not _owned_session_labels(labels, session_digest)
        or not re.fullmatch(
            r"[0-9]{1,12}", str(labels.get("io.satori.shade.expires-at", ""))
        )
    ):
        return False
    kind = labels.get("io.satori.shade.kind")
    if kind == "browser":
        expected_name, expected_image = (
            f"/satori-shade-browser-{session_digest[:24]}", browser_image
        )
    elif kind == "gateway":
        expected_name, expected_image = (
            f"/satori-shade-tor-{session_digest[:24]}", gateway_image
        )
    else:
        return False
    return (
        inspected.get("Name") == expected_name
        and (expected_image is None or config.get("Image") == expected_image)
    )


def _browser_container_owned_by_session(
    inspected: object, session_digest: str
) -> bool:
    if not _container_matches_session_policy(inspected, session_digest):
        return False
    config = inspected.get("Config")
    return isinstance(config, dict) and config.get("Labels", {}).get(
        "io.satori.shade.kind"
    ) == "browser"


def _valid_network_attachment(
    network_ref: str,
    payload: object,
    *,
    session_digest: str,
) -> bool:
    """Only attach the session Tor gateway to its private browser network."""
    if not isinstance(payload, dict):
        return False
    return (
        network_ref == f"satori-shade-net-{session_digest[:24]}"
        and payload.get("Container") == f"satori-shade-tor-{session_digest[:24]}"
        and payload.get("EndpointConfig") == {"Aliases": ["shade-tor"]}
        and set(payload) == {"Container", "EndpointConfig"}
    )


def _valid_network_create_payload(payload: object, *, session_digest: str) -> bool:
    """Permit only isolated Shade bridge networks with the expected IPAM policy."""
    if not isinstance(payload, dict):
        return False
    suffix = session_digest[:24]
    name = payload.get("Name")
    is_session = name == f"satori-shade-net-{suffix}"
    is_egress = name == f"satori-shade-egress-{suffix}"
    if not (is_session or is_egress):
        return False
    labels = payload.get("Labels")
    if (
        not isinstance(labels, dict)
        or set(labels) != {
            "io.satori.shade.managed", "io.satori.shade.session",
            "io.satori.shade.expires-at", "io.satori.shade.kind",
        }
        or not _owned_session_labels(labels, session_digest)
        or not re.fullmatch(r"[0-9]{1,12}", str(labels.get("io.satori.shade.expires-at", "")))
        or labels.get("io.satori.shade.kind") != ("session" if is_session else "egress")
    ):
        return False
    expected_keys = {"Name", "CheckDuplicate", "Driver", "Internal",
                     "Attachable", "EnableIPv6", "Labels"}
    if is_session:
        expected_keys.add("IPAM")
    if (
        set(payload) != expected_keys
        or payload.get("CheckDuplicate") is not True
        or payload.get("Driver") != "bridge"
        or payload.get("Internal") is not is_session
        or payload.get("Attachable") is not False
        or payload.get("EnableIPv6") is not False
    ):
        return False
    if is_session:
        ipam = payload.get("IPAM")
        if (
            not isinstance(ipam, dict)
            or set(ipam) != {"Driver", "Config"}
            or ipam.get("Driver") != "default"
            or not isinstance(ipam.get("Config"), list)
            or len(ipam["Config"]) != 1
            or not isinstance(ipam["Config"][0], dict)
            or set(ipam["Config"][0]) != {"Subnet"}
        ):
            return False
        try:
            subnet = ipaddress.ip_network(ipam["Config"][0]["Subnet"], strict=True)
        except (TypeError, ValueError):
            return False
        if (
            subnet.version != 4 or subnet.prefixlen != 28
            or not subnet.subnet_of(ipaddress.ip_network("172.30.0.0/16"))
        ):
            return False
    return True


def _gateway_network_matches_session_policy(
    network_data: object,
    *,
    session_digest: str,
    kind: str,
) -> bool:
    """Validate Docker's inspected network, not only the caller's create payload."""
    if not isinstance(network_data, dict) or kind not in {"session", "egress"}:
        return False
    suffix = session_digest[:24]
    expected_name = (
        f"satori-shade-net-{suffix}"
        if kind == "session"
        else f"satori-shade-egress-{suffix}"
    )
    labels = network_data.get("Labels")
    if (
        network_data.get("Name") != expected_name
        or network_data.get("Driver") != "bridge"
        or network_data.get("Internal") is not (kind == "session")
        or network_data.get("Attachable") is not False
        or network_data.get("EnableIPv6") is not False
        or not isinstance(labels, dict)
        or set(labels) != {
            "io.satori.shade.managed",
            "io.satori.shade.session",
            "io.satori.shade.expires-at",
            "io.satori.shade.kind",
        }
        or not _owned_session_labels(labels, session_digest)
        or labels.get("io.satori.shade.kind") != kind
        or not re.fullmatch(
            r"[0-9]{1,12}", str(labels.get("io.satori.shade.expires-at", ""))
        )
    ):
        return False
    ipam = network_data.get("IPAM")
    if (
        not isinstance(ipam, dict)
        or not {"Driver", "Config"}.issubset(ipam)
        or not set(ipam).issubset({"Driver", "Options", "Config"})
        or ipam.get("Driver") != "default"
        or ipam.get("Options") not in (None, {})
    ):
        return False
    configs = ipam.get("Config")
    if not isinstance(configs, list):
        return False
    if kind == "egress":
        return not configs
    if (
        len(configs) != 1
        or not isinstance(configs[0], dict)
        or not {"Subnet"}.issubset(configs[0])
        or not set(configs[0]).issubset({"Subnet", "Gateway"})
    ):
        return False
    try:
        subnet = ipaddress.ip_network(configs[0]["Subnet"], strict=True)
        gateway = configs[0].get("Gateway")
        gateway_address = ipaddress.ip_address(gateway) if gateway else None
    except (KeyError, TypeError, ValueError):
        return False
    return (
        subnet.version == 4
        and subnet.prefixlen == 28
        and subnet.subnet_of(ipaddress.ip_network("172.30.0.0/16"))
        and (gateway_address is None or (
            gateway_address.version == 4 and gateway_address in subnet
            and gateway_address not in {subnet.network_address, subnet.broadcast_address}
        ))
    )


def _gateway_cidr_matches_session_network(
    payload: object,
    network_data: object,
    *,
    session_digest: str,
) -> bool:
    """Require Tor's firewall CIDR to equal this session's actual Docker subnet."""
    if not isinstance(payload, dict) or not isinstance(network_data, dict):
        return False
    if not _gateway_network_matches_session_policy(
        network_data, session_digest=session_digest, kind="session"
    ):
        return False
    env = payload.get("Env")
    if not isinstance(env, list):
        return False
    cidr_values = []
    for item in env:
        if isinstance(item, str) and item.startswith("SHADE_SESSION_CIDR="):
            cidr_values.append(item.partition("=")[2])
    if len(cidr_values) != 1:
        return False
    ipam = network_data.get("IPAM")
    configs = ipam.get("Config") if isinstance(ipam, dict) else None
    if not isinstance(configs, list) or len(configs) != 1 or not isinstance(configs[0], dict):
        return False
    try:
        requested = ipaddress.ip_network(cidr_values[0], strict=True)
        actual = ipaddress.ip_network(configs[0]["Subnet"], strict=True)
    except (KeyError, TypeError, ValueError):
        return False
    return (
        requested == actual
        and actual.version == 4
        and actual.prefixlen == 28
        and actual.subnet_of(ipaddress.ip_network("172.30.0.0/16"))
    )


def _valid_container_create_payload(
    payload: object,
    *,
    session_digest: str,
    name: str,
    browser_image: str | None,
    gateway_image: str | None,
) -> bool:
    """Enforce the Shade container sandbox at the Docker socket boundary."""
    if not isinstance(payload, dict):
        return False
    suffix = session_digest[:24]
    is_browser = name == f"satori-shade-browser-{suffix}"
    is_gateway = name == f"satori-shade-tor-{suffix}"
    if not (is_browser or is_gateway):
        return False
    expected_image = browser_image if is_browser else gateway_image
    if not expected_image or payload.get("Image") != expected_image:
        return False
    labels = payload.get("Labels")
    if (
        not isinstance(labels, dict)
        or set(labels) != {
            "io.satori.shade.managed", "io.satori.shade.session",
            "io.satori.shade.expires-at", "io.satori.shade.kind",
        }
        or not _owned_session_labels(labels, session_digest)
        or not re.fullmatch(r"[0-9]{1,12}", str(labels.get("io.satori.shade.expires-at", "")))
        or labels.get("io.satori.shade.kind") != ("browser" if is_browser else "gateway")
    ):
        return False
    env = payload.get("Env")
    if not isinstance(env, list) or any(not isinstance(item, str) for item in env):
        return False
    if is_browser:
        expected_env = {
            "SHADE_BROWSER_CONTROL_TOKEN_FILE=/run/shade/control.token",
            "HTTP_PROXY=socks5h://shade-tor:9050",
            "HTTPS_PROXY=socks5h://shade-tor:9050",
            "ALL_PROXY=socks5h://shade-tor:9050",
            "http_proxy=socks5h://shade-tor:9050",
            "https_proxy=socks5h://shade-tor:9050",
            "all_proxy=socks5h://shade-tor:9050",
            "NO_PROXY=127.0.0.1,localhost,shade-tor",
            "no_proxy=127.0.0.1,localhost,shade-tor",
        }
        if set(env) != expected_env or len(env) != len(expected_env):
            return False
    else:
        if len(env) != 3:
            return False
        env_values: dict[str, str] = {}
        for item in env:
            key, separator, value = item.partition("=")
            if not separator or key in env_values:
                return False
            env_values[key] = value
        try:
            session_cidr = ipaddress.ip_network(
                env_values["SHADE_SESSION_CIDR"], strict=True
            )
        except (KeyError, TypeError, ValueError):
            return False
        if (
            session_cidr.version != 4
            or session_cidr.prefixlen != 28
            or not session_cidr.subnet_of(ipaddress.ip_network("172.30.0.0/16"))
            or env_values.get("SHADE_TOR_TRANSPORT") not in {
                "direct", "obfs4", "snowflake"
            }
            or env_values.get("SHADE_BRIDGE_FILE") != "/run/shade/bridges"
        ):
            return False
    host = payload.get("HostConfig")
    if not isinstance(host, dict):
        return False
    common = {
        "NetworkMode", "ReadonlyRootfs", "Privileged", "CapDrop", "SecurityOpt",
        "Memory", "MemorySwap", "PidsLimit", "Init", "RestartPolicy", "Tmpfs",
        "Binds", "PortBindings", "PublishAllPorts",
    }
    if is_browser:
        required = common | {"NanoCpus", "ReadonlyPaths", "MaskedPaths"}
        expected_network = f"satori-shade-net-{suffix}"
        expected_tmpfs = {
            "/tmp": "rw,noexec,nosuid,size=128m,mode=1777",
            "/run": "rw,noexec,nosuid,size=32m,mode=0755",
            "/run/shade": "rw,noexec,nosuid,size=1m,mode=0700,uid=10001,gid=10001",
            "/home/shade": "rw,noexec,nosuid,size=128m,mode=0700,uid=10001,gid=10001",
        }
        memory_min, memory_max = 256 * 1024**2, 4 * 1024**3
        pids_min, pids_max = 64, 1024
    else:
        required = common
        expected_network = f"satori-shade-egress-{suffix}"
        expected_tmpfs = {
            "/tmp": "rw,noexec,nosuid,size=64m,mode=1777",
            "/run/shade": "rw,noexec,nosuid,size=1m,mode=0755",
        }
        memory_min, memory_max = 128 * 1024**2, 2 * 1024**3
        pids_min, pids_max = 32, 512
    if set(host) != required:
        return False
    memory, pids = host.get("Memory"), host.get("PidsLimit")
    if (
        host.get("NetworkMode") != expected_network
        or host.get("ReadonlyRootfs") is not True
        or host.get("Privileged") is not False
        or host.get("CapDrop") != ["ALL"]
        or host.get("SecurityOpt") != ["no-new-privileges:true"]
        or not isinstance(memory, int) or isinstance(memory, bool)
        or not memory_min <= memory <= memory_max
        or host.get("MemorySwap") != memory
        or not isinstance(pids, int) or isinstance(pids, bool)
        or not pids_min <= pids <= pids_max
        or host.get("Init") is not True
        or host.get("RestartPolicy") != {"Name": "no"}
        or host.get("Tmpfs") != expected_tmpfs
        or host.get("Binds") != []
        or host.get("PortBindings") != {}
        or host.get("PublishAllPorts") is not False
    ):
        return False
    if is_browser:
        cpus = host.get("NanoCpus")
        if (
            not isinstance(cpus, int) or isinstance(cpus, bool)
            or not 100_000_000 <= cpus <= 4_000_000_000
            or host.get("ReadonlyPaths") != ["/proc/bus", "/proc/fs", "/proc/irq", "/proc/sys"]
            or host.get("MaskedPaths") != ["/proc/kcore", "/proc/keys", "/proc/timer_list"]
            or set(payload) != {"Image", "Env", "Labels", "HostConfig"}
        ):
            return False
    elif (
        set(payload) != {"Image", "Env", "Labels", "ExposedPorts", "HostConfig"}
        or payload.get("ExposedPorts") != {"9050/tcp": {}}
    ):
        return False
    return True


async def _read_bounded_request_body(
    request: Request,
    *,
    maximum: int,
    timeout_seconds: float,
) -> bytes:
    """Bound both the size and wall-clock time of an inbound Docker body."""
    parts: list[bytes] = []
    total = 0
    try:
        async with asyncio.timeout(timeout_seconds):
            async for part in request.stream():
                total += len(part)
                if total > maximum:
                    raise HTTPException(413, "Docker request body too large")
                parts.append(part)
    except TimeoutError as exc:
        raise HTTPException(408, "Docker request body timed out") from exc
    return b"".join(parts)


def _content_length_exceeds_limit(value: object, maximum: int) -> bool:
    """Parse an upstream length strictly before accepting a streamed response."""
    if value is None:
        return False
    if not isinstance(value, str) or not re.fullmatch(r"[0-9]{1,20}", value):
        raise ValueError("Docker response content length is invalid")
    return int(value) > maximum


def _remaining_operation_time(deadline: float, *, now: float | None = None) -> float:
    """Return remaining wall-clock budget or fail once the operation deadline expires."""
    remaining = deadline - (time.monotonic() if now is None else now)
    if remaining <= 0:
        raise TimeoutError("Shade Docker operation deadline exceeded")
    return remaining


def _safe_engine_target(method: str, raw_path: str) -> str:
    """Allow only the Docker API subset used by Shade; reject traversal/upgrades."""
    if method not in {"GET", "POST", "PUT", "DELETE"}:
        raise HTTPException(405, "Docker method is not allowed")
    parsed = urlsplit(raw_path)
    if parsed.scheme or parsed.netloc or parsed.fragment or not parsed.path.startswith("/"):
        raise HTTPException(400, "Invalid Docker target")
    path = unquote(parsed.path)
    if "\x00" in path or "\\" in path or any(part in {".", ".."} for part in path.split("/")):
        raise HTTPException(400, "Invalid Docker target")
    if path.startswith("/v1.") or path.startswith("/_"):
        raise HTTPException(403, "Unversioned or caller-versioned Docker routes are blocked")
    if path == "/networks/create":
        allowed = method == "POST"
    elif path == "/networks":
        allowed = method == "GET"
    elif re.fullmatch(
        r"/networks/(?:[0-9a-f]{12,64}|satori-shade-(?:net|egress)-[0-9a-f]{24})", path
    ):
        allowed = method in {"GET", "DELETE"}
    elif re.fullmatch(
        r"/networks/(?:[0-9a-f]{12,64}|satori-shade-(?:net|egress)-[0-9a-f]{24})/connect", path
    ):
        allowed = method == "POST"
    elif path == "/containers/create":
        allowed = method == "POST"
    elif path in {"/containers/json", "/networks"}:
        allowed = method == "GET"
    elif re.fullmatch(
        r"/containers/(?:[0-9a-f]{12,64}|satori-shade-(?:browser|tor)-[0-9a-f]{24})/json", path
    ):
        allowed = method == "GET"
    elif re.fullmatch(
        r"/containers/(?:[0-9a-f]{12,64}|"
        r"satori-shade-(?:browser|tor)-[0-9a-f]{24})/(start|stop|kill)",
        path,
    ):
        allowed = method == "POST"
    elif re.fullmatch(
        r"/containers/(?:[0-9a-f]{12,64}|satori-shade-(?:browser|tor)-[0-9a-f]{24})/archive",
        path,
    ):
        allowed = method in {"GET", "PUT"}
    elif re.fullmatch(
        r"/containers/(?:[0-9a-f]{12,64}|satori-shade-(?:browser|tor)-[0-9a-f]{24})", path
    ):
        allowed = method in {"GET", "DELETE"}
    elif re.fullmatch(
        r"/containers/(?:[0-9a-f]{12,64}|satori-shade-browser-[0-9a-f]{24})/exec",
        path,
    ):
        allowed = method == "POST"
    elif re.fullmatch(r"/exec/[0-9a-f]{12,64}/start", path):
        allowed = method == "POST"
    elif re.fullmatch(r"/exec/[0-9a-f]{12,64}/json", path):
        allowed = method == "GET"
    else:
        allowed = False
    if not allowed:
        raise HTTPException(403, "Docker route is outside the Shade allowlist")
    from urllib.parse import parse_qsl, urlencode
    if re.search(r"%(?![0-9A-Fa-f]{2})", parsed.query):
        raise HTTPException(400, "Docker query encoding is invalid")
    try:
        pairs = parse_qsl(
            parsed.query,
            keep_blank_values=True,
            strict_parsing=True,
            max_num_fields=16,
            encoding="utf-8",
            errors="strict",
        )
    except (UnicodeDecodeError, ValueError) as exc:
        raise HTTPException(400, "Docker query encoding is invalid") from exc
    keys = [key for key, _ in pairs]
    if len(keys) != len(set(keys)):
        raise HTTPException(400, "Duplicate Docker query parameters are not allowed")
    if any(key not in _ALLOWED_QUERY for key in keys):
        raise HTTPException(400, "Docker query parameter is not allowed")
    if path.endswith("/archive"):
        archive_paths = [value for key, value in pairs if key == "path"]
        if archive_paths != ["/run/shade"]:
            raise HTTPException(403, "Docker archive access is restricted to Shade tmpfs")
    return path + (("?" + urlencode(pairs, doseq=True)) if pairs else "")


def create_shade_docker_gateway_app(
    redis_url: str,
    *,
    namespace: str = "default",
    socket_path: str = "/var/run/docker.sock",
    api_version: str = "v1.45",
    max_request_bytes: int = 2 * 1024 * 1024,
    max_response_bytes: int = 16 * 1024 * 1024,
    max_operation_seconds: int = 120,
    shared_secret: str | None = None,
    browser_image: str | None = None,
    gateway_image: str | None = None,
) -> FastAPI:
    """Create the isolated gateway. Never mount this app into the public API."""
    if not redis_url or not namespace or not re.fullmatch(r"[a-z0-9_-]{1,48}", namespace):
        raise GatewayConfigError("gateway Redis configuration is invalid")
    if not isinstance(shared_secret, str) or len(shared_secret) < 32:
        raise GatewayConfigError("gateway shared secret is invalid")
    if not socket_path.startswith("/") or not re.fullmatch(r"v1\.\d+", api_version):
        raise GatewayConfigError("gateway Docker configuration is invalid")
    if not 1 <= max_operation_seconds <= 120:
        raise GatewayConfigError("gateway operation deadline is invalid")
    if not 1_024 <= max_request_bytes <= 16 * 1024 * 1024:
        raise GatewayConfigError("gateway request size limit is invalid")
    if not 1_024 <= max_response_bytes <= 64 * 1024 * 1024:
        raise GatewayConfigError("gateway response size limit is invalid")

    redis = Redis.from_url(redis_url, decode_responses=True, socket_connect_timeout=2,
                           socket_timeout=2)
    client = httpx.AsyncClient(
        base_url="http://docker/",
        transport=httpx.AsyncHTTPTransport(uds=socket_path),
        timeout=httpx.Timeout(max_operation_seconds, connect=2.0),
        trust_env=False,
        follow_redirects=False,
    )
    key_root = f"satory:shadow:{namespace}:sessions:v1"
    controller_key = key_root + ":controller-lease"

    @asynccontextmanager
    async def lifespan(_app: FastAPI):
        try:
            yield
        finally:
            await client.aclose()
            await redis.aclose()

    app = FastAPI(title="Satori Shade Docker Fencing Gateway", docs_url=None,
                  redoc_url=None, openapi_url=None, lifespan=lifespan)

    @app.get("/health/live", include_in_schema=False)
    async def live() -> dict[str, str]:
        return {"status": "ok"}

    @app.get("/health/ready", include_in_schema=False)
    async def ready() -> dict[str, str]:
        try:
            await redis.ping()
            response = await client.get("/_ping")
            if response.status_code != 200 or response.text.strip().upper() != "OK":
                raise RuntimeError("Docker ping failed")
        except Exception as exc:
            raise HTTPException(503, "gateway dependency unavailable") from exc
        return {"status": "ready"}

    @app.api_route("/v1/engine", methods=["GET", "POST", "PUT", "DELETE"])
    async def forward(
        request: Request,
        x_shade_controller_lease: str = Header(..., alias="X-Shade-Controller-Lease"),
        x_shade_session_lease: str = Header(..., alias="X-Shade-Session-Lease"),
        x_shade_session_digest: str = Header(..., alias="X-Shade-Session-Digest"),
        x_shade_gateway_token: str = Header(..., alias="X-Shade-Gateway-Token"),
    ):
        if not hmac.compare_digest(x_shade_gateway_token, shared_secret):
            raise HTTPException(401, "Gateway authentication failed")
        if (
            not _TOKEN.fullmatch(x_shade_controller_lease)
            or not _TOKEN.fullmatch(x_shade_session_lease)
        ):
            raise HTTPException(403, "Invalid fencing lease")
        if not _DIGEST.fullmatch(x_shade_session_digest):
            raise HTTPException(403, "Invalid session identity")
        target_header = request.headers.get("x-shade-docker-target", "")
        if len(target_header) > 2048:
            raise HTTPException(400, "Docker target is too long")
        target = _safe_engine_target(request.method, target_header)
        declared_length = request.headers.get("content-length")
        try:
            request_too_large = _content_length_exceeds_limit(
                declared_length, max_request_bytes
            )
        except ValueError as exc:
            raise HTTPException(400, "Invalid content length") from exc
        if request_too_large:
            raise HTTPException(413, "Docker request body too large")
        body = await _read_bounded_request_body(
            request, maximum=max_request_bytes, timeout_seconds=max_operation_seconds
        )
        connection_tokens = {
            token.strip().lower()
            for token in request.headers.get("connection", "").split(",")
            if token.strip()
        }
        if request.headers.get("upgrade") or "upgrade" in connection_tokens:
            raise HTTPException(501, "Docker protocol upgrades are not supported")
        session_key = f"{key_root}:session:{x_shade_session_digest}"
        operation_id = secrets.token_urlsafe(24)
        active_ms = (max_operation_seconds + 15) * 1000
        try:
            admitted = await redis.eval(
                _OPERATION_BEGIN, 4, controller_key, session_key,
                controller_key + ":docker-active", session_key + ":docker-active",
                x_shade_controller_lease, x_shade_session_lease, operation_id, active_ms,
            )
        except Exception as exc:
            raise HTTPException(503, "Fencing authority unavailable") from exc
        if not admitted:
            raise HTTPException(409, "Fencing lease is stale")
        operation_deadline = time.monotonic() + max_operation_seconds

        try:
            def owned_labels(labels: object) -> bool:
                return _owned_session_labels(labels, x_shade_session_digest)
    
            async def require_container(container_ref: str) -> None:
                if not re.fullmatch(
                    r"(?:[0-9a-f]{12,64}|satori-shade-(?:browser|tor)-[0-9a-f]{24})",
                    container_ref,
                ):
                    raise HTTPException(403, "Container is outside this Shade session")
                try:
                    inspected = await asyncio.wait_for(
                        client.get(
                            f"/{api_version}/containers/{quote(container_ref, safe='')}/json"
                        ),
                        timeout=_remaining_operation_time(operation_deadline),
                    )
                    data = inspected.json() if inspected.status_code == 200 else None
                    labels = (
                        data.get("Config", {}).get("Labels")
                        if isinstance(data, dict) else None
                    )
                except Exception as exc:
                    raise HTTPException(503, "Docker resource ownership check failed") from exc
                if not _container_matches_session_policy(
                    data,
                    x_shade_session_digest,
                    browser_image=browser_image,
                    gateway_image=gateway_image,
                ):
                    raise HTTPException(403, "Container inspection violates Shade policy")
    
            async def require_network(network_ref: str) -> object:
                if not re.fullmatch(
                    r"(?:[0-9a-f]{12,64}|satori-shade-(?:net|egress)-[0-9a-f]{24})",
                    network_ref,
                ):
                    raise HTTPException(403, "Network is outside this Shade session")
                try:
                    inspected = await asyncio.wait_for(
                        client.get(
                            f"/{api_version}/networks/{quote(network_ref, safe='')}"
                        ),
                        timeout=_remaining_operation_time(operation_deadline),
                    )
                    data = inspected.json() if inspected.status_code == 200 else None
                    labels = data.get("Labels") if isinstance(data, dict) else None
                except Exception as exc:
                    raise HTTPException(503, "Docker resource ownership check failed") from exc
                if not owned_labels(labels):
                    raise HTTPException(403, "Network is outside this Shade session")
                network_name = data.get("Name") if isinstance(data, dict) else None
                if network_name == f"satori-shade-net-{x_shade_session_digest[:24]}":
                    network_kind = "session"
                elif network_name == f"satori-shade-egress-{x_shade_session_digest[:24]}":
                    network_kind = "egress"
                else:
                    raise HTTPException(403, "Network is outside this Shade topology")
                if not _gateway_network_matches_session_policy(
                    data, session_digest=x_shade_session_digest, kind=network_kind
                ):
                    raise HTTPException(403, "Network inspection violates Shade policy")
                return data
    
            target_parts = urlsplit(target)
            route_path = target_parts.path
            route_query = parse_qs(target_parts.query, keep_blank_values=True)
            inventory_request = x_shade_session_digest == "0" * 64
            if not _system_inventory_route_allowed(
                request.method, route_path, x_shade_session_digest
            ):
                raise HTTPException(403, "System inventory lease is read-only")
            if route_path == "/containers/create":
                try:
                    payload = json.loads(body)
                except (ValueError, UnicodeDecodeError) as exc:
                    raise HTTPException(400, "Container creation payload is invalid") from exc
                expected_names = [
                    f"satori-shade-browser-{x_shade_session_digest[:24]}",
                    f"satori-shade-tor-{x_shade_session_digest[:24]}",
                ]
                container_name = route_query.get("name", [""])[0]
                if (
                    not isinstance(payload, dict)
                    or route_query.get("name") not in ([expected_names[0]], [expected_names[1]])
                    or not _valid_container_create_payload(
                        payload, session_digest=x_shade_session_digest,
                        name=container_name,
                        browser_image=browser_image, gateway_image=gateway_image,
                    )
                ):
                    raise HTTPException(403, "Container creation violates the Shade sandbox policy")
                session_network = f"satori-shade-net-{x_shade_session_digest[:24]}"
                session_network_data = await require_network(session_network)
                if not _gateway_network_matches_session_policy(
                    session_network_data,
                    session_digest=x_shade_session_digest,
                    kind="session",
                ):
                    raise HTTPException(403, "Session network inspection violates Shade policy")
                if container_name == expected_names[1]:
                    egress_network = f"satori-shade-egress-{x_shade_session_digest[:24]}"
                    egress_network_data = await require_network(egress_network)
                    if not _gateway_network_matches_session_policy(
                        egress_network_data,
                        session_digest=x_shade_session_digest,
                        kind="egress",
                    ):
                        raise HTTPException(
                            403, "Tor egress network inspection violates Shade policy"
                        )
                    if not _gateway_cidr_matches_session_network(
                        payload, session_network_data,
                        session_digest=x_shade_session_digest,
                    ):
                        raise HTTPException(
                            403, "Tor firewall CIDR does not match the session network"
                        )
            elif route_path == "/networks/create":
                try:
                    payload = json.loads(body)
                except (ValueError, UnicodeDecodeError) as exc:
                    raise HTTPException(400, "Network creation payload is invalid") from exc
                allowed_names = {
                    f"satori-shade-net-{x_shade_session_digest[:24]}",
                    f"satori-shade-egress-{x_shade_session_digest[:24]}",
                }
                if (
                    not isinstance(payload, dict)
                    or payload.get("Name") not in allowed_names
                    or not _valid_network_create_payload(
                        payload, session_digest=x_shade_session_digest
                    )
                ):
                    raise HTTPException(403, "Network creation violates the Shade network policy")
            elif route_path == "/containers/json":
                pass
            elif route_path == "/networks":
                pass
            elif route_path.startswith("/containers/"):
                await require_container(route_path.split("/")[2])
            elif route_path.startswith("/networks/"):
                network_ref = route_path.split("/")[2]
                await require_network(network_ref)
                if route_path.endswith("/connect"):
                    try:
                        connect_payload = json.loads(body)
                    except (ValueError, UnicodeDecodeError) as exc:
                        raise HTTPException(400, "Network connect payload is invalid") from exc
                    container_ref = (
                        connect_payload.get("Container")
                        if isinstance(connect_payload, dict) else None
                    )
                    if not _valid_network_attachment(
                        network_ref, connect_payload,
                        session_digest=x_shade_session_digest,
                    ):
                        raise HTTPException(403, "Network attachment is outside the Shade topology")
                    await require_container(container_ref)
            elif route_path.startswith("/exec/"):
                exec_id = route_path.split("/")[2]
                try:
                    inspected = await asyncio.wait_for(
                        client.get(
                            f"/{api_version}/exec/{quote(exec_id, safe='')}/json"
                        ),
                        timeout=_remaining_operation_time(operation_deadline),
                    )
                    data = inspected.json() if inspected.status_code == 200 else None
                    container_ref = data.get("ContainerID") if isinstance(data, dict) else None
                except Exception as exc:
                    raise HTTPException(503, "Docker exec ownership check failed") from exc
                if not isinstance(container_ref, str):
                    raise HTTPException(403, "Docker exec is outside this Shade session")
                await require_container(container_ref)
        except BaseException:
            try:
                await redis.eval(
                    _OPERATION_END, 2,
                    controller_key + ":docker-active",
                    session_key + ":docker-active",
                    operation_id,
                )
            except Exception:
                pass
            raise

        upstream_headers = {}
        content_type = request.headers.get("content-type")
        if content_type:
            upstream_headers["content-type"] = content_type
        query_target = f"/{api_version}/{target.lstrip('/')}"
        try:
            upstream_request = client.build_request(
                request.method, query_target, content=body or None, headers=upstream_headers
            )
            upstream = await asyncio.wait_for(
                client.send(upstream_request, stream=True),
                timeout=_remaining_operation_time(operation_deadline),
            )
            if 300 <= upstream.status_code < 400:
                await upstream.aclose()
                raise HTTPException(502, "Docker redirect rejected")
            content_length = upstream.headers.get("content-length")
            try:
                too_large = _content_length_exceeds_limit(
                    content_length, max_response_bytes
                )
            except ValueError as exc:
                await upstream.aclose()
                raise HTTPException(502, "Docker response length is invalid") from exc
            if too_large:
                await upstream.aclose()
                raise HTTPException(502, "Docker response too large")
        except HTTPException:
            try:
                await redis.eval(_OPERATION_END, 2, controller_key + ":docker-active",
                                 session_key + ":docker-active", operation_id)
            finally:
                raise
        except Exception as exc:
            await redis.eval(_OPERATION_END, 2, controller_key + ":docker-active",
                             session_key + ":docker-active", operation_id)
            raise HTTPException(502, "Docker Engine request failed") from exc

        async def stream() -> AsyncIterator[bytes]:
            total = 0
            try:
                async with asyncio.timeout_at(operation_deadline):
                    if route_path in {"/containers/json", "/networks"}:
                        listing = bytearray()
                        async for chunk in upstream.aiter_bytes():
                            total += len(chunk)
                            if total > max_response_bytes:
                                raise RuntimeError("Docker response exceeded configured limit")
                            listing.extend(chunk)
                        try:
                            resources = json.loads(listing)
                            if inventory_request:
                                visible = _filter_managed_listing(
                                    resources,
                                    resource_kind=(
                                        "container"
                                        if route_path == "/containers/json"
                                        else "network"
                                    ),
                                )
                            else:
                                visible = _filter_owned_listing(resources, x_shade_session_digest)
                        except (ValueError, UnicodeDecodeError) as exc:
                            raise RuntimeError("Docker resource listing is invalid") from exc
                        yield json.dumps(visible, separators=(",", ":")).encode("utf-8")
                    else:
                        async for chunk in upstream.aiter_bytes():
                            total += len(chunk)
                            if total > max_response_bytes:
                                raise RuntimeError("Docker response exceeded configured limit")
                            yield chunk
            finally:
                await _close_upstream_and_release(
                    upstream, redis, controller_key + ":docker-active",
                    session_key + ":docker-active", operation_id,
                )

        response_headers = {}
        for name in ("content-type", "docker-experimental", "api-version"):
            if name in upstream.headers:
                response_headers[name] = upstream.headers[name]
        return StreamingResponse(stream(), status_code=upstream.status_code,
                                 headers=response_headers)


    @app.post("/v1/browser/relay")
    async def browser_relay(
        request: Request,
        x_shade_controller_lease: str = Header(..., alias="X-Shade-Controller-Lease"),
        x_shade_session_lease: str = Header(..., alias="X-Shade-Session-Lease"),
        x_shade_session_digest: str = Header(..., alias="X-Shade-Session-Digest"),
        x_shade_gateway_token: str = Header(..., alias="X-Shade-Gateway-Token"),
    ):
        if not hmac.compare_digest(x_shade_gateway_token, shared_secret):
            raise HTTPException(401, "Gateway authentication failed")
        if not _TOKEN.fullmatch(x_shade_controller_lease):
            raise HTTPException(403, "Invalid controller fencing lease")
        if not _TOKEN.fullmatch(x_shade_session_lease):
            raise HTTPException(403, "Invalid session fencing lease")
        if (
            not _DIGEST.fullmatch(x_shade_session_digest)
            or x_shade_session_digest == "0" * 64
        ):
            raise HTTPException(403, "Invalid session identity")
        declared = request.headers.get("content-length")
        try:
            request_too_large = _content_length_exceeds_limit(declared, 16_384)
        except ValueError as exc:
            raise HTTPException(400, "Invalid content length") from exc
        if request_too_large:
            raise HTTPException(413, "Browser relay request too large")
        raw_parts: list[bytes] = []
        raw_size = 0
        async for part in request.stream():
            raw_size += len(part)
            if raw_size > 16_384:
                raise HTTPException(413, "Browser relay request too large")
            raw_parts.append(part)
        raw = b"".join(raw_parts)
        try:
            data = json.loads(raw)
        except (ValueError, UnicodeDecodeError) as exc:
            raise HTTPException(400, "Invalid browser relay request") from exc
        if not isinstance(data, dict) or set(data) != {
            "container_id", "method", "path", "payload"
        }:
            raise HTTPException(400, "Invalid browser relay request")
        container_id = data["container_id"]
        method = data["method"]
        path = data["path"]
        payload = data["payload"]
        if (
            not isinstance(container_id, str)
            or not (
                re.fullmatch(r"[0-9a-f]{12,64}", container_id)
                or container_id == f"satori-shade-browser-{x_shade_session_digest[:24]}"
            )
            or not isinstance(method, str)
            or method not in {"GET", "POST", "DELETE"}
            or not isinstance(path, str)
            or not (
                (path == "/internal/v1/browser/tabs" and method in {"GET", "POST"})
                or (
                    re.fullmatch(r"/internal/v1/browser/tabs/[0-9A-Fa-f-]{8,64}", path)
                    and method == "DELETE"
                )
                or (
                    re.fullmatch(
                        r"/internal/v1/browser/tabs/[0-9A-Fa-f-]{8,64}/navigate", path
                    ) and method == "POST"
                )
                or (
                    re.fullmatch(
                        r"/internal/v1/browser/tabs/[0-9A-Fa-f-]{8,64}/screenshot", path
                    ) and method == "GET"
                )
                or (
                    re.fullmatch(
                        r"/internal/v1/browser/tabs/[0-9A-Fa-f-]{8,64}/input", path
                    ) and method == "POST"
                )
            )
            or (payload is not None and not isinstance(payload, dict))
            or (
                method in {"GET", "DELETE"} and payload is not None
            )
            or (
                method == "POST" and payload is None
            )
        ):
            raise HTTPException(400, "Browser relay operation is not allowed")
        body = b"" if payload is None else json.dumps(
            payload, separators=(",", ":"), ensure_ascii=True
        ).encode("utf-8")
        if len(body) > 8192:
            raise HTTPException(413, "Browser relay payload too large")
        session_key = f"{key_root}:session:{x_shade_session_digest}"
        operation_id = secrets.token_urlsafe(24)
        active_ms = (max_operation_seconds + 5) * 1000
        try:
            admitted = await redis.eval(
                _OPERATION_BEGIN, 4, controller_key, session_key,
                controller_key + ":docker-active", session_key + ":docker-active",
                x_shade_controller_lease, x_shade_session_lease,
                operation_id, active_ms,
            )
        except Exception as exc:
            raise HTTPException(503, "Fencing authority unavailable") from exc
        if not admitted:
            raise HTTPException(409, "Session lease is stale")
        request_name = "-"
        staged = False
        relay_completed = False

        async def engine_request(engine_method: str, engine_path: str, *, json_body=None,
                                 content=None, headers=None, stream=False):
            versioned = f"/{api_version}/{engine_path.lstrip('/')}"
            built = client.build_request(
                engine_method, versioned, json=json_body, content=content, headers=headers
            )
            return await client.send(built, stream=stream)

        async def run_exec(command: list[str], *, max_output: int) -> bytes:
            created = await engine_request(
                "POST", f"containers/{container_id}/exec",
                json_body={
                    "AttachStdout": True, "AttachStderr": True, "Tty": False,
                    "Cmd": command, "User": "10001:10001",
                },
            )
            try:
                created_data = created.json()
            except ValueError as exc:
                raise RuntimeError("Docker exec identity is invalid") from exc
            if created.status_code != 201 or not isinstance(created_data, dict):
                raise RuntimeError("Docker exec creation failed")
            exec_id = created_data.get("Id")
            if not isinstance(exec_id, str) or not re.fullmatch(r"[0-9a-f]{12,64}", exec_id):
                raise RuntimeError("Docker exec identity is invalid")
            started = await engine_request(
                "POST", f"exec/{exec_id}/start",
                json_body={"Detach": False, "Tty": False}, stream=True,
            )
            try:
                if started.status_code != 200:
                    raise RuntimeError("Docker exec start failed")
                stream_data = bytearray()
                async for chunk in started.aiter_bytes():
                    if len(stream_data) + len(chunk) > max_output + 65_536:
                        raise RuntimeError("Docker exec output too large")
                    stream_data.extend(chunk)
            finally:
                await started.aclose()
            output = bytearray()
            offset = 0
            frames = 0
            while offset < len(stream_data):
                if len(stream_data) - offset < 8:
                    raise RuntimeError("Docker exec stream is truncated")
                stream_type = stream_data[offset]
                if stream_data[offset + 1:offset + 4] != b"\x00\x00\x00":
                    raise RuntimeError("Docker exec stream header is invalid")
                size = int.from_bytes(stream_data[offset + 4:offset + 8], "big")
                offset += 8
                frames += 1
                if (
                    frames > 4096 or stream_type not in {1, 2}
                    or size > max_output or offset + size > len(stream_data)
                ):
                    raise RuntimeError("Docker exec stream frame is invalid")
                if stream_type == 1:
                    output.extend(stream_data[offset:offset + size])
                    if len(output) > max_output:
                        raise RuntimeError("Docker exec stdout too large")
                offset += size
            inspected = await engine_request("GET", f"exec/{exec_id}/json")
            try:
                state = inspected.json()
            except ValueError as exc:
                raise RuntimeError("Docker exec state is invalid") from exc
            if (
                inspected.status_code != 200 or not isinstance(state, dict)
                or state.get("Running") or state.get("ExitCode") != 0
            ):
                raise RuntimeError("Browser agent operation failed")
            return bytes(output)

        async def execute_browser_relay() -> dict:
            nonlocal request_name, staged, relay_completed
            # Bind the requested container to the digest before allowing exec.
            inspected = await engine_request(
                "GET", f"containers/{quote(container_id, safe='')}/json"
            )
            try:
                container = inspected.json()
            except ValueError as exc:
                raise RuntimeError("Browser container identity is invalid") from exc
            if (
                inspected.status_code != 200
                or not _browser_container_owned_by_session(
                    container, x_shade_session_digest
                )
            ):
                raise RuntimeError("Browser container does not belong to this session")
            if payload is not None:
                request_name = "request-" + uuid.uuid4().hex + ".json"
                archive = io.BytesIO()
                info = tarfile.TarInfo(request_name)
                info.size = len(body)
                info.mode = 0o600
                info.uid = 10001
                info.gid = 10001
                with tarfile.open(fileobj=archive, mode="w", format=tarfile.USTAR_FORMAT) as bundle:
                    bundle.addfile(info, io.BytesIO(body))
                uploaded = await engine_request(
                    "PUT",
                    f"containers/{container_id}/archive?path=%2Frun%2Fshade",
                    content=archive.getvalue(),
                    headers={"Content-Type": "application/x-tar"},
                )
                if uploaded.status_code != 200:
                    raise RuntimeError("Browser request staging failed")
                staged = True
            output = await run_exec(
                ["python", "-c", _BROWSER_RELAY, method, path, request_name],
                max_output=max_response_bytes,
            )
            try:
                result = json.loads(output)
            except (ValueError, UnicodeDecodeError) as exc:
                raise RuntimeError("Browser agent returned invalid data") from exc
            if not isinstance(result, dict) or "error" in result:
                raise RuntimeError("Browser agent rejected operation")
            relay_completed = True
            return result

        try:
            return await asyncio.wait_for(
                execute_browser_relay(), timeout=max_operation_seconds
            )
        except HTTPException:
            raise
        except Exception as exc:
            raise HTTPException(502, "Browser relay operation failed") from exc
        finally:
            if staged and not relay_completed and request_name != "-":
                # Best effort: the fixed relay normally unlinks the file itself.
                try:
                    await asyncio.wait_for(
                        run_exec(
                            [
                                "python", "-c",
                                "import os; os.unlink('/run/shade/' + __import__('sys').argv[1])",
                                request_name,
                            ],
                            max_output=1024,
                        ),
                        timeout=5,
                    )
                except Exception:
                    pass
            try:
                await redis.eval(
                    _OPERATION_END, 2, controller_key + ":docker-active",
                    session_key + ":docker-active", operation_id,
                )
            except Exception:
                # The bounded Redis score is the crash-recovery fallback.
                pass

    return app


def main() -> None:
    import os
    import uvicorn
    app = create_shade_docker_gateway_app(
        os.environ["SATORI_SHADE_REDIS_URL"],
        namespace=os.getenv("SATORI_SHADE_NAMESPACE", "default"),
        socket_path=os.getenv("SATORI_SHADE_DOCKER_SOCKET", "/var/run/docker.sock"),
        api_version=os.getenv("SATORI_SHADE_DOCKER_API_VERSION", "v1.45"),
        max_operation_seconds=int(os.getenv("SATORI_SHADE_DOCKER_MAX_OPERATION_SECONDS", "120")),
        shared_secret=os.environ["SATORI_SHADE_GATEWAY_SECRET"],
        browser_image=os.environ.get("SATORI_SHADE_RUNTIME_BROWSER_IMAGE"),
        gateway_image=os.environ.get("SATORI_SHADE_RUNTIME_GATEWAY_IMAGE"),
    )
    tls_cert = os.getenv("SATORI_SHADE_GATEWAY_TLS_CERT")
    tls_key = os.getenv("SATORI_SHADE_GATEWAY_TLS_KEY")
    client_ca = os.getenv("SATORI_SHADE_GATEWAY_CLIENT_CA")
    tls_values = (tls_cert, tls_key, client_ca)
    if any(tls_values) and not all(tls_values):
        raise GatewayConfigError("gateway mTLS requires server certificate, key and client CA")
    production = os.getenv("SATORI_ENVIRONMENT", "development").lower() == "production"
    if production and not all(tls_values):
        raise GatewayConfigError("production gateway requires mutual TLS")
    if production:
        for label, image in (
            ("browser", os.getenv("SATORI_SHADE_RUNTIME_BROWSER_IMAGE")),
            ("Tor gateway", os.getenv("SATORI_SHADE_RUNTIME_GATEWAY_IMAGE")),
        ):
            if not isinstance(image, str) or not re.fullmatch(
                r"[^\s@]+@sha256:[0-9a-f]{64}", image
            ):
                raise GatewayConfigError(
                    f"production Shade {label} image must be pinned by sha256 digest"
                )
    options = {}
    if all(tls_values):
        import ssl
        options = {
            "ssl_certfile": tls_cert,
            "ssl_keyfile": tls_key,
            "ssl_ca_certs": client_ca,
            "ssl_cert_reqs": ssl.CERT_REQUIRED,
        }
    uvicorn.run(
        app,
        host=os.getenv("SATORI_SHADE_GATEWAY_HOST", "0.0.0.0"),
        port=int(os.getenv("SATORI_SHADE_GATEWAY_PORT", "8765")),
        proxy_headers=False,
        server_header=False,
        date_header=False,
        **options,
    )


if __name__ == "__main__":
    main()
