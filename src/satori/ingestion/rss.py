import hashlib
import html
from datetime import UTC, datetime
from email.utils import parsedate_to_datetime
from urllib.parse import urlsplit
from xml.etree import ElementTree

import httpx

from satory.ingestion.article_fetcher import _PinnedHTTPTransport, resolve_public_host
from satory.ingestion.cap import parse_cap_alert
from satory.ingestion.models import FeedItem, FetchResult, SourceFetchError

_XML_LANG = "{http://www.w3.org/XML/1998/namespace}lang"


def _local_name(tag: str) -> str:
    return tag.rsplit("}", 1)[-1].lower()


def _child_text(element: ElementTree.Element, *names: str) -> str | None:
    wanted = {name.lower() for name in names}
    for child in element:
        if _local_name(child.tag) in wanted:
            value = "".join(child.itertext()).strip()
            if value:
                return html.unescape(value)
    return None


def _entry_link(entry: ElementTree.Element) -> str | None:
    for child in entry:
        if _local_name(child.tag) != "link":
            continue
        href = child.attrib.get("href")
        rel = child.attrib.get("rel", "alternate")
        if href and rel in {"alternate", ""}:
            return href.strip()
        text = (child.text or "").strip()
        if text:
            return text
    return None


def _parse_datetime(value: str | None) -> datetime | None:
    if not value:
        return None
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        try:
            parsed = parsedate_to_datetime(value)
        except (TypeError, ValueError, OverflowError):
            return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=UTC)
    return parsed.astimezone(UTC)


def _embedded_cap_alert(entry: ElementTree.Element) -> dict | None:
    for node in entry.iter():
        if _local_name(node.tag) != "alert":
            continue
        serialized = ElementTree.tostring(node, encoding="utf-8")
        return parse_cap_alert(serialized)
    for node in entry:
        if _local_name(node.tag) != "content" or not (node.text or "").lstrip().startswith("<"):
            continue
        return parse_cap_alert((node.text or "").encode("utf-8"))
    return None


def _parse_feed(payload: bytes) -> tuple[FeedItem, ...]:
    try:
        root = ElementTree.fromstring(payload)
    except ElementTree.ParseError as exc:
        raise SourceFetchError("Feed response is not valid XML", retryable=False) from exc

    root_name = _local_name(root.tag)
    if root_name == "rss":
        channel = next(
            (child for child in root if _local_name(child.tag) == "channel"),
            root,
        )
        entries = [child for child in channel if _local_name(child.tag) == "item"]
        feed_language = _child_text(channel, "language")
    elif root_name == "feed":
        channel = root
        entries = [child for child in root if _local_name(child.tag) == "entry"]
        feed_language = root.attrib.get(_XML_LANG)
    else:
        raise SourceFetchError(
            f"Unsupported XML feed root element: {root_name}",
            retryable=False,
        )

    items: list[FeedItem] = []
    for index, entry in enumerate(entries):
        title = _child_text(entry, "title")
        link = _entry_link(entry)
        external_id = _child_text(entry, "guid", "id") or link
        if not external_id:
            fingerprint = ElementTree.tostring(entry, encoding="utf-8")
            external_id = hashlib.sha256(fingerprint).hexdigest()

        published = _child_text(entry, "pubDate", "published", "updated", "date")
        summary = _child_text(entry, "description", "summary", "content", "encoded")
        language = entry.attrib.get(_XML_LANG) or feed_language
        cap_alert = _embedded_cap_alert(entry)
        metadata = {"entry_index": str(index), "feed_format": root_name}
        if cap_alert is not None:
            metadata.update(cap_alert)
            metadata["provider"] = "Common Alerting Protocol"
            cap_fields = cap_alert.get("cap_alert", {})
            external_id = cap_fields.get("identifier") or external_id
            link = cap_alert.get("alert_web") or link
            title = cap_alert.get("alert_headline") or title
            summary = cap_alert.get("alert_description") or summary
            published = cap_fields.get("sent") or published
            language = cap_alert.get("alert_language") or language

        items.append(
            FeedItem(
                external_id=external_id,
                canonical_url=link,
                title=title,
                summary=summary,
                published_at=_parse_datetime(published),
                language=language,
                metadata=metadata,
            )
        )
    return tuple(items)


class RSSAdapter:
    def __init__(
        self,
        client: httpx.AsyncClient,
        *,
        user_agent: str = "Satory/0.1 (+https://github.com/2vn88br2s8-collab/Satory)",
        max_response_bytes: int = 10 * 1024 * 1024,
        pin_dns: bool = False,
        resolver=resolve_public_host,
    ) -> None:
        if max_response_bytes < 1:
            raise ValueError("Feed response byte limit must be positive")
        self._client = client
        self._user_agent = user_agent
        self._max_response_bytes = max_response_bytes
        self._pin_dns = pin_dns
        self._resolver = resolver

    async def fetch(
        self,
        url: str,
        *,
        etag: str | None = None,
        last_modified: str | None = None,
        access_method: str = "rss",
        feed_format: str = "rss",
        config: dict | None = None,
    ) -> FetchResult:
        if access_method not in {"rss", "atom"} or feed_format not in {"rss", "atom", "xml"}:
            raise SourceFetchError("RSSAdapter received an unsupported endpoint format")
        headers = {
            "Accept": "application/atom+xml, application/rss+xml, application/xml, text/xml",
            "User-Agent": self._user_agent,
        }
        if etag:
            headers["If-None-Match"] = etag
        if last_modified:
            headers["If-Modified-Since"] = last_modified

        fetched_at = datetime.now(UTC)
        request_client = self._client
        try:
            if self._pin_dns:
                parsed = urlsplit(url)
                if (
                    parsed.scheme != "https"
                    or not parsed.hostname
                    or parsed.username is not None
                    or parsed.password is not None
                    or parsed.fragment
                ):
                    raise SourceFetchError(
                        "Source endpoint must be a credential-free HTTPS URL without a fragment",
                        retryable=False,
                    )
                try:
                    port = parsed.port or 443
                    addresses = await self._resolver(parsed.hostname, port)
                except ValueError as exc:
                    raise SourceFetchError(str(exc), retryable=False) from exc
                request_client = httpx.AsyncClient(
                    transport=_PinnedHTTPTransport(addresses),
                    follow_redirects=False,
                    trust_env=False,
                    timeout=self._client.timeout,
                    headers=self._client.headers,
                )
            async with request_client.stream(
                "GET", url, headers=headers, follow_redirects=False
            ) as response:
                status = response.status_code
                response_headers = response.headers
                if 300 <= status < 400 and status != 304:
                    raise SourceFetchError(
                        "Source redirects are disabled; "
                        "register the destination as a reviewed endpoint",
                        status_code=status,
                        retryable=False,
                    )
                if status == 304:
                    return FetchResult(
                        status="not_modified",
                        http_status=304,
                        fetched_at=fetched_at,
                        items=(),
                        raw_payload=None,
                        etag=response_headers.get("ETag") or etag,
                        last_modified=response_headers.get("Last-Modified") or last_modified,
                        media_type=response_headers.get("Content-Type"),
                    )
                try:
                    response.raise_for_status()
                except httpx.HTTPStatusError as exc:
                    raise SourceFetchError(
                        f"Feed request failed with HTTP {status}",
                        status_code=status,
                        retryable=status in {408, 425, 429} or status >= 500,
                    ) from exc

                body = bytearray()
                async for chunk in response.aiter_bytes():
                    if len(body) + len(chunk) > self._max_response_bytes:
                        raise SourceFetchError(
                            f"Feed response exceeds the {self._max_response_bytes}-byte limit",
                            status_code=status,
                            retryable=False,
                        )
                    body.extend(chunk)
                raw_payload = bytes(body)
        except SourceFetchError:
            raise
        except httpx.HTTPError as exc:
            raise SourceFetchError(str(exc), retryable=True) from exc
        finally:
            if request_client is not self._client:
                await request_client.aclose()

        items = _parse_feed(raw_payload)
        return FetchResult(
            status="succeeded",
            http_status=status,
            fetched_at=fetched_at,
            items=items,
            raw_payload=raw_payload,
            etag=response_headers.get("ETag"),
            last_modified=response_headers.get("Last-Modified"),
            media_type=response_headers.get("Content-Type"),
        )
