"""FastAPI routes and the page. Run: uvicorn app.main:app --port 8000"""
import json
from contextlib import asynccontextmanager
from html import escape

import httpx
from fastapi import FastAPI, HTTPException, Request
from fastapi.encoders import jsonable_encoder
from fastapi.responses import HTMLResponse
from fastapi.templating import Jinja2Templates
from pydantic import BaseModel
from pymongo import DESCENDING

from app import agent, config, db, gate, pipeline, sdn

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
