import json
from datetime import UTC, datetime
from typing import Any
from urllib.parse import urlsplit

import httpx

from satory.ingestion.article_fetcher import _PinnedHTTPTransport, resolve_public_host
from satory.ingestion.models import FeedItem, FetchResult, SourceFetchError
from satory.ingestion.rss import RSSAdapter
