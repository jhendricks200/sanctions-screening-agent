import json
import os
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, quote, urlparse

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import companies_house  # noqa: E402
import offshore_leaks  # noqa: E402
import sanctions  # noqa: E402
from graph import Graph  # noqa: E402
from tracer import DEFAULT_MAX_DEPTH, trace  # noqa: E402

PORT = 8001
GRAPH = Graph.load(os.path.join(HERE, "sample_graph.json"))


def subgraph(graph, company_id):
    keep = graph.ancestors(company_id)
    return {
        "nodes": [vars(n) for n in graph.nodes.values() if n.id in keep],
        "edges": [vars(e) for e in graph.edges if e.owned in keep and e.owner in keep],
    }


_sdn_lock = threading.Lock()
_sdn = {"list": None, "error": None, "tried": 0}


def get_sdn():
    """(SdnList or None, error). Retries a failed download at most once a minute."""
    import time
    with _sdn_lock:
        if _sdn["list"] is None and time.time() - _sdn["tried"] > 60:
            _sdn["tried"] = time.time()
            _sdn["list"], _sdn["error"] = sanctions.load()
        return _sdn["list"], _sdn["error"]


def live_trace(number, max_depth, client, sdn, sdn_error=None):
    from tracer import trace as run_trace
    graph, root, meta = companies_house.build_graph(number, client, sdn, max_depth)
    if graph.nodes[root].stop_reason == "not found in UK registry":
        return None
    result = run_trace(root, graph, max_depth)
    result["company_id"] = root
    result["max_depth"] = max_depth
    result["graph"] = subgraph(graph, root)
    result["live"] = True
    result["registry_note"] = companies_house.REGISTRY_NOTE
    result["notes"] = result["notes"] + meta["notes"]
    result["sanctions_list"] = (
        {"checked": True, "source": "OFAC SDN", "entries": sdn.count,
         "fetched_at": int(sdn.fetched_at), "warning": sdn_error}
        if sdn else {"checked": False, "error": sdn_error or "list unavailable"})
    return result


class Handler(BaseHTTPRequestHandler):
    def send(self, status, body, ctype="application/json"):
        data = body if isinstance(body, bytes) else json.dumps(body).encode()
        self.send_response(status)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("Access-Control-Allow-Origin", "*")  # read-only API; lets the static Pages demo call it
        self.end_headers()
        self.wfile.write(data)

    def do_OPTIONS(self):
        self.send_response(204)
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Methods", "GET")
        self.end_headers()

    def do_GET(self):
        url = urlparse(self.path)
        path = url.path
        if path in ("/", "/index.html"):
            with open(os.path.join(HERE, "index.html"), "rb") as f:
                return self.send(200, f.read(), "text/html; charset=utf-8")
        if path == "/api/companies":
            return self.send(200, [
                {"id": n.id, "name": n.name, "note": n.note} for n in GRAPH.companies()
            ])
        if path == "/api/search":
            key = os.environ.get("COMPANIES_HOUSE_API_KEY")
            if not key:
                return self.send(503, {"error": "COMPANIES_HOUSE_API_KEY is not set on the server"})
            q = parse_qs(url.query).get("q", [""])[0].strip()[:100]
            if len(q) < 2:
                return self.send(400, {"error": "query too short"})
            client = companies_house.Client(companies_house.make_fetch(key))
            status, data = client.get("/search/companies?items_per_page=8&q=" + quote(q))
            if status != 200:
                return self.send(502, {"error": "registry search failed"})
            return self.send(200, [
                {"number": i.get("company_number"), "name": i.get("title"),
                 "status": i.get("company_status"), "address": i.get("address_snippet")}
                for i in (data or {}).get("items", []) if i.get("company_number")])
        if path.startswith("/api/risk/live/"):
            key = os.environ.get("COMPANIES_HOUSE_API_KEY")
            number = path[len("/api/risk/live/"):]
            if not key or not number.isalnum() or len(number) > 12:
                return self.send(400, {"error": "invalid request"})
            sdn, sdn_error = get_sdn()
            client = companies_house.Client(companies_house.make_fetch(key))
            result = live_trace(number, DEFAULT_MAX_DEPTH, client, sdn, sdn_error)
            if result is None:
                return self.send(404, {"error": "company not found in UK registry"})
            nodes = result["graph"]["nodes"]
            by_name = offshore_leaks.risk_signals([n["name"] for n in nodes])
            return self.send(200, {"signals": {n["id"]: by_name[n["name"]] for n in nodes if n["name"] in by_name}})
        if path.startswith("/api/trace/live/"):
            key = os.environ.get("COMPANIES_HOUSE_API_KEY")
            if not key:
                return self.send(503, {"error": "COMPANIES_HOUSE_API_KEY is not set on the server"})
            number = path[len("/api/trace/live/"):]
            if not number.replace(" ", "").isalnum() or len(number) > 12:
                return self.send(400, {"error": "invalid company number"})
            raw = parse_qs(url.query).get("max_depth", [str(DEFAULT_MAX_DEPTH)])[0]
            try:
                max_depth = int(raw)
                if max_depth < 0:
                    raise ValueError
            except ValueError:
                return self.send(400, {"error": "max_depth must be a non-negative integer"})
            sdn, sdn_error = get_sdn()
            client = companies_house.Client(companies_house.make_fetch(key))
            result = live_trace(number, max_depth, client, sdn, sdn_error)
            if result is None:
                return self.send(404, {"error": "company not found in UK registry"})
            return self.send(200, result)
        if path.startswith("/api/trace/"):
            company_id = path[len("/api/trace/"):]
            if company_id not in GRAPH.nodes:
                return self.send(404, {"error": "unknown company"})
            raw = parse_qs(url.query).get("max_depth", [str(DEFAULT_MAX_DEPTH)])[0]
            try:
                max_depth = int(raw)
                if max_depth < 0:
                    raise ValueError
            except ValueError:
                return self.send(400, {"error": "max_depth must be a non-negative integer"})
            result = trace(company_id, GRAPH, max_depth)
            result["company_id"] = company_id
            result["max_depth"] = max_depth
            result["graph"] = subgraph(GRAPH, company_id)
            return self.send(200, result)
        if path.startswith("/api/risk/"):
            company_id = path[len("/api/risk/"):]
            if company_id not in GRAPH.nodes:
                return self.send(404, {"error": "unknown company"})
            ids = sorted(GRAPH.ancestors(company_id))
            return self.send(200, {"signals": offshore_leaks.graph_signals(GRAPH, ids)})
        self.send(404, {"error": "not found"})

    def log_message(self, fmt, *args):
        sys.stderr.write("%s %s\n" % (self.address_string(), fmt % args))


def make_server(port=PORT, host="0.0.0.0"):
    return ThreadingHTTPServer((host, port), Handler)


if __name__ == "__main__":
    make_server().serve_forever()
