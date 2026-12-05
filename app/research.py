"""You.com search with a disk cache keyed by query hash."""
import hashlib
import json

import httpx

from app import config

SEARCH_URL = "https://ydc-index.io/v1/search"


def _cache_path(query: str):
    digest = hashlib.sha256(" ".join(query.lower().split()).encode()).hexdigest()[:32]
    return config.CACHE_DIR / f"{digest}.json"


def search(query: str) -> list[dict]:
    """Return [{url, title, text, page_age}]. In cache_only mode it never calls out."""
    path = _cache_path(query)
    if path.exists():
        return json.loads(path.read_text())["results"]
    if config.RESEARCH_MODE == "cache_only":
        return []
    response = httpx.post(
        SEARCH_URL,
        headers={"X-API-Key": config.YOU_API_KEY},
        json={"query": query, "count": 5},
        timeout=15.0,
    )
    response.raise_for_status()
    results = []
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
