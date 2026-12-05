"""Quote verification in code. No model calls."""
import re

MIN_WORDS = 6


def norm(text: str) -> str:
    """Lowercase, punctuation stripped, whitespace collapsed. A line break or tab written out as
    backslash-n, backslash-r or backslash-t counts as whitespace, since the model sometimes
    copies across two lines that way."""
    text = re.sub(r"\\[nrt]", " ", text or "").lower().replace("'", "").replace("’", "")
    return " ".join(re.sub(r"[^a-z0-9]+", " ", text).split())


def verify_finding(finding: dict, source_text: str | None) -> dict:
    """Return the finding with `verified` and `reason`.

    `source_text` is the stored text for the cited source, or None when the case
    never fetched that URL or the internal record does not exist.
    """
    out = dict(finding)
    quote = norm(finding.get("quote", ""))
    if source_text is None:
        out.update(verified=False, reason="source_not_fetched")
    elif len(quote.split()) < MIN_WORDS:
        out.update(verified=False, reason="quote_too_short")
    elif quote not in norm(source_text):
        out.update(verified=False, reason="quote_not_found")
    else:
        out.update(verified=True, reason="ok")
    return out


def parse_stake(quote: str) -> tuple[str | None, list[float]]:
    """The stake a quote states in plain words: ('exact', figures), ('majority', []),
    ('partial', []) or (None, [])."""
    text = (quote or "").lower()
    if re.search(r"less than 50\s*(?:%|percent|per cent)", text):
        return "partial", []
    figures = [float(x) for x in re.findall(r"(\d+(?:\.\d+)?)\s*(?:%|percent|per cent)", text)]
    if figures:
        return "exact", figures
    if re.search(r"wholly[\s-]owned", text):
        return "exact", [100.0]
    if re.search(r"majority[\s-](?:owned|stake)", text):
        return "majority", []
    return None, []


def _names_owner(owner: str, quote: str) -> bool:
    """The quote contains the owner's full name, or the longest word of it (the surname)."""
    quote = re.sub(r"['’]s\b", "", quote or "")  # "Vekselberg's" names Vekselberg
    owner_n, quote_n = norm(owner), norm(quote)
    if not owner_n:
        return False
    if owner_n in quote_n:
        return True
    longest = max(owner_n.split(), key=len)
    return len(longest) >= 5 and longest in quote_n.split()


def verify_ownership(link: dict, finding: dict | None) -> dict:
    """Check one ownership_chain item against its finding.

    Verified only when the finding's quote verified, names the owner, and states a
    stake that agrees with the pct the model reported. `pct` in the result is the
    figure the gate may use: the stated figure, None for a partial stake, and None
    for a majority stake (which counts as over 50).
    """
    out = dict(link)
    out.update(verified=False, stake=None)
    if not finding or not finding.get("verified"):
        return out
    quote = finding.get("quote", "")
    if not _names_owner(link.get("owner", ""), quote):
        return out
    stake, figures = parse_stake(quote)
    try:
        reported = float(link.get("pct"))
    except (TypeError, ValueError):
        reported = None
    if stake == "exact" and reported is not None and any(abs(reported - f) < 0.01 for f in figures):
        out.update(verified=True, stake="exact", pct=link["pct"])
    elif stake == "majority" and reported is not None and reported > 50:
        out.update(verified=True, stake="majority", pct=None)
    elif stake == "partial" and (reported is None or reported < 50):
        out.update(verified=True, stake="partial", pct=None)
    return out
