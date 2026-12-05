"""agent -> citations -> facts -> gate -> apply. Everything fails closed."""
import re
from datetime import datetime, timezone

from rapidfuzz import fuzz

from app import agent, citations, db, gate, memory, screening, sdn

TIER_OF = {"clear": "clear", "hold": "hold", "escalate": "human_gate"}
JOINT = re.compile(r"\s+and\s+|\s*&\s*|\s*[;/]\s*", re.I)
EMPTY_PROPOSAL = {"recommendation": None, "summary": "", "findings": [], "ownership_chain": []}


def case_id_of(payment: dict) -> str:
    return "C-" + str(payment["payment_id"]).split("-")[-1]


def now() -> datetime:
    return datetime.now(timezone.utc)


def audit(case_id: str, actor: str, event: str, detail: dict | None = None) -> None:
    db.audit().insert_one({"ts": now(), "case_id": case_id, "actor": actor, "event": event, "detail": detail or {}})


def source_text(finding: dict, web_sources: dict) -> str | None:
    """The stored text a quote is checked against, or None if the case never had it."""
    kind, source = finding.get("source_type"), str(finding.get("source", "")).strip()
    if kind == "web":
        hit = web_sources.get(source)  # only URLs You.com returned for this case
        return f"{hit.get('title', '')}\n{hit.get('text', '')}" if hit else None
    if kind == "sdn":
        entry = sdn.ENTRIES.get(int(source)) if source.isdigit() else None
        return sdn.render_entry(entry) if entry else None
    if kind == "party":
        party = db.parties().find_one({"party_id": source}, {"_id": 0})
        return agent.render_party(party) if party else None
    return None


def _registry(party: dict, depth: int, canon, ownership: list, owner_info: dict) -> None:
    """Declared owners from party records, followed through owner companies to depth three."""
    for o in party.get("owners") or []:
        owner = canon(o["name"])
        ownership.append({"owner": owner, "owned": canon(party["name"]), "pct": o["pct"], "stake": "exact",
                          "verified": True, "conflict": False, "source": "registry"})
        owner_info.setdefault(owner, {"dob": o.get("dob"), "nationality": o.get("nationality")})
        if o.get("kind") == "company" and depth < gate.MAX_DEPTH:
            sub = db.parties().find_one({"name": o["name"]}, {"_id": 0})
            if sub:
                _registry(sub, depth + 1, canon, ownership, owner_info)


def evaluate(payment: dict, proposal: dict, web_sources: dict) -> dict:
    """Verify the model's citations, compute the facts in code, and run the gate.

    Screening is run here on every owner in the party record and every owner the
    model names. No score or verdict from the model is used.
    """
    sdn.ensure_index()
    recipient = db.parties().find_one({"party_id": payment["recipient_party_id"]}, {"_id": 0})
    sender = db.parties().find_one({"party_id": payment["sender_party_id"]}, {"_id": 0})
    if not recipient or not sender:
        raise LookupError("sender or recipient party record is missing")

    findings = [citations.verify_finding(f, source_text(f, web_sources)) for f in proposal.get("findings") or []]
    chain = []
    for link in proposal.get("ownership_chain") or []:
        idx = link.get("finding_index")
        finding = findings[idx] if isinstance(idx, int) and 0 <= idx < len(findings) else None
        chain.append(citations.verify_ownership(link, finding))

    names: dict[str, str] = {}

    def canon(name: str) -> str:
        key = screening.normalize(name)
        if fuzz.token_sort_ratio(key, screening.normalize(recipient["name"])) >= 90:
            return recipient["name"]
        return names.setdefault(key, " ".join(str(name).split()))

    ownership: list[dict] = []
    owner_info: dict[str, dict] = {}
    _registry(recipient, 1, canon, ownership, owner_info)
    registry_pairs = {(o["owner"], o["owned"]) for o in ownership}
    for link in chain:
        owner, owned = canon(link.get("owner", "")), canon(link.get("owned", ""))
        if (owner, owned) in registry_pairs:
            continue  # the registry percentage stands
        # A joint owner such as "A and B" is also screened name by name.
        parts = [owner] + [canon(p) for p in JOINT.split(owner) if len(p.split()) > 1 and canon(p) != owner]
        ownership.append({"owner": owner, "owner_parts": parts, "owned": owned, "pct": link.get("pct"),
                          "stake": link.get("stake"), "verified": bool(link.get("verified")), "conflict": False,
                          "source": "model"})
        for part in parts:
            owner_info.setdefault(part, {"dob": None, "nationality": None})
    # Verified sources that disagree on a stake are marked, and the gate leaves them out of the sum.
    for o in ownership:
        if o["source"] == "model" and o["verified"]:
            stakes = {(x["stake"], x["pct"]) for x in ownership
                      if x["source"] == "model" and x["verified"] and (x["owner"], x["owned"]) == (o["owner"], o["owned"])}
            o["conflict"] = len(stakes) > 1

    screens = [
        {"role": "recipient", "name": recipient["name"],
         "candidates": screening.screen(recipient["name"], recipient.get("dob"), recipient.get("nationality"))},
        {"role": "sender", "name": sender["name"],
         "candidates": screening.screen(sender["name"], sender.get("dob"), sender.get("nationality"))},
    ]
    for owner, info in owner_info.items():
        screens.append({"role": "owner", "name": owner,
                        "candidates": screening.screen(owner, info.get("dob"), info.get("nationality"))})

    # Earlier held or gated cases that share the recipient or an owner (never the sender).
    links = memory.linked([recipient["name"], *owner_info], case_id_of(payment))
    gate_facts = {"recipient": recipient["name"], "recipient_kind": recipient.get("kind"), "screens": screens,
                  "ownership": ownership,
                  "citations": [{"verified": f["verified"], "reason": f["reason"]} for f in findings],
                  "linked_prior_case": bool(links), "links": links}
    decision = gate.decide(gate_facts)

    def top(screen: dict) -> dict:
        c = screen["candidates"][0] if screen["candidates"] else {}
        return {"best_match": c.get("name"), "ent_num": c.get("ent_num"), "name_score": c.get("name_score"),
                "dob_status": c.get("dob_status"), "nationality_status": c.get("nationality_status")}

    facts = {
        "recipient_screen": top(screens[0]),
        "sender_screen": top(screens[1]),
        "owner_screens": [{"owner": s["name"], **top(s)} for s in screens[2:]],
        "sanctioned_ownership_pct": gate.sanctioned_pct(gate_facts),
        "citations_total": len(findings),
        "citations_verified": sum(1 for f in findings if f["verified"]),
        "linked_cases": links,
    }
    model = {"recommendation": proposal.get("recommendation"), "summary": proposal.get("summary", ""),
             "findings": findings, "ownership_chain": chain}
    return {"model": model, "facts": facts, "gate_facts": gate_facts, "gate": decision,
            "parties": {"sender": sender["name"], "recipient": recipient["name"]},
            "memory": {"recipient": recipient, "entities": [recipient["name"], *owner_info]}}


def _drafts(case: dict) -> dict:
    tier, p, g = case["gate"]["tier"], case["payment"], case["gate"]
    if tier == "clear":
        return {"document_request": None, "escalation": None}
    verified = [f for f in case["model"]["findings"] if f.get("verified")]
    lines = [
        f"Payment {p['payment_id']}: {p['amount']} {p['currency']} from {p['sender']} to {p['recipient']}.",
        f"Status: held. Rule: {g['rule']}. {g['explanation']}",
        f"Model recommendation: {case['model']['recommendation']}. Citations verified: "
        f"{case['facts'].get('citations_verified', 0)} of {case['facts'].get('citations_total', 0)}.",
    ]
    lines += [f"- {f['claim']} \"{f['quote']}\" ({f['source_type']}: {f['source']})" for f in verified]
    request = None
    if tier == "hold":
        request = (f"To {p['recipient']}: your payment {p['payment_id']} is on hold pending review. Please send a current "
                   "shareholder register, a signed beneficial ownership declaration showing each owner's percentage, "
                   "and government identification with date of birth for each beneficial owner.")
    return {"document_request": request, "escalation": "\n".join(lines)}


def run_payment(payment: dict) -> dict:
    """Process one claimed payment end to end and store the case. Never raises."""
    case_id = case_id_of(payment)
    received_at = payment.get("created_at") or now()
    web_sources: dict = {}
    try:
        try:
            try:
                result = agent.run(payment)
            except agent.AgentError as first:
                # One retry, since a single slow model call should not hold a payment. A second failure does.
                audit(case_id, "agent", "retry", {"error": str(first)[:200]})
                print(f"[worker] {payment.get('payment_id')} agent retry after: {str(first)[:80]}", flush=True)
                result = agent.run(payment)
            proposal, web_sources = result["proposal"], result["web_sources"]
            audit(case_id, "agent", "proposed", {"recommendation": proposal.get("recommendation"),
                                                 "tool_calls": result["tool_calls"]})
            out = evaluate(payment, proposal, web_sources)
        except agent.AgentError as exc:
            out = evaluate(payment, EMPTY_PROPOSAL, {})
            out["model"]["summary"] = f"The agent did not finish: {exc}"
            out["gate"] = {"tier": "hold", "rule": "agent_error",
                           "explanation": f"The agent failed or timed out ({exc}), so the payment is held."}
    except Exception as exc:  # any other error or unknown state: hold
        out = {"model": dict(EMPTY_PROPOSAL), "facts": {}, "gate_facts": None,
               "parties": {"sender": payment.get("sender_party_id"), "recipient": payment.get("recipient_party_id")},
               "gate": {"tier": "hold", "rule": "default_hold",
                        "explanation": f"The pipeline failed ({type(exc).__name__}: {str(exc)[:160]}), so the payment is held."}}

    tier = out["gate"]["tier"]
    status = "cleared" if tier == "clear" else "held"
    recommendation = out["model"]["recommendation"]
    case = {
        "case_id": case_id,
        "status": "closed" if tier == "clear" else "open",
        "payment": {"payment_id": payment["payment_id"], "amount": payment.get("amount"),
                    "currency": payment.get("currency"), "sender": out["parties"]["sender"],
                    "recipient": out["parties"]["recipient"], "memo": payment.get("memo"), "status": status},
        "model": out["model"],
        "facts": out["facts"],
        "gate": out["gate"],
        "overruled_model": recommendation is not None and TIER_OF.get(recommendation) != tier,
        "human": None,
        "timings": {"received_at": received_at, "decided_at": now()},
        "sources": [{"url": url, "title": s.get("title"), "text": s.get("text"), "page_age": s.get("page_age")}
                    for url, s in web_sources.items()],
        "gate_facts": out["gate_facts"],
    }
    case["drafts"] = _drafts(case)
    db.cases().replace_one({"case_id": case_id}, case, upsert=True)
    db.payments().update_one({"payment_id": payment["payment_id"]}, {"$set": {"status": status}})
    audit(case_id, "gate", "decided", {"tier": tier, "rule": out["gate"]["rule"], "payment_status": status})
    case.pop("_id", None)
    if out.get("memory"):
        try:
            memory.remember(
                case_id, out["gate"], out["memory"]["recipient"], out["memory"]["entities"],
                done=lambda error: audit(case_id, "memory", "not_stored" if error else "stored",
                                         {"entities": out["memory"]["entities"]}))
        except Exception as exc:  # the decision is already stored; memory is best effort
            print(f"[memory] {case_id} not stored: {type(exc).__name__}", flush=True)
    return case
