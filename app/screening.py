"""Composite identity score: name, date of birth, nationality."""
import re
import unicodedata

from rapidfuzz import fuzz, process

from app import sdn

_RANK = {"match": 3, "near_miss": 2, "mismatch": 1}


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
    """A mismatch alone never clears anyone; the gate does not use it to clear."""
    if not party_nat or not list_nats:
        return "unknown"
    wanted = party_nat.strip().casefold()
    return "match" if any(wanted == n.strip().casefold() for n in list_nats) else "mismatch"


def screen(name: str, dob: str | None = None, nationality: str | None = None) -> list[dict]:
    """Top five list candidates. Best token_sort_ratio across the name and every alias."""
    query = normalize(name)
    if not query or not sdn.NAMES:
        return []
    hits = process.extract(query, sdn.NAMES, scorer=fuzz.token_sort_ratio, limit=50)
    best: dict[int, float] = {}
    for _, score, idx in hits:
        ent = sdn.NAME_ENTS[idx]
        if score > best.get(ent, -1):
            best[ent] = score
    results = []
    for ent, score in sorted(best.items(), key=lambda kv: -kv[1])[:5]:
        e = sdn.ENTRIES[ent]
        results.append({
            "ent_num": ent,
            "name": e["name"],
            "type": e["type"],
            "program": e["program"],
            "name_score": round(score, 1),
            "dob_status": dob_status(dob, e["dobs"]),
            "nationality_status": nationality_status(nationality, e["nationalities"]),
        })
    return results
