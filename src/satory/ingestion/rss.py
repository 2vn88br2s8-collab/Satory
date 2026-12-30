import hashlib
import html
from datetime import UTC, datetime
from email.utils import parsedate_to_datetime
from urllib.parse import urlsplit
from xml.etree.ElementTree import Element

import httpx
from defusedxml import ElementTree
from defusedxml.common import DefusedXmlException

from satory.ingestion.article_fetcher import _PinnedHTTPTransport, resolve_public_host
from satory.ingestion.cap import parse_cap_alert
from satory.ingestion.models import FeedItem, FetchResult, SourceFetchError

_XML_LANG = "{http://www.w3.org/XML/1998/namespace}lang"


def _local_name(tag: str) -> str:
    return tag.rsplit("}", 1)[-1].lower()


def _child_text(element: Element, *names: str) -> str | None:
    wanted = {name.lower() for name in names}
    for child in element:
        if _local_name(child.tag) in wanted:
            value = "".join(child.itertext()).strip()
            if value:
                return html.unescape(value)
    return None


def _entry_link(entry: Element) -> str | None:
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


def _parse_feed(payload: bytes) -> tuple[FeedItem, ...]:
    try:
        root = ElementTree.fromstring(payload)
    except (ElementTree.ParseError, DefusedXmlException) as exc:
        raise SourceFetchError(
            "Feed response is not valid XML or contains unsafe XML constructs", retryable=False
        ) from exc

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
        metadata = {"entry_index": str(index), "feed_format": root_name}

        cap_element = next(
            (
                node for node in entry.iter()
                if _local_name(node.tag) == "alert"
                and node.tag.startswith("{")
                and node.tag[1:].split("}", 1)[0]
                == "urn:oasis:names:tc:emergency:cap:1.2"
            ),
            None,
        )
        if cap_element is not None:
            try:
                cap_metadata = parse_cap_alert(
                    ElementTree.tostring(cap_element, encoding="utf-8")
                )
            except ValueError as exc:
                raise SourceFetchError(
                    "Atom/RSS entry contains an invalid CAP 1.2 alert",
                    retryable=False,
                ) from exc
            metadata.update(cap_metadata)
            external_id = cap_metadata["cap_alert"].get("identifier") or external_id
            published = cap_metadata["cap_alert"].get("sent") or published
            title = (
                cap_metadata.get("alert_headline")
                or cap_metadata.get("event_type")
                or title
            )
            summary = (
                cap_metadata.get("alert_description")
                or summary
            )
            language = (
                cap_metadata.get("cap_info", [{}])[0].get("language")
                or language
            )
            if not link:
                link = (
                    cap_metadata.get("cap_info", [{}])[0].get("web")
                    if cap_metadata.get("cap_info")
                    else None
                )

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
