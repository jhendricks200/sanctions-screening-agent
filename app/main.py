"""FastAPI routes and the page. Run: uvicorn app.main:app --port 8000"""
import json
from collections import Counter
from contextlib import asynccontextmanager
from html import escape
from threading import Lock
from uuid import uuid4

import httpx
from fastapi import FastAPI, HTTPException, Request
from fastapi.encoders import jsonable_encoder
from fastapi.responses import HTMLResponse, RedirectResponse, Response
from fastapi.templating import Jinja2Templates
from pydantic import BaseModel
from pymongo import DESCENDING

from app import agent, config, db, gate, pipeline, risk, sdn

GATED = {"strong_identity_match", "sanctioned_ownership_50"}
UNCERTAIN = {"near_miss_dob", "citation_failed"}
NOTE_REQUIRED = {"release", "dispute_match"}
CASE_STATUS = {"release": "closed", "block": "closed", "file_report": "report_filed",
               "escalate": "escalated", "dispute_match": "disputed"}
PAYMENT_STATUS = {"release": "released", "block": "blocked"}
RESEND_URL = "https://api.resend.com/emails"


def allowed_actions(case: dict) -> list[str]:
    """Which human actions the rule that fired allows. Only held payments take any."""
    if case["payment"]["status"] != "held":
        return []
    rule = case["gate"]["rule"]
    if rule in GATED:  # overriding a confirmed restriction is not a single click
        actions = ["block", "file_report", "dispute_match"]
    elif rule in UNCERTAIN:
        actions = ["release", "block", "file_report"]
    else:
        actions = ["release", "block", "escalate"]  # any hold rule
    if (case.get("drafts") or {}).get("document_request"):
        actions.append("send_request")  # emails the draft; decides nothing
    return actions


@asynccontextmanager
async def lifespan(_: FastAPI):
    sdn.ensure_index()
    yield


app = FastAPI(lifespan=lifespan)
templates = Jinja2Templates(directory=str(config.ROOT / "app" / "templates"))


def _public(case: dict) -> dict:
    case.pop("_id", None)
    case.pop("gate_facts", None)
    case["allowed_actions"] = allowed_actions(case)
    return jsonable_encoder(case)


def _case(case_id: str) -> dict:
    case = db.cases().find_one({"case_id": case_id})
    if not case:
        raise HTTPException(404, "no such case")
    return case


@app.get("/", response_class=HTMLResponse)
def page(request: Request):
    level = config.STRICTNESS if config.STRICTNESS in gate.LEVELS else "strict"
    return templates.TemplateResponse(request, "index.html", {"strictness": level})


@app.get("/redesign", response_class=HTMLResponse)
def redesign_page(request: Request):
    """The redesigned dashboard, kept beside the original so the two can be compared."""
    level = config.STRICTNESS if config.STRICTNESS in gate.LEVELS else "strict"
    return templates.TemplateResponse(request, "redesign.html", {"strictness": level})


@app.get("/api/cases")
def list_cases():
    return [_public(c) for c in db.cases().find().sort("case_id", DESCENDING)]


@app.get("/api/cases/{case_id}")
def get_case(case_id: str):
    return _public(_case(case_id))


class HumanAction(BaseModel):
    action: str
    by: str
    note: str = ""


def _send_request(case: dict, payment: dict, by: str, note: str) -> dict:
    """Email the drafted document request through Resend. The payment and the case status stay as
    they are: a person still has to decide. Called only from the human route, never by the agent."""
    case_id, actor = case["case_id"], f"human:{by}"
    to = (payment.get("contact_email") or config.REQUEST_EMAIL_DEFAULT).strip()
    try:
        if not config.RESEND_API_KEY or not to:
            raise ValueError("RESEND_API_KEY or a contact email is not set")
        response = httpx.post(RESEND_URL, timeout=15.0,
                              headers={"Authorization": f"Bearer {config.RESEND_API_KEY}"},
                              json={"from": config.RESEND_FROM, "to": [to],
                                    "subject": f"Document request for payment {payment['payment_id']}",
                                    "text": case["drafts"]["document_request"]})
        if response.status_code >= 400:
            raise ValueError(f"Resend answered {response.status_code}: {response.text[:300]}")
        email_id = response.json()["id"]
    except Exception as exc:
        error = str(exc) if isinstance(exc, ValueError) else type(exc).__name__
        pipeline.audit(case_id, actor, "send_request_failed", {"to": to, "error": error, "payment_status": "held"})
        raise HTTPException(502, f"the request was not sent: {error}")
    record = {"to": to, "by": by, "at": pipeline.now(), "note": note, "email_id": email_id}
    db.cases().update_one({"case_id": case_id}, {"$push": {"requests_sent": record}})
    pipeline.audit(case_id, actor, "send_request", {"to": to, "email_id": email_id, "note": note, "payment_status": "held"})
    return _public(_case(case_id))


@app.post("/api/cases/{case_id}/human")
def human(case_id: str, body: HumanAction):
    """The only code path that sets released, blocked or a filed report, or that sends a request email."""
    case = _case(case_id)
    payment_id = case["payment"]["payment_id"]
    payment = db.payments().find_one({"payment_id": payment_id})
    if not payment or payment["status"] != "held" or case["payment"]["status"] != "held":
        raise HTTPException(409, "the payment is not held")
    if not body.by.strip():
        raise HTTPException(422, "a reviewer name is required")
    if body.action not in allowed_actions(case):
        raise HTTPException(403, f"{body.action} is not allowed when the rule is {case['gate']['rule']}")
    if body.action in NOTE_REQUIRED and not body.note.strip():
        raise HTTPException(422, f"{body.action} needs a note")
    if body.action == "send_request":
        return _send_request(case, payment, body.by.strip(), body.note.strip())

    new_status = PAYMENT_STATUS.get(body.action, "held")
    if new_status != "held":
        moved = db.payments().update_one({"payment_id": payment_id, "status": "held"}, {"$set": {"status": new_status}})
        if moved.modified_count != 1:
            raise HTTPException(409, "the payment is not held")
    record = {"action": body.action, "by": body.by.strip(), "at": pipeline.now(), "note": body.note.strip()}
    update = {"human": record, "status": CASE_STATUS[body.action], "payment.status": new_status}
    if body.action == "dispute_match":
        update["needs_second_reviewer"] = True
    if body.action == "file_report":
        update["report_filed"] = True
    db.cases().update_one({"case_id": case_id}, {"$set": update})
    pipeline.audit(case_id, f"human:{record['by']}", body.action,
                   {"note": record["note"], "payment_status": new_status, "rule": case["gate"]["rule"]})
    return _public(_case(case_id))


@app.post("/api/cases/{case_id}/simulate")
def simulate(case_id: str):
    """Demo control: re-run the gate as if the model had recommended clear. Changes no payment."""
    case = _case(case_id)
    decision = gate.decide(case.get("gate_facts"))  # the gate never reads the recommendation
    result = {
        "label": "Simulated wrong recommendation",
        "forced_recommendation": "clear",
        "gate": decision,
        "gate_overrules_model": decision["tier"] != "clear",
        "at": pipeline.now(),
    }
    db.cases().update_one({"case_id": case_id}, {"$set": {"simulation": result}})
    pipeline.audit(case_id, "simulation", "simulated_wrong_recommendation",
                   {"forced_recommendation": "clear", "tier": decision["tier"], "rule": decision["rule"]})
    return jsonable_encoder(result)


# ---------- risk appetite: a read-only what-if over the real cases ----------
# Aggressive, Balanced and Conservative are the gate's own loose, standard and strict levels.
# A rerun passes each real case's saved gate facts through gate.decide again at the chosen level and
# reports what would differ. It writes nothing: no payment, case or STRICTNESS setting changes.
RISK_LIMITS = (
    "What-if replay only. Each real case's saved gate facts are run again through the real gate at the "
    "chosen strictness (Aggressive is loose, Balanced is standard, Conservative is strict). Nothing is "
    "written: no payment, case or STRICTNESS setting changes, and no new screening or AI investigation "
    "runs. A case with no saved gate facts keeps its original decision. Runs are kept in memory and "
    "reset when the server restarts."
)
RISK_DATASETS = {"samples16": "Live queue, without the batch", "batch100": "100-payment batch, as processed"}
_risk_lock = Lock()
_risk = {"selected": None, "selected_dataset": "samples16", "last_run": None, "history": []}


class RiskChoice(BaseModel):
    profile: str | None = None
    dataset: str | None = None


def _batch_labels() -> dict:
    """Payment id to expected label for seed/batch100.json. Labels are read only to score a finished run."""
    path = config.ROOT / "seed" / "batch100.json"
    if not path.exists():
        return {}
    return {p["payment"]["payment_id"]: p.get("label") or {} for p in json.loads(path.read_text())["payments"]}


def _live_profile() -> str:
    level = config.STRICTNESS if config.STRICTNESS in gate.LEVELS else "strict"
    return next(p["id"] for p in risk.PROFILES if p["strictness"] == level)


def _risk_cases(dataset: str) -> list[dict]:
    labels = _batch_labels()
    out = []
    for c in db.cases().find({}, {"_id": 0}).sort("case_id", 1):
        pid = (c.get("payment") or {}).get("payment_id")
        if not c.get("gate") or (pid in labels) != (dataset == "batch100"):
            continue
        c["expected"] = labels.get(pid) or {}
        out.append(c)
    return out


def _risk_choice(body: RiskChoice) -> tuple[dict, str]:
    try:
        profile = risk.profile_for(body.profile)
    except ValueError as exc:
        raise HTTPException(422, str(exc))
    dataset = body.dataset or _risk["selected_dataset"]
    if dataset not in RISK_DATASETS:
        raise HTTPException(422, "Choose samples16 or batch100.")
    return profile, dataset


def _risk_snapshot() -> dict:
    counts = {d: len(_risk_cases(d)) for d in RISK_DATASETS}
    live = _live_profile()
    dataset = _risk["selected_dataset"]
    return {
        "mode": "live", "selected": _risk["selected"] or live, "applied": live,
        "profiles": list(risk.PROFILES),
        "datasets": [{"id": d, "label": label, "count": counts[d]} for d, label in RISK_DATASETS.items()],
        "selected_dataset": dataset, "applied_dataset": dataset, "sample_count": counts[dataset],
        "last_run": _risk["last_run"], "history": _risk["history"], "limitations": RISK_LIMITS,
    }


def _replay(case: dict, level: str) -> dict:
    facts = case.get("gate_facts")
    if not facts:  # nothing to replay, so the original decision stands
        return {**case["gate"], "strictness": level}
    return gate.decide(facts, strictness=level)


@app.get("/risk-appetite", response_class=HTMLResponse)
def risk_page():
    return (config.ROOT / "app" / "templates" / "risk.html").read_text(encoding="utf-8")


@app.get("/api/risk")
def risk_get():
    with _risk_lock:
        return jsonable_encoder(_risk_snapshot())


@app.get("/api/risk/runs/latest")
def risk_latest():
    return jsonable_encoder(_risk["last_run"])


@app.put("/api/risk")
def risk_put(body: RiskChoice):
    profile, dataset = _risk_choice(body)
    with _risk_lock:
        _risk["selected"], _risk["selected_dataset"] = profile["id"], dataset
        return jsonable_encoder(_risk_snapshot())


@app.post("/api/risk/rerun")
def risk_rerun(body: RiskChoice):
    profile, dataset = _risk_choice(body)
    with _risk_lock:
        cases = _risk_cases(dataset)
        if not cases:
            raise HTTPException(422, "There are no processed payments in that dataset yet.")
        tiers = ("clear", "hold", "human_gate")
        results, after_tiers = [], Counter()
        for c in cases:
            after = _replay(c, profile["strictness"])
            after_tiers[after["tier"]] += 1
            before = {k: c["gate"].get(k) for k in ("tier", "rule")}
            results.append({
                "case_id": c["case_id"], "recipient": c["payment"]["recipient"],
                "amount": c["payment"]["amount"], "currency": c["payment"]["currency"],
                "before": before, "after": after, "expected": c["expected"] or None,
                "changed": before["tier"] != after["tier"] or before["rule"] != after["rule"],
            })
        comparisons = []
        for policy in risk.PROFILES:
            got = [(c["expected"].get("tier"), _replay(c, policy["strictness"])["tier"]) for c in cases]
            totals = Counter(t for _, t in got)
            comparisons.append({
                **policy, "counts": {t: totals[t] for t in tiers},
                "unsafe_clearances": sum(e in {"hold", "human_gate"} and t == "clear" for e, t in got),
                "unnecessary_holds": sum(e == "clear" and t != "clear" for e, t in got),
                "expected_matches": sum(e == t for e, t in got) if dataset == "batch100" else None,
            })
        run = {
            "run_id": uuid4().hex, "mode": "live", "profile": profile["id"], "label": profile["label"],
            "strictness": profile["strictness"], "ran_at": pipeline.now(),
            "counts": {t: after_tiers[t] for t in tiers}, "dataset": dataset, "sample_count": len(cases),
            "comparison_baseline": "The decision the real gate recorded for each case", "source": None,
            "profile_comparison": comparisons, "changed_count": sum(r["changed"] for r in results),
            "results": results, "limitations": RISK_LIMITS,
        }
        run = jsonable_encoder(run)
        _risk["selected"], _risk["selected_dataset"], _risk["last_run"] = profile["id"], dataset, run
        _risk["history"] = ([{k: v for k, v in run.items() if k != "results"}] + _risk["history"])[:20]
        return run


# ---------- ownership tracer, served by this same app under /ownership/ ----------
_tracer = None


def _tracer_get(path: str) -> tuple[int, object, str]:
    """Run one GET through ownership/server.py's handler without its own HTTP server."""
    global _tracer
    if _tracer is None:
        import importlib.util
        spec = importlib.util.spec_from_file_location("ownership_server", config.ROOT / "ownership" / "server.py")
        _tracer = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(_tracer)
    handler = _tracer.Handler.__new__(_tracer.Handler)
    handler.path = path
    out = {}
    handler.send = lambda status, body, ctype="application/json": out.update(status=status, body=body, ctype=ctype)
    handler.do_GET()
    return out["status"], out["body"], out["ctype"]


@app.get("/ownership")
def ownership_root():
    return RedirectResponse("/ownership/")


@app.get("/ownership/{rest:path}")
def ownership(rest: str, request: Request):
    query = f"?{request.url.query}" if request.url.query else ""
    status, body, ctype = _tracer_get("/" + rest + query)
    content = body if isinstance(body, bytes) else json.dumps(body).encode()
    return Response(content, status_code=status, media_type=ctype, headers={"Cache-Control": "no-store"})


@app.get("/api/audit")
def audit_log():
    return jsonable_encoder(list(db.audit().find({}, {"_id": 0}).sort("ts", DESCENDING).limit(500)))


def _source_page(title: str, text: str) -> str:
    return f"<!doctype html><title>{escape(title)}</title><h1>{escape(title)}</h1><pre>{escape(text)}</pre>"


@app.get("/api/eval")
def eval_results():
    """The last eval run, exactly as eval/run_eval.py wrote it: a summary and one row per case."""
    path = config.ROOT / "eval" / "results.json"
    if not path.exists():
        raise HTTPException(404, "no eval results yet; run: python -m eval.run_eval --inject")
    return json.loads(path.read_text())


@app.get("/source/sdn/{ent_num}", response_class=HTMLResponse)
def source_sdn(ent_num: int):
    entry = sdn.ENTRIES.get(ent_num)
    if not entry:
        raise HTTPException(404, "no such list entry")
    return _source_page(f"OFAC SDN entry {ent_num}", sdn.render_entry(entry))


@app.get("/source/party/{party_id}", response_class=HTMLResponse)
def source_party(party_id: str):
    party = db.parties().find_one({"party_id": party_id}, {"_id": 0})
    if not party:
        raise HTTPException(404, "no such party")
    return _source_page(f"Party record {party_id}", agent.render_party(party))
