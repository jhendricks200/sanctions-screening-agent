import json
import os
import sys
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import offshore_leaks  # noqa: E402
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


class Handler(BaseHTTPRequestHandler):
    def send(self, status, body, ctype="application/json"):
        data = body if isinstance(body, bytes) else json.dumps(body).encode()
        self.send_response(status)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(data)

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
