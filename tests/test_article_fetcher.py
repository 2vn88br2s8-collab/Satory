import asyncio
import ssl
from contextlib import asynccontextmanager
from datetime import UTC, datetime, timedelta

import httpx
import pytest
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from cryptography.x509.oid import NameOID

from satory.ingestion.article_fetcher import (
    ContentFetchPolicy,
    PolicyAwareArticleFetcher,
    _PinnedHTTPTransport,
    _PinnedNetworkBackend,
)


class FakeResponse:
    def __init__(self, status_code=200, headers=None, body=b""):
        self.status_code = status_code
        self.headers = headers or {}
        self._body = body
        self.is_redirect = 300 <= status_code < 400
        self.encoding = "utf-8"

    async def aiter_bytes(self):
        yield self._body


class FakeClient:
    def __init__(self, responses):
        self.responses = list(responses)
        self.urls = []

    @asynccontextmanager
    async def stream(self, method, url, follow_redirects=False, timeout=None):
        self.urls.append(url)
        yield self.responses.pop(0)


async def allow_public_test_host(*_):
    return None


def make_policy(**overrides):
    values = {
        "allow_full_text_storage": True,
        "allowed_content_hosts": ("news.example.org",),
        "robots_policy": "allow",
        "max_bytes": 100_000,
        "max_redirects": 2,
    }
    values.update(overrides)
    return ContentFetchPolicy(**values)


@pytest.mark.asyncio
async def test_denied_by_default_does_not_make_network_request():
    client = FakeClient([])
    fetcher = PolicyAwareArticleFetcher(client, resolver=allow_public_test_host)
    with pytest.raises(PermissionError):
        await fetcher.fetch(
            "https://news.example.org/story",
            make_policy(allow_full_text_storage=False),
        )
    assert client.urls == []


@pytest.mark.asyncio
async def test_redirect_to_unapproved_host_is_rejected_before_request():
    client = FakeClient(
        [
            FakeResponse(200, {"content-type": "text/plain"}, b"User-agent: *\nAllow: /"),
            FakeResponse(302, {"location": "https://evil.example/story"}),
        ]
    )
    fetcher = PolicyAwareArticleFetcher(client, resolver=allow_public_test_host)
    with pytest.raises(ValueError, match="approved HTTPS host"):
        await fetcher.fetch("https://news.example.org/story", make_policy())
    assert client.urls == ["https://news.example.org/robots.txt", "https://news.example.org/story"]


@pytest.mark.asyncio
async def test_robots_disallow_blocks_article_request():
    client = FakeClient(
        [FakeResponse(200, {"content-type": "text/plain"}, b"User-agent: *\nDisallow: /")]
    )
    fetcher = PolicyAwareArticleFetcher(client, resolver=allow_public_test_host)
    with pytest.raises(PermissionError, match="robots.txt"):
        await fetcher.fetch("https://news.example.org/story", make_policy())
    assert len(client.urls) == 1


@pytest.mark.asyncio
async def test_robots_404_is_treated_as_no_robots_file():
    client = FakeClient(
        [
            FakeResponse(404),
            FakeResponse(200, {"content-type": "text/html"}, (
                b"<html><body><article><h1>Headline</h1>"
                b"<p>This is a sufficiently long article body for extraction tests.</p>"
                b"</article></body></html>"
            )),
        ]
    )
    fetcher = PolicyAwareArticleFetcher(client, resolver=allow_public_test_host)
    article = await fetcher.fetch("https://news.example.org/story", make_policy())
    assert article.canonical_url == "https://news.example.org/story"
    assert article.sha256
    assert article.text
    assert article.raw_html.startswith(b"<html>")


@pytest.mark.asyncio
async def test_oversized_robots_response_is_rejected():
    client = FakeClient(
        [FakeResponse(200, {"content-length": "300000"}, b"")]
    )
    fetcher = PolicyAwareArticleFetcher(client, resolver=allow_public_test_host)
    with pytest.raises(ValueError, match="size limit"):
        await fetcher.fetch("https://news.example.org/story", make_policy(max_bytes=1000))


@pytest.mark.asyncio
async def test_private_dns_destination_is_rejected():
    async def resolver(*_):
        raise ValueError("Article host resolves to a non-public IP address")

    client = FakeClient([])
    fetcher = PolicyAwareArticleFetcher(client, resolver=resolver)
    with pytest.raises(ValueError, match="non-public"):
        await fetcher.fetch("https://news.example.org/story", make_policy())
    assert client.urls == []



@pytest.mark.asyncio
async def test_pinned_backend_connects_to_validated_ip_not_hostname():
    class RecordingBackend:
        def __init__(self):
            self.hosts = []

        async def connect_tcp(self, host, port, **kwargs):
            self.hosts.append((host, port))
            return "connected"

    backend = _PinnedNetworkBackend(("8.8.8.8", "1.1.1.1"))
    recorder = RecordingBackend()
    backend._backend = recorder

    result = await backend.connect_tcp("news.example.org", 443)

    assert result == "connected"
    assert recorder.hosts == [("8.8.8.8", 443)]


@pytest.mark.asyncio
async def test_pinned_backend_falls_back_only_to_other_validated_ips():
    class RecordingBackend:
        def __init__(self):
            self.hosts = []

        async def connect_tcp(self, host, port, **kwargs):
            self.hosts.append((host, port))
            if host == "8.8.8.8":
                raise OSError("unreachable")
            return "connected"

    backend = _PinnedNetworkBackend(("8.8.8.8", "1.1.1.1"))
    recorder = RecordingBackend()
    backend._backend = recorder

    result = await backend.connect_tcp("news.example.org", 443)

    assert result == "connected"
    assert recorder.hosts == [("8.8.8.8", 443), ("1.1.1.1", 443)]



@pytest.mark.asyncio
async def test_pinned_transport_uses_ip_socket_and_original_hostname_for_tls(tmp_path):
    private_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    subject = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "news.example.org")])
    now = datetime.now(UTC)
    certificate = (
        x509.CertificateBuilder()
        .subject_name(subject)
        .issuer_name(subject)
        .public_key(private_key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before((now - timedelta(minutes=1)).replace(tzinfo=None))
        .not_valid_after((now + timedelta(days=1)).replace(tzinfo=None))
        .add_extension(
            x509.SubjectAlternativeName([x509.DNSName("news.example.org")]),
            critical=False,
        )
        .sign(private_key, hashes.SHA256())
    )
    certificate_path = tmp_path / "certificate.pem"
    key_path = tmp_path / "private-key.pem"
    certificate_path.write_bytes(certificate.public_bytes(serialization.Encoding.PEM))
    key_path.write_bytes(
        private_key.private_bytes(
            serialization.Encoding.PEM,
            serialization.PrivateFormat.TraditionalOpenSSL,
            serialization.NoEncryption(),
        )
    )

    server_context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    server_context.load_cert_chain(certificate_path, key_path)
    server_names = []
    server_context.set_servername_callback(
        lambda _socket, server_name, _context: server_names.append(server_name)
    )

    async def handle_connection(reader, writer):
        await reader.readuntil(b"\r\n\r\n")
        writer.write(
            b"HTTP/1.1 200 OK\r\nContent-Length: 2\r\n"
            b"Connection: close\r\n\r\nOK"
        )
        await writer.drain()
        writer.close()
        await writer.wait_closed()

    server = await asyncio.start_server(
        handle_connection, "127.0.0.1", 0, ssl=server_context
    )
    port = server.sockets[0].getsockname()[1]
    client_context = ssl.create_default_context(cafile=str(certificate_path))
    transport = _PinnedHTTPTransport(("127.0.0.1",), ssl_context=client_context)
    targets = []
    network_backend = transport._pool._network_backend
    original_backend = network_backend._backend

    class RecordingBackend:
        async def connect_tcp(self, host, target_port, **kwargs):
            targets.append((host, target_port))
            return await original_backend.connect_tcp(host, target_port, **kwargs)

        async def connect_unix_socket(self, path, **kwargs):
            return await original_backend.connect_unix_socket(path, **kwargs)

        async def sleep(self, seconds):
            await original_backend.sleep(seconds)

    network_backend._backend = RecordingBackend()
    try:
        async with httpx.AsyncClient(transport=transport, trust_env=False) as client:
            response = await client.get(f"https://news.example.org:{port}/article")
        assert response.status_code == 200
        assert response.text == "OK"
        assert targets == [("127.0.0.1", port)]
        assert server_names == ["news.example.org"]
    finally:
        server.close()
        await server.wait_closed()
