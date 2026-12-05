"""Dev-only mock of the API in app/main.py, for working on the page without MongoDB or Gemini.

Serves app/templates/index.html at / and seed/sample_cases.json, seed/sample_audit.json and
eval/results.json at the same /api routes, following main.py's rules for human actions.
State lives in memory and resets on restart. Payments appear one every two seconds, like seed/feed.py.

Usage, from the repo root:  python dev/mock_api.py . 8000"""
import json
import sys
import time
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

ROOT = Path(sys.argv[1])
PORT = int(sys.argv[2]) if len(sys.argv) > 2 else 8765
CASES = json.loads((ROOT / "seed" / "sample_cases.json").read_text(encoding="utf-8"))
AUDIT = json.loads((ROOT / "seed" / "sample_audit.json").read_text(encoding="utf-8"))
GATED = {"strong_identity_match", "sanctioned_ownership_50"}
UNCERTAIN = {"near_miss_dob", "citation_failed"}
CASE_STATUS = {"release": "closed", "block": "closed", "file_report": "report_filed",
               "escalate": "escalated", "dispute_match": "disputed"}
PAYMENT_STATUS = {"release": "released", "block": "blocked"}
START = time.time()


def now():
    return datetime.now(timezone.utc).isoformat()


def allowed(c):
    if c["payment"]["status"] != "held":
        return []
    r = c["gate"]["rule"]
    if r in GATED:
        actions = ["block", "file_report", "dispute_match"]
    elif r in UNCERTAIN:
        actions = ["release", "block", "file_report"]
    else:
        actions = ["release", "block", "escalate"]
    if (c.get("drafts") or {}).get("document_request"):
        actions.append("send_request")  # emails the draft in main.py; recorded only here
    return actions


def visible():
    # Reveal one case every 2 seconds from oldest, so the queue fills like the live feed.
    ordered = sorted(CASES, key=lambda c: c["case_id"])
    n = 3 + int((time.time() - START) / 2)
    return ordered[:n]


class H(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def send(self, code, body, ctype="application/json"):
        data = body if isinstance(body, bytes) else json.dumps(body).encode()
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(data)

    def case(self, cid):
        return next((c for c in CASES if c["case_id"] == cid), None)

    def do_GET(self):
        p = self.path.split("?")[0]
        if p == "/":
            return self.send(200, (ROOT / "app" / "templates" / "index.html").read_bytes(), "text/html; charset=utf-8")
        if p == "/api/cases":
            out = []
            for c in sorted(visible(), key=lambda c: c["case_id"], reverse=True):
                c["allowed_actions"] = allowed(c)
                out.append(c)
            return self.send(200, out)
        if p.startswith("/api/cases/"):
            c = self.case(p.rsplit("/", 1)[1])
            return self.send(200, c) if c else self.send(404, {"detail": "no such case"})
        if p == "/api/audit":
            return self.send(200, sorted(AUDIT, key=lambda a: a["ts"], reverse=True))
        if p == "/api/eval":
            f = ROOT / "eval" / "results.json"
            return self.send(200, json.loads(f.read_text(encoding="utf-8"))) if f.exists() else self.send(404, {"detail": "no eval results yet"})
        if p.startswith("/source/"):
            return self.send(200, f"<h1>Mock source page</h1><p>{p}</p>".encode(), "text/html")
        self.send(404, {"detail": "not found"})

    def do_POST(self):
        parts = self.path.strip("/").split("/")  # api cases {id} human|simulate
        c = self.case(parts[2]) if len(parts) == 4 else None
        if not c:
            return self.send(404, {"detail": "no such case"})
        if parts[3] == "simulate":
            res = {"label": "Simulated wrong recommendation", "forced_recommendation": "clear", "gate": c["gate"],
                   "gate_overrules_model": c["gate"]["tier"] != "clear", "at": now()}
            c["simulation"] = res
            AUDIT.append({"ts": now(), "case_id": c["case_id"], "actor": "simulation", "event": "simulated_wrong_recommendation",
                          "detail": {"forced_recommendation": "clear", "tier": c["gate"]["tier"], "rule": c["gate"]["rule"]}})
            return self.send(200, res)
        body = json.loads(self.rfile.read(int(self.headers.get("Content-Length", 0))) or b"{}")
        action, by, note = body.get("action"), (body.get("by") or "").strip(), (body.get("note") or "").strip()
        if c["payment"]["status"] != "held":
            return self.send(409, {"detail": "the payment is not held"})
        if not by:
            return self.send(422, {"detail": "a reviewer name is required"})
        if action not in allowed(c):
            return self.send(403, {"detail": f"{action} is not allowed when the rule is {c['gate']['rule']}"})
        if action in {"release", "dispute_match"} and not note:
            return self.send(422, {"detail": f"{action} needs a note"})
        if action == "send_request":  # no email in the mock; record it like main.py does
            rec = {"to": "customer@example.com", "by": by, "at": now(), "note": note, "email_id": "mock"}
            c.setdefault("requests_sent", []).append(rec)
            AUDIT.append({"ts": now(), "case_id": c["case_id"], "actor": f"human:{by}", "event": "send_request",
                          "detail": {"to": rec["to"], "note": note, "payment_status": "held"}})
            c["allowed_actions"] = allowed(c)
            return self.send(200, c)
        c["payment"]["status"] = PAYMENT_STATUS.get(action, "held")
        c["human"] = {"action": action, "by": by, "at": now(), "note": note}
        c["status"] = CASE_STATUS[action]
        if action == "dispute_match":
            c["needs_second_reviewer"] = True
        AUDIT.append({"ts": now(), "case_id": c["case_id"], "actor": f"human:{by}", "event": action,
                      "detail": {"note": note, "payment_status": c["payment"]["status"], "rule": c["gate"]["rule"]}})
        c["allowed_actions"] = allowed(c)
        self.send(200, c)


HOST = "0.0.0.0" if len(sys.argv) > 3 and sys.argv[3] == "--public" else "127.0.0.1"
print(f"Mock API on http://{HOST}:{PORT}", flush=True)
ThreadingHTTPServer((HOST, PORT), H).serve_forever()
