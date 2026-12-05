"""Dev-only mock of the API in app/main.py, for working on the page without MongoDB or Gemini.

Serves app/templates/index.html at / and seed/sample_cases.json, seed/sample_audit.json and
eval/results.json at the same /api routes, following main.py's rules for human actions.
State lives in memory and resets on restart. Payments appear one every two seconds, like seed/feed.py.

Usage, from the repo root:  python dev/mock_api.py . 8000"""
import json
from html import escape
import sys
import time
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

ROOT = Path(sys.argv[1])
sys.path.insert(0, str(ROOT.resolve()))
from app.freshness import assess
from app.risk import RiskReplay
PORT = int(sys.argv[2]) if len(sys.argv) > 2 else 8765
CASES = json.loads((ROOT / "seed" / "sample_cases.json").read_text(encoding="utf-8"))
AUDIT = json.loads((ROOT / "seed" / "sample_audit.json").read_text(encoding="utf-8"))
RISK = RiskReplay(CASES, AUDIT, json.loads((ROOT / "seed" / "cases.json").read_text(encoding="utf-8")),
                  batch=json.loads((ROOT / "seed" / "batch100.json").read_text(encoding="utf-8")))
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
    n = len(CASES) if RISK.applied else 3 + int((time.time() - START) / 2)
    return ordered[:n]


def synchronized(method):
    def wrapped(*args, **kwargs):
        with RISK.lock:
            return method(*args, **kwargs)
    return wrapped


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

    @synchronized
    def do_GET(self):
        p = self.path.split("?")[0]
        if p == "/risk-appetite":
            return self.send(200, (ROOT / "app" / "templates" / "risk.html").read_bytes(), "text/html; charset=utf-8")
        if p == "/api/risk":
            return self.send(200, RISK.snapshot())
        if p == "/api/risk/runs/latest":
            return self.send(200, RISK.last_run)
        if p == "/":
            html = (ROOT / "app" / "templates" / "index.html").read_text(encoding="utf-8")
            html = html.replace("{{ strictness }}", "sample results")
            html = html.replace('<button id="audit-toggle"', '<a href="/risk-appetite" style="font-weight:600">Risk appetite</a><button id="audit-toggle"')
            html = html.replace('setConn(true, "LIVE")', 'setConn(true, "DEMO CONNECTED")')
            html = html.replace("<body>", '<body data-demo="true"><aside role="status" style="padding:12px 20px;background:#fff3cd;color:#533f03;border-bottom:1px solid #d6b656"><strong>Interactive demo</strong> — test payments, not live payment decisions. Actions are simulated; no payments or emails are sent. Changes reset when the server restarts.</aside>', 1)
            return self.send(200, html.encode("utf-8"), "text/html; charset=utf-8")
        if p == "/api/healthz":
            return self.send(200, {"status": "ok", "mode": "interactive_demo", "sample_cases": len(CASES)})
        if p == "/api/ofac/status":
            status = assess()
            # Upload date confirmed by the user; not an independently verified
            # OFAC publication date or an invented precise import timestamp.
            status.update(mode="demo", reported_upload_date="2026-12-05",
                          upload_date_provenance="user_confirmed",
                          reason="Upload date confirmed by the user. Official-source verification is not recorded. Demo actions remain simulated.")
            if RISK.applied_dataset == "batch100" and RISK.last_run:
                status["batch_snapshot"] = RISK.last_run["source"]
                checked = datetime.fromisoformat(status["batch_snapshot"]["source_checked_at"])
                status["batch_snapshot_current"] = 0 <= (datetime.now(timezone.utc) - checked).total_seconds() < 24 * 3600
            return self.send(200, status)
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
        if p.startswith("/source/sdn/") and RISK.applied_dataset == "batch100" and getattr(RISK.batch_loader, "index", None):
            from app.sdn import render_entry
            ident = p.rsplit("/", 1)[-1]
            entry = RISK.batch_loader.index.ENTRIES.get(int(ident)) if ident.isdigit() else None
            if not entry:
                return self.send(404, {"detail": "no such entry in the batch snapshot"})
            text = f"<h1>OFAC snapshot entry {escape(ident)}</h1><p>Downloaded for the deterministic demo batch; not an AI investigation.</p><pre>{escape(render_entry(entry))}</pre>"
            return self.send(200, text.encode(), "text/html; charset=utf-8")
        if p.startswith("/source/"):
            return self.send(200, f"<h1>Demo source reference</h1><p>{escape(p)}</p><p>This sample reference is not a retrieved or independently verified source. Review the saved quotation in the case evidence.</p>".encode(), "text/html; charset=utf-8")
        self.send(404, {"detail": "not found"})

    def read_json(self):
        try:
            length = int(self.headers.get("Content-Length", 0))
            if not 0 < length <= 16384:
                raise ValueError("invalid request size")
            body = json.loads(self.rfile.read(length))
            if not isinstance(body, dict):
                raise ValueError("expected JSON object")
            return body
        except (ValueError, TypeError):
            raise ValueError("Expected a JSON object no larger than 16 KB.")

    @synchronized
    def do_PUT(self):
        if self.path != "/api/risk":
            return self.send(404, {"detail": "not found"})
        try:
            body = self.read_json()
            return self.send(200, RISK.save(body.get("profile"), body.get("dataset")))
        except ValueError as exc:
            return self.send(422, {"detail": str(exc)})

    @synchronized
    def do_POST(self):
        if self.path == "/api/risk/rerun":
            try:
                body = self.read_json()
                return self.send(200, RISK.rerun(body.get("profile"), body.get("dataset")))
            except ValueError as exc:
                return self.send(422, {"detail": str(exc)})
            except Exception:
                return self.send(502, {"detail": "Official OFAC download or batch screening failed. The previous queue and run were not changed. Retry when the source is available."})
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
        if parts[3] != "human":
            return self.send(404, {"detail": "no such action endpoint"})
        try:
            body = json.loads(self.rfile.read(int(self.headers.get("Content-Length", 0))) or b"{}")
            if not isinstance(body, dict):
                raise ValueError("expected an object")
        except (ValueError, json.JSONDecodeError):
            return self.send(422, {"detail": "expected a JSON object"})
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
        if action == "file_report":
            c["report_filed"] = True
        AUDIT.append({"ts": now(), "case_id": c["case_id"], "actor": f"human:{by}", "event": action,
                      "detail": {"note": note, "payment_status": c["payment"]["status"], "rule": c["gate"]["rule"]}})
        c["allowed_actions"] = allowed(c)
        self.send(200, c)


HOST = "0.0.0.0" if len(sys.argv) > 3 and sys.argv[3] == "--public" else "127.0.0.1"
print(f"Mock API on http://{HOST}:{PORT}", flush=True)
ThreadingHTTPServer((HOST, PORT), H).serve_forever()
