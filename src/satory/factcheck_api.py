"""Read-only integration with the Google Fact Check Tools Claim Search API.

Google aggregates ClaimReview records from independent fact-check publishers. Returned
ratings are publisher-authored labels and are deliberately not converted into a Satory
truth verdict.
"""

import re
from typing import Annotated, Any

import httpx
from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy import text

from satory.auth import AuthenticatedRequest, get_request_context
from satory.core.config import get_settings

router = APIRouter(prefix="/api/v1/fact-check", tags=["fact-check"])
_GOOGLE_CLAIM_SEARCH = "https://factchecktools.googleapis.com/v1alpha1/claims:search"
_DOMAIN_PATTERN = re.compile(r"^[a-zA-Z0-9](?:[a-zA-Z0-9.-]{0,251}[a-zA-Z0-9])?$")


def _normalize_claims(payload: dict[str, Any]) -> list[dict[str, Any]]:
    results: list[dict[str, Any]] = []
    for claim in payload.get("claims", []):
        if not isinstance(claim, dict):
            continue
        reviews = claim.get("claimReview") or []
        for review in reviews:
            if not isinstance(review, dict):
                continue
            publisher = review.get("publisher") or {}
            if not isinstance(publisher, dict):
                publisher = {}
            results.append(
                {
                    "claim_text": claim.get("text"),
                    "claimant": claim.get("claimant"),
                    "claim_date": claim.get("claimDate"),
                    "review_title": review.get("title"),
                    "review_url": review.get("url"),
                    "review_date": review.get("reviewDate"),
                    "publisher_name": publisher.get("name"),
                    "publisher_site": publisher.get("site"),
                    "rating_text": (review.get("textualRating") or "").strip() or None,
                    "language_code": review.get("languageCode"),
                    "source_platform": "Google Fact Check Tools / ClaimReview",
                }
            )
    return results


async def _search_google_claims(
    *,
    api_key: str,
    query: str | None,
    publisher_site: str | None,
    language_code: str | None,
    max_age_days: int | None,
    page_size: int,
    page_token: str | None,
) -> dict[str, Any]:
    params: dict[str, str | int] = {"key": api_key, "pageSize": page_size}
    if query:
        params["query"] = query
    if publisher_site:
        params["reviewPublisherSiteFilter"] = publisher_site
    if language_code:
        params["languageCode"] = language_code
    if max_age_days is not None:
        params["maxAgeDays"] = max_age_days
    if page_token:
        params["pageToken"] = page_token
    try:
        async with httpx.AsyncClient(
            timeout=httpx.Timeout(12.0, connect=4.0), follow_redirects=False
        ) as client:
            response = await client.get(_GOOGLE_CLAIM_SEARCH, params=params)
    except httpx.TimeoutException as exc:
        raise HTTPException(
            status_code=status.HTTP_504_GATEWAY_TIMEOUT,
            detail="Fact-check provider timed out",
        ) from exc
    except httpx.HTTPError as exc:
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail="Fact-check provider is unavailable",
        ) from exc
    if response.status_code == 429:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Fact-check provider quota is temporarily exhausted",
            headers={"Retry-After": response.headers.get("Retry-After", "60")},
        )
    if response.status_code >= 500:
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail="Fact-check provider returned a server error",
        )
    if response.status_code >= 400:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Fact-check provider rejected the configured API request",
        )
    payload = response.json()
    return payload if isinstance(payload, dict) else {}


_WORD_PATTERN = re.compile(r"[\w]{3,}", re.UNICODE)


def _claim_match_score(left: str, right: str) -> float:
    """Conservative lexical similarity; never interpret similarity as truth."""
    left_normalized = " ".join(_WORD_PATTERN.findall(left.casefold()))
    right_normalized = " ".join(_WORD_PATTERN.findall(right.casefold()))
    if not left_normalized or not right_normalized:
        return 0.0
    if left_normalized == right_normalized:
        return 1.0
    left_tokens = set(left_normalized.split())
    right_tokens = set(right_normalized.split())
    intersection = len(left_tokens & right_tokens)
    if not intersection:
        return 0.0
    dice = (2 * intersection) / (len(left_tokens) + len(right_tokens))
    containment = intersection / min(len(left_tokens), len(right_tokens))
    # Containment helps when a publisher's claim is a concise subset of a
    # longer news headline, while Dice limits broad generic overlap.
    return round((0.7 * dice) + (0.3 * containment), 4)


def _match_claim_reviews(
    query: str, reviews: list[dict[str, Any]], *, minimum_score: float = 0.35
) -> list[dict[str, Any]]:
    matches = []
    for review in reviews:
        claim_text = review.get("claim_text")
        if not isinstance(claim_text, str) or not claim_text.strip():
            continue
        score = _claim_match_score(query, claim_text)
        if score < minimum_score:
            continue
        matches.append(
            {
                **review,
                "match": {
                    "score": score,
                    "method": "normalized_token_overlap_v1",
                    "threshold": minimum_score,
                    "meaning": "candidate_text_similarity_not_fact_confirmation",
                },
            }
        )
    return sorted(
        matches,
        key=lambda item: (
            item["match"]["score"],
            item.get("review_date") or "",
        ),
        reverse=True,
    )


@router.get("/sources")
def list_fact_check_sources(
    request: Annotated[AuthenticatedRequest, Depends(get_request_context)],
) -> dict[str, Any]:
    """List registered fact-check publishers and their ingestion-policy state."""
    rows = request.connection.execute(
        text(
            """
            SELECT
                s.name,
                s.status AS source_status,
                s.country_code,
                s.default_language,
                se.endpoint_url AS feed_url,
                se.is_enabled AS ingestion_enabled,
                spv.terms_url,
                spv.reviewed_at AS policy_reviewed_at,
                spv.robots_policy,
                COALESCE(
                    spv.retention_policy->>'allow_raw_feed_storage',
                    'false'
                ) = 'true' AS raw_feed_storage_allowed,
                COALESCE(
                    spv.retention_policy->>'review_note',
                    'Source policy has not been reviewed.'
                ) AS policy_note
            FROM osint.sources AS s
            LEFT JOIN osint.source_endpoints AS se ON se.source_id = s.id
            LEFT JOIN LATERAL (
                SELECT terms_url, reviewed_at, robots_policy, retention_policy
                FROM osint.source_policy_versions
                WHERE source_id = s.id AND recorded_to IS NULL
                ORDER BY valid_from DESC, recorded_from DESC
                LIMIT 1
            ) AS spv ON true
            WHERE s.source_type = 'fact_check'
            ORDER BY s.name, se.endpoint_url
            """
        )
    ).mappings().all()
    return {
        "count": len(rows),
        "items": [
            {
                "name": row["name"],
                "source_status": row["source_status"],
                "country_code": row["country_code"],
                "language": row["default_language"],
                "feed_url": row["feed_url"],
                "ingestion_enabled": row["ingestion_enabled"],
                "terms_url": row["terms_url"],
                "policy_reviewed": row["policy_reviewed_at"] is not None,
                "robots_policy": row["robots_policy"],
                "raw_feed_storage_allowed": row["raw_feed_storage_allowed"],
                "policy_note": row["policy_note"],
            }
            for row in rows
        ],
    }


@router.get("/search")
async def search_fact_checks(
    request: Annotated[AuthenticatedRequest, Depends(get_request_context)],
    q: Annotated[str | None, Query(min_length=3, max_length=300)] = None,
    publisher_site: Annotated[str | None, Query(max_length=253)] = None,
    language_code: Annotated[str | None, Query(min_length=2, max_length=35)] = None,
    max_age_days: Annotated[int | None, Query(ge=1, le=3650)] = 365,
    page_size: Annotated[int, Query(ge=1, le=50)] = 20,
    page_token: Annotated[str | None, Query(max_length=500)] = None,
) -> dict[str, Any]:
    """Search independent ClaimReview publications; does not issue a Satory verdict."""
    del request  # Authentication is required; the endpoint is read-only.
    query = q.strip() if q and q.strip() else None
    site = publisher_site.strip().lower() if publisher_site else None
    if not query and not site:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="q or publisher_site is required",
        )
    if site and not _DOMAIN_PATTERN.fullmatch(site):
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="publisher_site must be a hostname, not a URL",
        )
    language = language_code.strip() if language_code else None
    if language and not re.fullmatch(r"[A-Za-z]{2,3}(?:-[A-Za-z0-9]{2,8})*", language):
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="language_code must be a BCP-47 language tag",
        )

    settings = get_settings()
    api_key = settings.google_fact_check_api_key
    if api_key is None or not api_key.get_secret_value():
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Google Fact Check Tools API is not configured",
        )
    payload = await _search_google_claims(
        api_key=api_key.get_secret_value(),
        query=query,
        publisher_site=site,
        language_code=language,
        max_age_days=max_age_days,
        page_size=page_size,
        page_token=page_token,
    )
    items = _normalize_claims(payload)
    return {
        "provider": "Google Fact Check Tools",
        "aggregation": "ClaimReview",
        "query": query,
        "publisher_site": site,
        "count": len(items),
        "items": items,
        "next_page_token": payload.get("nextPageToken"),
        "verdict": None,
        "notice": (
            "Оценки принадлежат указанным фактчекинговым организациям. "
            "Satory не объединяет их в единый вердикт; отсутствие проверки не означает "
            "подтверждение утверждения."
        ),
    }


@router.get("/match")
async def match_claim_reviews(
    request: Annotated[AuthenticatedRequest, Depends(get_request_context)],
    q: Annotated[str, Query(min_length=8, max_length=300)],
    language_code: Annotated[str | None, Query(min_length=2, max_length=35)] = None,
    max_age_days: Annotated[int, Query(ge=1, le=3650)] = 365,
    page_size: Annotated[int, Query(ge=1, le=50)] = 20,
) -> dict[str, Any]:
    """Find candidate ClaimReview matches; lexical similarity is not verification."""
    del request
    query = q.strip()
    if len(query) < 8:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="q must contain at least 8 non-whitespace characters",
        )
    language = language_code.strip() if language_code else None
    if language and not re.fullmatch(r"[A-Za-z]{2,3}(?:-[A-Za-z0-9]{2,8})*", language):
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="language_code must be a BCP-47 language tag",
        )
    settings = get_settings()
    api_key = settings.google_fact_check_api_key
    if api_key is None or not api_key.get_secret_value():
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Google Fact Check Tools API is not configured",
        )
    payload = await _search_google_claims(
        api_key=api_key.get_secret_value(),
        query=query,
        publisher_site=None,
        language_code=language,
        max_age_days=max_age_days,
        page_size=page_size,
        page_token=None,
    )
    candidates = _match_claim_reviews(query, _normalize_claims(payload))
    return {
        "query": query,
        "count": len(candidates),
        "items": candidates,
        "next_page_token": payload.get("nextPageToken"),
        "verdict": None,
        "notice": (
            "Совпадение текста — только кандидат для проверки. Оно не подтверждает "
            "событие и не означает, что оценка издателя относится к этой новости."
        ),
    }


_RATING_TRUE = {
    "true", "correct", "accurate", "mostly true", "правда", "правдиво",
    "правдиве", "правдивий",
}
_RATING_FALSE = {
    "false", "incorrect", "fabricated", "mostly false", "pants on fire",
    "ложь", "неправда", "неправдиво", "неправдиве",
}


def _rating_direction(rating: str | None) -> str | None:
    """Classify only exact, unambiguous labels; leave nuanced ratings unknown."""
    if not rating:
        return None
    normalized = " ".join(_WORD_PATTERN.findall(rating.casefold()))
    if normalized in _RATING_TRUE:
        return "supports"
    if normalized in _RATING_FALSE:
        return "refutes"
    return None


def _claim_key(claim: str) -> str:
    return " ".join(_WORD_PATTERN.findall(claim.casefold()))


def _publisher_disagreements(reviews: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Surface opposing explicit labels on the exact same normalized claim only."""
    grouped: dict[str, list[dict[str, Any]]] = {}
    for review in reviews:
        claim = review.get("claim_text")
        direction = _rating_direction(review.get("rating_text"))
        if not isinstance(claim, str) or not direction:
            continue
        key = _claim_key(claim)
        if key:
            grouped.setdefault(key, []).append({**review, "rating_direction": direction})

    disagreements = []
    for entries in grouped.values():
        directions = {entry["rating_direction"] for entry in entries}
        publishers = {
            (entry.get("publisher_site") or entry.get("publisher_name") or "").casefold()
            for entry in entries
        }
        if directions == {"supports", "refutes"} and len(publishers) >= 2:
            disagreements.append(
                {
                    "claim_text": entries[0]["claim_text"],
                    "items": entries,
                    "meaning": "opposing_explicit_publisher_labels_not_a_satory_verdict",
                }
            )
    return disagreements


@router.get("/events/{event_id}")
async def fact_checks_for_event(
    event_id: UUID,
    request: Annotated[AuthenticatedRequest, Depends(get_request_context)],
    language_code: Annotated[str | None, Query(min_length=2, max_length=35)] = None,
    max_age_days: Annotated[int, Query(ge=1, le=3650)] = 365,
    page_size: Annotated[int, Query(ge=1, le=50)] = 30,
) -> dict[str, Any]:
    """Find external reviews for an existing event; do not persist or infer a verdict."""
    event = request.connection.execute(
        text(
            """
            SELECT e.id, ev.title, ev.description
            FROM osint.events AS e
            JOIN osint.event_versions AS ev
              ON ev.event_id = e.id AND ev.recorded_to IS NULL
            WHERE e.id = :event_id
            ORDER BY ev.recorded_from DESC
            LIMIT 1
            """
        ),
        {"event_id": event_id},
    ).mappings().first()
    if event is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Event not found")

    query = " ".join(
        part.strip() for part in (event["title"], event["description"]) if part and part.strip()
    )[:300]
    if len(query) < 8:
        return {
            "event_id": str(event_id),
            "query": query,
            "count": 0,
            "items": [],
            "disagreements": [],
            "verdict": None,
            "notice": "Недостаточно текста события для безопасного поиска.",
        }

    language = language_code.strip() if language_code else None
    if language and not re.fullmatch(r"[A-Za-z]{2,3}(?:-[A-Za-z0-9]{2,8})*", language):
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="language_code must be a BCP-47 language tag",
        )
    api_key = get_settings().google_fact_check_api_key
    if api_key is None or not api_key.get_secret_value():
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Google Fact Check Tools API is not configured",
        )
    payload = await _search_google_claims(
        api_key=api_key.get_secret_value(),
        query=query,
        publisher_site=None,
        language_code=language,
        max_age_days=max_age_days,
        page_size=page_size,
        page_token=None,
    )
    candidates = _match_claim_reviews(query, _normalize_claims(payload), minimum_score=0.35)
    disagreements = _publisher_disagreements(candidates)
    return {
        "event_id": str(event_id),
        "query": query,
        "count": len(candidates),
        "items": candidates,
        "disagreements": disagreements,
        "next_page_token": payload.get("nextPageToken"),
        "verdict": None,
        "notice": (
            "Проверки найдены по текстовому сходству с событием. Расхождение показывается "
            "только для одинакового нормализованного текста утверждения и явно "
            "противоположных оценок разных издателей. Это не вердикт Satory."
        ),
    }
