"""You.com search with a disk cache keyed by query hash."""
import hashlib
import json

import httpx
from rapidfuzz import fuzz

from app import config

SEARCH_URL = "https://ydc-index.io/v1/search"
NEAREST_MIN = 60


def _cache_path(query: str):
    digest = hashlib.sha256(" ".join(query.lower().split()).encode()).hexdigest()[:32]
    return config.CACHE_DIR / f"{digest}.json"


def _stored() -> list[dict]:
    return [json.loads(path.read_text()) for path in sorted(config.CACHE_DIR.glob("*.json"))]


def _seeded(query: str) -> list[dict]:
    """Results that seed.py planted for a case, returned when the query names their subject."""
    q = " ".join(query.lower().split())
    return [r for d in _stored() if d.get("seeded") and d["match"] in q for r in d["results"]]


def _nearest(query: str) -> list[dict]:
    """cache_only: the model words its queries differently on each run, so fall back to the
    stored query closest to this one. It still never calls out."""
    best, best_score = [], NEAREST_MIN
    for d in _stored():
        score = fuzz.token_set_ratio(query.lower(), d["query"].lower())
        if not d.get("seeded") and score > best_score:
            best, best_score = d["results"], score
    return best


def search(query: str) -> list[dict]:
    """Return [{url, title, text, page_age}]. In cache_only mode it never calls out."""
    path = _cache_path(query)
    if path.exists():
        return json.loads(path.read_text())["results"]
    seeded = _seeded(query)
    if config.RESEARCH_MODE == "cache_only":
        return seeded or _nearest(query)
    response = httpx.post(
        SEARCH_URL,
        headers={"X-API-Key": config.YOU_API_KEY},
        json={"query": query, "count": 5},
        timeout=15.0,
    )
    response.raise_for_status()
    results = list(seeded)
    for item in response.json().get("results", {}).get("web", []):
        parts = [item.get("description") or "", *(item.get("snippets") or [])]
        results.append({
            "url": item.get("url", ""),
            "title": item.get("title", ""),
            "text": "\n".join(p for p in parts if p),
            "page_age": item.get("page_age"),
        })
    config.CACHE_DIR.mkdir(exist_ok=True)
    path.write_text(json.dumps({"query": query, "results": results}, indent=1))
    return results
