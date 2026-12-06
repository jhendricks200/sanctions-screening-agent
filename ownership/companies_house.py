"""Companies House ownership crawl.

Reads a UK company and its persons with significant control (PSC), recurses
into UK corporate PSCs, and builds a Graph for tracer.trace(). The register
lists owners above 25% only, so stakes come as bands and the tracer counts the
unlisted remainder toward the high sum.
"""
import base64
import hashlib
import json
import os
import re
import time
import urllib.error
import urllib.request

from graph import Graph

BASE = "https://api.company-information.service.gov.uk"
CACHE_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "cache", "companies_house")
CACHE_MAX_AGE_S = 24 * 3600
REGISTRY_NOTE = "Registry lists owners above 25% only"

BANDS = {"25-to-50": (25, 50), "50-to-75": (50, 75), "75-to-100": (75, 100)}
_SHARES = re.compile(r"^ownership-of-shares-(25-to-50|50-to-75|75-to-100)-percent")
_UK_WORDS = ("england", "wales", "scotland", "northern ireland", "united kingdom",
             "great britain", "companies house", "uk")


def normalize_number(number):
    n = number.strip().upper().replace(" ", "")
    return n.zfill(8) if n.isdigit() else n


def make_fetch(api_key):
    token = base64.b64encode(f"{api_key}:".encode()).decode()

    def fetch(path):
        """Return (status, parsed json or None). Retries on 429."""
        for attempt in range(4):
            req = urllib.request.Request(BASE + path, headers={"Authorization": f"Basic {token}"})
            try:
                with urllib.request.urlopen(req, timeout=20) as resp:
                    return resp.status, json.loads(resp.read().decode())
            except urllib.error.HTTPError as e:
                if e.code == 429 and attempt < 3:
                    time.sleep(5 * (attempt + 1))
                    continue
                return e.code, None
        return 429, None

    return fetch


class Client:
    def __init__(self, fetch, cache_dir=CACHE_DIR, max_age=CACHE_MAX_AGE_S):
        self.fetch = fetch
        self.cache_dir = cache_dir
        self.max_age = max_age

    def _path(self, path):
        return os.path.join(self.cache_dir, hashlib.sha1(path.encode()).hexdigest() + ".json")

    def get(self, path):
        """Return (status, data). 200 and 404 responses are cached."""
        cp = self._path(path)
        try:
            if time.time() - os.path.getmtime(cp) < self.max_age:
                with open(cp, encoding="utf-8") as f:
                    c = json.load(f)
                return c["status"], c["data"]
        except (OSError, ValueError, KeyError):
            pass
        status, data = self.fetch(path)
        if status in (200, 404):
            try:
                os.makedirs(self.cache_dir, exist_ok=True)
                with open(cp, "w", encoding="utf-8") as f:
                    json.dump({"path": path, "status": status, "data": data}, f)
            except OSError:
                pass
        return status, data

    def company(self, number):
        return self.get(f"/company/{number}")

    def exemptions(self, number):
        return self.get(f"/company/{number}/exemptions")

    def psc(self, number):
        return self.get(f"/company/{number}/persons-with-significant-control")


LISTED_NOTE = "listed on a regulated market; major holders disclosed under market rules"


def is_listed(exemptions_data, today=None):
    """True if the company is currently PSC-exempt as trading on a regulated market."""
    today = today or time.strftime("%Y-%m-%d")
    for key, ex in ((exemptions_data or {}).get("exemptions") or {}).items():
        if not re.match(r"psc_exempt_as_trading_on_\w*regulated_market$", key):
            continue
        for item in ex.get("items", []):
            if item.get("exempt_from", "") <= today and (not item.get("exempt_to") or item["exempt_to"] >= today):
                return True
    return False


def share_band(natures):
    """Highest ownership-of-shares band in natures_of_control, or None."""
    found = [BANDS[m.group(1)] for n in natures or [] for m in [_SHARES.match(n)] if m]
    return max(found) if found else None


def is_uk_corporate(identification):
    ident = identification or {}
    number = (ident.get("registration_number") or "").strip()
    if not number:
        return False
    where = " ".join(str(ident.get(k) or "")
                     for k in ("legal_authority", "place_registered", "country_registered")).lower()
    return any(w in where for w in _UK_WORDS)


def _short_id(*parts):
    return hashlib.sha1("|".join(parts).encode()).hexdigest()[:10]


def build_graph(number, client, sdn=None, max_depth=10):
    """Crawl the register from `number`. Returns (Graph, root_id, meta).

    sdn: a sanctions.SdnList, or None when the list could not be loaded, in
    which case every node is marked unchecked.
    """
    number = normalize_number(number)
    nodes, edges = {}, []
    notes = []
    failed = []

    def add_node(nid, name, kind, **extra):
        if nid in nodes:
            return nodes[nid]
        node = {"id": nid, "name": name, "kind": kind, "sanctioned": False,
                "source": "Companies House", "unchecked": False, "stop_reason": ""}
        node.update(extra)
        birth_year = extra.get("birth_year")
        if sdn is None:
            node["unchecked"] = True
        else:
            hit = sdn.match(name, kind, birth_year=birth_year)
            if hit and hit["dob"] == "not_confirmed":
                node["possible_match"] = True
                node["sdn_match"] = hit
                node["source"] = f"Possible name match to OFAC SDN uid {hit['uid']}, DOB not confirmed"
            elif hit:
                node["sanctioned"] = True
                node["sdn_match"] = hit
                node["source"] = f"OFAC SDN uid {hit['uid']} (name match {hit['score']}, DOB {hit['dob']})"
        node.pop("birth_year", None)
        nodes[nid] = node
        return node

    def crawl(num, depth):
        nid = f"ch:{num}"
        if nid in nodes:
            return nid
        status, prof = client.company(num)
        if status != 200:
            reason = "not found in UK registry" if status == 404 else f"registry request failed ({status})"
            add_node(nid, num, "company", stop_reason=reason)
            if status != 404:
                failed.append(num)
            return nid
        node = add_node(nid, prof.get("company_name") or num, "company")
        if depth >= max_depth:
            node["stop_reason"] = "max_depth"
            return nid

        status, data = client.psc(num)
        if status != 200:
            node["stop_reason"] = ("no PSC data on registry" if status == 404
                                   else f"registry request failed ({status})")
            return nid
        items = [i for i in data.get("items", []) if not i.get("ceased_on") and not i.get("ceased")]
        counted = 0
        for item in items:
            band = share_band(item.get("natures_of_control"))
            if band is None:
                notes.append(f"{item.get('name', 'PSC')} of {node['name']}: control without a share band, "
                             "not counted as ownership")
                continue
            kind = item.get("kind", "")
            name = item.get("name") or "Unnamed PSC"
            if "corporate-entity" in kind or "legal-person" in kind:
                ident = item.get("identification")
                if "corporate-entity" in kind and is_uk_corporate(ident):
                    owner = crawl(normalize_number(ident["registration_number"]), depth + 1)
                else:
                    owner = f"corp:{_short_id(name, str((ident or {}).get('registration_number')))}"
                    add_node(owner, name, "company", stop_reason="outside UK registry")
            elif "super-secure" in kind:
                owner = f"p:{_short_id('super-secure', num, str(item.get('etag')))}"
                add_node(owner, "Super-secure PSC (identity withheld)", "person", unchecked=True)
            else:
                dob = item.get("date_of_birth") or {}
                owner = f"p:{_short_id(name.lower(), str(dob.get('year')), str(dob.get('month')))}"
                add_node(owner, name, "person", birth_year=dob.get("year"))
            edges.append({"owner": owner, "owned": nid, "pct_low": band[0], "pct_high": band[1],
                          "source": "Companies House PSC"})
            counted += 1
        if not counted:
            ex_status, ex = client.exemptions(num)
            if ex_status == 200 and is_listed(ex):
                node["listed"] = LISTED_NOTE
                return nid
            node["stop_reason"] = ("no PSC listed (exempt or none registered)" if not items
                                   else "no share-based PSC listed")
        return nid

    root = crawl(number, 0)
    graph = Graph.from_dict({"nodes": list(nodes.values()), "edges": edges})
    return graph, root, {"notes": sorted(set(notes)), "failed": failed}
