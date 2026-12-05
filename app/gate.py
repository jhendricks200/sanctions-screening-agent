"""Tier decision from facts. Plain Python, no model calls.

The gate never reads the model's recommendation or the payment memo. Its inputs
are computed in code by the pipeline:

    facts = {
      "recipient": "<payee name>", "recipient_kind": "person|company",
      "screens":   [{"role": "recipient|sender|owner", "name": "...", "candidates": [
                      {"ent_num", "type", "name_score", "dob_status", ...}]}],
      "ownership": [{"owner", "owner_parts": [...], "owned", "pct",
                     "stake": "exact|majority|partial", "verified": bool, "conflict": bool}],
      "citations": [{"verified": bool, ...}],
      "linked_prior_case": bool,
    }

Anything it cannot read puts the payment on hold.

STRICTNESS (strict | standard | loose) moves only the uncertain zone: a close name match on an
individual with no date-of-birth match. Loose lets one with no date of birth clear when the
country clearly differs. Strict holds one whose date of birth differs when the country is the
same. Every other rule, and every fail-closed path, reads the same at all three settings.
"""
from app import config

MAX_DEPTH = 3
LEVELS = ("strict", "standard", "loose")


def _key(name) -> str:
    return " ".join(str(name).upper().split())


def _thresholds(overrides: dict) -> dict:
    t = {"possible": config.NAME_POSSIBLE, "strong": config.NAME_STRONG, "entity": config.ENTITY_STRONG}
    t.update({k: v for k, v in overrides.items() if v is not None})
    return t


def _candidates(facts: dict):
    """Yield (role, name, type, score, dob_status, nationality_status). Raises on anything malformed.
    A missing nationality status reads as unknown, which never loosens anything."""
    for s in facts["screens"]:
        for c in s["candidates"]:
            yield (s["role"], s["name"], c["type"], float(c["name_score"]), c["dob_status"],
                   c.get("nationality_status") or "unknown")


def _party_strong(ctype: str, score: float, dob: str, t: dict) -> bool:
    if ctype == "individual":
        return score >= t["possible"] and dob == "match"
    return score >= t["entity"]


def _owner_strong(ctype: str, score: float, dob: str, t: dict) -> bool:
    """Owners often come with no date of birth, so a name at NAME_STRONG also counts."""
    if _party_strong(ctype, score, dob, t):
        return True
    return ctype == "individual" and score >= t["strong"] and dob == "unknown"


def _listed_names(facts: dict, t: dict) -> set[str]:
    return {_key(name) for _, name, ctype, score, dob, _nat in _candidates(facts) if _owner_strong(ctype, score, dob, t)}


def _owner_keys(o: dict) -> list[str]:
    """The owner as written, plus each name inside a joint owner such as 'A and B'."""
    return [_key(n) for n in (o.get("owner_parts") or [o["owner"]])]


def _blocked(facts: dict, listed: set[str], company: str, depth: int, seen: frozenset) -> tuple[float, bool]:
    """(sanctioned percent, has a partial stake of unstated size) for one company."""
    total, partial = 0.0, False
    for o in facts["ownership"]:
        if _key(o["owned"]) != company or not o["verified"] or o.get("conflict"):
            continue
        owners = _owner_keys(o)
        blocked = any(owner in listed for owner in owners)
        for owner in owners:
            if not blocked and depth < MAX_DEPTH and owner not in seen:
                # An owner company blocked by this same rule counts as a blocked owner.
                blocked = _blocked(facts, listed, owner, depth + 1, seen | {owner})[0] >= 50
        if not blocked:
            continue
        if o["stake"] == "partial":
            partial = True
        elif o["stake"] == "majority":
            total += 51
        else:
            total += float(o["pct"])
    return total, partial


def _sanctioned(facts: dict, t: dict) -> tuple[float, bool]:
    recipient = _key(facts["recipient"])
    return _blocked(facts, _listed_names(facts, t), recipient, 1, frozenset({recipient}))


def sanctioned_pct(facts: dict, **overrides) -> float:
    """Verified sanctioned ownership of the recipient, for the case record."""
    return _sanctioned(facts, _thresholds(overrides))[0]


def _out(tier: str, rule: str, explanation: str) -> dict:
    return {"tier": tier, "rule": rule, "explanation": explanation}


def _decide(facts: dict, t: dict, strictness: str) -> dict:
    cands = list(_candidates(facts))
    if not isinstance(facts["screens"], list) or not any(s["role"] == "recipient" for s in facts["screens"]):
        return _out("hold", "default_hold", "The recipient was not screened, so the payment is held.")

    failed = [c for c in facts["citations"] if c["verified"] is not True]
    if failed:
        return _out("human_gate", "citation_failed",
                    f"{len(failed)} of {len(facts['citations'])} quotes were not found in their sources.")

    pct, partial = _sanctioned(facts, t)
    if pct >= 50:
        return _out("human_gate", "sanctioned_ownership_50",
                    f"Listed owners hold {pct:g} percent of {facts['recipient']}, which blocks it under the 50 Percent Rule.")

    for role, name, ctype, score, dob, _nat in cands:
        if role != "owner" and _party_strong(ctype, score, dob, t):
            return _out("human_gate", "strong_identity_match",
                        f"The {role} {name} matches a list entry (name score {score:g}, date of birth {dob}).")

    for role, name, ctype, score, dob, _nat in cands:
        if ctype == "individual" and score >= t["possible"] and dob == "near_miss":
            return _out("human_gate", "near_miss_dob",
                        f"The {role} {name} matches a listed name (score {score:g}) and the date of birth is a near miss.")

    if pct > 0 or partial:
        size = f"{pct:g} percent" if pct > 0 else "a stake stated as under 50 percent"
        return _out("hold", "sanctioned_ownership_partial",
                    f"Listed owners hold {size} of {facts['recipient']}, below the 50 percent threshold.")

    listed = _listed_names(facts, t)
    for o in facts["ownership"]:
        if any(k in listed for k in _owner_keys(o)) and (not o["verified"] or o.get("conflict")):
            why = "sources disagree on the percentage" if o.get("conflict") else "the ownership claim is unverified"
            return _out("hold", "ownership_unverified", f"{o['owner']} matches a list entry but {why}.")

    # The uncertain zone. This block and the clear rule below are the only places strictness is read.
    loosened = []
    for role, name, ctype, score, dob, nat in cands:
        if ctype == "individual" and score >= t["possible"] and dob == "unknown":
            if strictness == "loose" and nat == "mismatch":
                loosened.append(f"the {role} {name} (score {score:g})")
                continue
            return _out("hold", "identity_unresolved",
                        f"The {role} {name} matches a listed name (score {score:g}) and no date of birth is available to tell them apart.")
    if strictness == "strict":
        for role, name, ctype, score, dob, nat in cands:
            if ctype == "individual" and score >= t["possible"] and dob == "mismatch" and nat == "match":
                return _out("hold", "identity_unresolved",
                            f"The {role} {name} matches a listed name (score {score:g}) from the same country. The dates of "
                            "birth differ, and the strict setting holds it until documents confirm the identity.")

    if facts["linked_prior_case"]:
        links = "; ".join(f"{l['entity']} appears in {l['case_id']}" for l in facts.get("links") or [])
        return _out("hold", "linked_prior_case",
                    "An entity in this case appears in an earlier held or gated case" + (f": {links}." if links else "."))

    recipient = _key(facts["recipient"])
    if facts.get("recipient_kind") == "company" and not any(
            o["verified"] and not o.get("conflict") and _key(o["owned"]) == recipient for o in facts["ownership"]):
        return _out("hold", "default_hold",
                    f"No verified owner of {facts['recipient']} is on record, so its ownership could not be checked.")

    def ruled_out(ctype, dob, nat):
        if ctype != "individual":
            return False
        return dob == "mismatch" or (strictness == "loose" and dob == "unknown" and nat == "mismatch")

    if all(ruled_out(ctype, dob, nat) for _, _, ctype, score, dob, nat in cands if score >= t["possible"]):
        if loosened:
            return _out("clear", "clear",
                        f"A close name match for {'; '.join(loosened)} has no date of birth to compare, but the country "
                        "clearly differs, so the loose setting clears it. Every citation verified.")
        return _out("clear", "clear",
                    "No list candidate survives screening for the recipient, the sender or any owner, and every citation verified.")

    return _out("hold", "default_hold", "No clear rule applied, so the payment is held.")


def decide(facts: dict, name_possible=None, name_strong=None, entity_strong=None, strictness=None) -> dict:
    """Return {tier, rule, explanation, strictness}. The first rule that matches wins."""
    level = str(strictness or config.STRICTNESS).strip().lower()
    if level not in LEVELS:
        level = "strict"  # a setting the gate cannot read is taken as the most cautious one
    try:
        out = _decide(facts, _thresholds({"possible": name_possible, "strong": name_strong, "entity": entity_strong}), level)
    except Exception as exc:  # fail closed on any unreadable fact
        out = _out("hold", "default_hold", f"The gate could not read the facts ({type(exc).__name__}), so the payment is held.")
    return {**out, "explanation": f"{out['explanation']} Strictness: {level}.", "strictness": level}
