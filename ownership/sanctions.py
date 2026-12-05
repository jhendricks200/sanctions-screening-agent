"""OFAC SDN list download and name matching (stdlib only).

A match is a name match only. It carries the score and the SDN entry so a
person can check it. If the list cannot be loaded, callers must treat every
node as "sanctions not checked", never as clean.
"""
import csv
import difflib
import io
import os
import re
import time
import urllib.request

SDN_URL = "https://www.treasury.gov/ofac/downloads/sdn.csv"
CACHE_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "cache")
MAX_AGE_S = 24 * 3600
THRESHOLD = 0.92

TITLES = {"MR", "MRS", "MS", "MISS", "MX", "DR", "SIR", "DAME", "LORD", "LADY", "PROF", "PROFESSOR",
          "REV", "HON", "MASTER", "THE"}
SUFFIXES = {"LIMITED", "LTD", "PLC", "LLC", "INC", "INCORPORATED", "CORP", "CORPORATION", "CO",
            "COMPANY", "LLP", "LP", "SA", "AG", "GMBH", "BV", "NV", "SARL", "THE", "OOO", "JSC", "OJSC"}
_AKA = re.compile(r"a\.k\.a\.\s+'([^']+)'")
_DOB = re.compile(r"DOB ([^;]*)")
_YEAR = re.compile(r"\b(1[89]\d\d|20[0-3]\d)\b")


def dob_years(remarks):
    """Birth years an SDN entry allows, from every 'DOB ...' segment in remarks.

    'DOB 1960 to 1965' allows every year in the range; 'DOB circa 1960' allows
    1958-1962. Returns a frozenset; empty means the entry has no usable DOB.
    """
    years = set()
    for seg in _DOB.findall(remarks or ""):
        ys = [int(y) for y in _YEAR.findall(seg)]
        if not ys:
            continue
        if "circa" in seg:
            for y in ys:
                years.update(range(y - 2, y + 3))
        elif " to " in seg:
            years.update(range(min(ys), max(ys) + 1))
        else:
            years.update(ys)
    return frozenset(years)


def http_download(url=SDN_URL):
    req = urllib.request.Request(url, headers={"User-Agent": "ownership-tracer"})
    with urllib.request.urlopen(req, timeout=60) as resp:
        return resp.read()


def normalize(name, kind):
    s = re.sub(r"[^A-Z0-9 ]", " ", name.upper().replace("&", " AND "))
    drop = TITLES if kind == "person" else SUFFIXES
    toks = [t for t in s.split() if t not in drop]
    return " ".join(sorted(toks))


def _sdn_person_name(raw):
    if "," in raw:
        last, _, first = raw.partition(",")
        return f"{first.strip()} {last.strip()}"
    return raw


class SdnList:
    def __init__(self, rows, fetched_at):
        self.fetched_at = fetched_at
        self.entries = {"person": [], "company": []}
        self.count = 0
        for row in rows:
            if len(row) < 4:
                continue
            uid, name, typ, programs = row[0].strip(), row[1].strip(), row[2].strip(), row[3].strip()
            remarks = row[11] if len(row) > 11 else ""
            if typ.lower() == "individual":
                kind = "person"
                names = [_sdn_person_name(name)] + [_sdn_person_name(a) for a in _AKA.findall(remarks)]
            else:
                kind = "company"
                names = [name] + _AKA.findall(remarks)
            self.count += 1
            for n in names:
                norm = normalize(n, kind)
                if len(norm) >= 5:
                    self.entries[kind].append((norm, {
                        "uid": uid, "name": name,
                        "type": typ if typ != "-0-" else "entity",
                        "programs": programs, "matched_on": n,
                        "dob_years": dob_years(remarks) if kind == "person" else frozenset()}))

    @classmethod
    def from_bytes(cls, data, fetched_at):
        text = data.decode("utf-8", errors="replace")
        return cls(csv.reader(io.StringIO(text)), fetched_at)

    def match(self, name, kind, threshold=THRESHOLD, birth_year=None):
        """Best SDN entry for name at or above threshold, or None.

        For people the birth year is compared when both sides have one: a
        different year rejects the entry. The result's "dob" is "confirmed"
        (years agree), or "not_confirmed" (one side has no birth year).
        Companies always return "n/a". Confirmed matches win over unconfirmed.
        """
        norm = normalize(name or "", kind)
        if len(norm) < 5:
            return None
        sm = difflib.SequenceMatcher(None)
        sm.set_seq2(norm)
        best = {}
        for cand, entry in self.entries[kind]:
            sm.set_seq1(cand)
            if sm.real_quick_ratio() < threshold or sm.quick_ratio() < threshold:
                continue
            score = sm.ratio()
            if score < threshold:
                continue
            if kind == "company":
                dob = "n/a"
            elif birth_year and entry["dob_years"]:
                if birth_year not in entry["dob_years"]:
                    continue
                dob = "confirmed"
            else:
                dob = "not_confirmed"
            if dob not in best or score > best[dob][0]:
                best[dob] = (score, entry)
        for dob in ("confirmed", "n/a", "not_confirmed"):
            if dob in best:
                score, entry = best[dob]
                out = {k: v for k, v in entry.items() if k != "dob_years"}
                ys = sorted(entry["dob_years"])
                span = "" if not ys else (str(ys[0]) if ys[0] == ys[-1] else f"{ys[0]}-{ys[-1]}")
                return {**out, "score": round(score, 3), "dob": dob, "sdn_birth_year": span}
        return None


def load(cache_dir=CACHE_DIR, download=None, max_age=MAX_AGE_S, now=time.time):
    """Return (SdnList or None, error string or None).

    Uses the cached file if it is fresh, otherwise downloads. If the download
    fails and an older cached copy exists, that copy is used and the error says
    so; the caller can see its age in fetched_at.
    """
    download = download or http_download
    path = os.path.join(cache_dir, "sdn.csv")
    cached = os.path.exists(path)
    if cached and now() - os.path.getmtime(path) < max_age:
        with open(path, "rb") as f:
            return SdnList.from_bytes(f.read(), os.path.getmtime(path)), None
    try:
        data = download()
        if not data or b"," not in data[:200]:
            raise ValueError("unexpected SDN download content")
        os.makedirs(cache_dir, exist_ok=True)
        with open(path, "wb") as f:
            f.write(data)
        return SdnList.from_bytes(data, os.path.getmtime(path)), None
    except Exception as exc:
        if cached:
            with open(path, "rb") as f:
                return (SdnList.from_bytes(f.read(), os.path.getmtime(path)),
                        f"download failed ({exc}); using older cached copy")
        return None, f"download failed ({exc})"
