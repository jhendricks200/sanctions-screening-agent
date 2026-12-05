"""ICIJ Offshore Leaks reconciliation lookups.

Risk signals are informational. Nothing in tracer.py reads them, and they
never change a verdict or a stake sum.
"""
import hashlib
import json
import os
import re
import urllib.parse
import urllib.request

RECONCILE_URL = "https://offshoreleaks.icij.org/api/v1/reconcile"
NODE_URL = "https://offshoreleaks.icij.org/nodes/{}"
DEFAULT_THRESHOLD = 80
BATCH = 25
CACHE_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "cache", "offshore_leaks")


def http_fetch(queries):
    """POST a reconciliation batch. queries: {key: name}. Returns the parsed JSON."""
    payload = {k: {"query": name, "limit": 3} for k, name in queries.items()}
    body = urllib.parse.urlencode({"queries": json.dumps(payload)}).encode()
    req = urllib.request.Request(RECONCILE_URL, data=body, method="POST")
    with urllib.request.urlopen(req, timeout=15) as resp:
        return json.loads(resp.read().decode())


def _cache_path(name, cache_dir):
    key = hashlib.sha1(name.strip().lower().encode()).hexdigest()
    return os.path.join(cache_dir, key + ".json")


def _dataset(description):
    m = re.search(r"from the (.+?) data", description or "")
    return m.group(1) if m else "Offshore Leaks"


def _signals(name, results, threshold):
    out = []
    for r in results:
        score = r.get("score", 0)
        if score >= threshold:
            out.append({
                "name": name,
                "matched_entity": r.get("name", ""),
                "dataset": _dataset(r.get("description")),
                "url": NODE_URL.format(r.get("id")),
                "score": round(score, 1),
            })
    return out


def risk_signals(names, fetch=None, threshold=DEFAULT_THRESHOLD, cache_dir=CACHE_DIR):
    """Return {name: [signal, ...]} for names with matches at or above threshold.

    Never raises: a failed lookup yields no signals for the names it covered.
    """
    fetch = fetch or http_fetch
    names = sorted({n for n in names if n and n.strip()})
    raw = {}
    missing = []
    for name in names:
        path = _cache_path(name, cache_dir)
        try:
            with open(path, encoding="utf-8") as f:
                raw[name] = json.load(f)
        except (OSError, ValueError):
            missing.append(name)

    for i in range(0, len(missing), BATCH):
        chunk = missing[i:i + BATCH]
        keys = {f"q{j}": n for j, n in enumerate(chunk)}
        try:
            data = fetch(keys)
        except Exception:
            continue
        for key, name in keys.items():
            results = (data.get(key) or {}).get("result")
            if results is None:
                continue
            raw[name] = results
            try:
                os.makedirs(cache_dir, exist_ok=True)
                with open(_cache_path(name, cache_dir), "w", encoding="utf-8") as f:
                    json.dump(results, f)
            except OSError:
                pass

    out = {}
    for name, results in raw.items():
        found = _signals(name, results, threshold)
        if found:
            out[name] = found
    return out


def graph_signals(graph, node_ids, **kw):
    """Signals keyed by node id for the given nodes of a Graph."""
    by_name = risk_signals([graph.nodes[i].name for i in node_ids], **kw)
    return {i: by_name[graph.nodes[i].name] for i in node_ids if graph.nodes[i].name in by_name}
