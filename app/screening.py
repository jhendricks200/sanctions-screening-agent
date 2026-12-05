"""Composite identity score: name, date of birth, nationality."""
import re
import unicodedata

from rapidfuzz import fuzz, process

from app import config, sdn

_RANK = {"match": 3, "near_miss": 2, "mismatch": 1}
ATLAS_LIMIT = 300
ATLAS_TIMEOUT_MS = 3000
_atlas_warned = False


def normalize(name: str) -> str:
    """Uppercase, strip punctuation, reorder 'LAST, First' to 'FIRST LAST'."""
    if not name:
        return ""
    name = unicodedata.normalize("NFKD", name).encode("ascii", "ignore").decode()
    if "," in name:
        last, first = name.split(",", 1)
        name = f"{first} {last}"
    name = name.upper().replace("'", "")
    name = re.sub(r"[^A-Z0-9 ]", " ", name)
    return " ".join(name.split())


def _one_dob(party: str, listed: str) -> str:
    if party == listed:
        return "match"
    if len(party) == 10 and len(listed) == 10:
        a, b = party.replace("-", ""), listed.replace("-", "")
        diff = [i for i in range(8) if a[i] != b[i]]
        if len(diff) == 1:
            return "near_miss"  # one digit different
        if len(diff) == 2 and a[diff[0]] == b[diff[1]] and a[diff[1]] == b[diff[0]]:
            return "near_miss"  # two digits transposed
        if a[:4] == b[:4] and a[4:6] == b[6:8] and a[6:8] == b[4:6]:
            return "near_miss"  # day and month swapped
        return "mismatch"
    # At least one side is partial (year, or year and month).
    shared = min(len(party), len(listed))
    if party[:shared] != listed[:shared]:
        return "mismatch"
    # The party gave month and year, and the list's full date falls in that month.
    if len(party) == 7 and len(listed) == 10:
        return "match"
    return "near_miss"  # year-only or month-only list entry with the same year


def dob_status(party_dob: str | None, list_dobs: list[str]) -> str:
    """match, near_miss, mismatch, or unknown when either side lacks a date."""
    if not party_dob or not list_dobs:
        return "unknown"
    return max((_one_dob(party_dob, d) for d in list_dobs), key=_RANK.get)


def nationality_status(party_nat: str | None, list_nats: list[str]) -> str:
    """A mismatch alone never clears anyone. The gate reads it only at STRICTNESS=loose, and only
    for a close name match that has no date of birth to compare."""
    if not party_nat or not list_nats:
        return "unknown"
    wanted = party_nat.strip().casefold()
    return "match" if any(wanted == n.strip().casefold() for n in list_nats) else "mismatch"


def _memory_scores(query: str, index=None) -> dict[int, float]:
    """Scan every name and alias in memory."""
    index = index if index is not None else sdn
    best: dict[int, float] = {}
    for _, score, idx in process.extract(query, index.NAMES, scorer=fuzz.token_sort_ratio, limit=None):
        ent = index.NAME_ENTS[idx]
        if score > best.get(ent, -1):
            best[ent] = score
    return best


def _atlas_scores(query: str) -> dict[int, float]:
    """Atlas Search finds the fuzzy candidates; each is then given the same 0 to 100
    token_sort_ratio as the in-memory scan, so the gate's thresholds mean the same thing."""
    from app import db

    docs = db.sdn_entries().aggregate([
        {"$search": {"index": db.SEARCH_INDEX, "text": {
            "query": query, "path": ["name", "aliases"], "fuzzy": {"maxEdits": 2, "maxExpansions": 100}}}},
        {"$limit": ATLAS_LIMIT},
        {"$project": {"_id": 0, "ent_num": 1}},
    ], maxTimeMS=ATLAS_TIMEOUT_MS)
    return {d["ent_num"]: max(fuzz.token_sort_ratio(query, n) for n in sdn.NAMES_BY_ENT[d["ent_num"]])
            for d in docs if d["ent_num"] in sdn.NAMES_BY_ENT}


def _scores(query: str) -> dict[int, float]:
    """Best name score per list entry. Atlas Search first; the in-memory scan on any error,
    and also whenever Atlas returns nothing, so an empty answer is always double-checked."""
    global _atlas_warned
    if config.SCREEN_BACKEND == "atlas":
        try:
            scores = _atlas_scores(query)
            if scores:
                return scores
        except Exception as exc:
            if not _atlas_warned:
                _atlas_warned = True
                print(f"[screening] Atlas Search unavailable ({type(exc).__name__}), using the in-memory matcher", flush=True)
    return _memory_scores(query)


def screen(name: str, dob: str | None = None, nationality: str | None = None, *, index=None) -> list[dict]:
    """Top five list candidates by name, best token_sort_ratio across the name and every alias.

    Any further candidate at or above NAME_POSSIBLE whose date of birth matches exactly is
    appended, so a common name can never push the real person out of the list.
    """
    query = normalize(name)
    source = index if index is not None else sdn
    if not query or not source.NAMES:
        return []
    scores = _memory_scores(query, index) if index is not None else _scores(query)
    ranked = sorted(scores.items(), key=lambda kv: (-kv[1], kv[0]))
    results = []
    for position, (ent, score) in enumerate(ranked):
        if position >= 5 and score < config.NAME_POSSIBLE:
            break
        e = source.ENTRIES[ent]
        status = dob_status(dob, e["dobs"])
        if position >= 5 and status != "match":
            continue
        results.append({
            "ent_num": ent,
            "name": e["name"],
            "type": e["type"],
            "program": e["program"],
            "name_score": round(score, 1),
            "dob_status": status,
            "nationality_status": nationality_status(nationality, e["nationalities"]),
        })
    return results
