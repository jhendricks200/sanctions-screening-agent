"""Risk-appetite replay for the isolated, in-memory demo, not the live pipeline."""
from collections import Counter
from copy import deepcopy
from datetime import datetime, timezone
from threading import RLock
from uuid import uuid4

from app import gate

PROFILES = (
    {"id": "aggressive", "label": "Aggressive", "strictness": "loose",
     "description": "Fewer uncertainty holds. A missing birth date can be resolved by a clear nationality mismatch."},
    {"id": "balanced", "label": "Balanced", "strictness": "standard",
     "description": "Default policy. Hold close identities with missing birth dates; a definite birth-date mismatch can rule out a candidate."},
    {"id": "conservative", "label": "Conservative", "strictness": "strict",
     "description": "More uncertainty holds. A close name with matching nationality remains held even when birth dates differ."},
)
PROFILE_BY_ID = {p["id"]: p for p in PROFILES}
LIMITATIONS = (
    "Rules-engine replay of exported top-match facts and saved ownership/citation evidence only. "
    "Full original candidate sets and entry types are unavailable; replay infers entry type from the exported OFAC name format. "
    "No new AI investigation, OFAC lookup, or citation verification is performed. "
    "Existing non-appetite restrictions are retained when abbreviated evidence cannot reproduce them. "
    "Sample outcomes may be identical across profiles. Demo settings and runs reset on server restart."
)
# These are independent of risk appetite and must not disappear merely because
# the public export omits some of the evidence used in the original run.
FIXED_RULES = {
    "citation_failed", "sanctioned_ownership_50", "strong_identity_match",
    "near_miss_dob", "sanctioned_ownership_partial", "ownership_unverified",
    "linked_prior_case", "ofac_data_unverified", "agent_error", "default_hold",
}


def now():
    return datetime.now(timezone.utc).isoformat()


def profile_for(value):
    if not isinstance(value, str) or value not in PROFILE_BY_ID:
        raise ValueError("Choose aggressive, balanced, or conservative.")
    return PROFILE_BY_ID[value]


def exported_facts(case, seed):
    """Reconstruct explicitly limited inputs, never fabricate missing DOBs."""
    data = case["facts"]
    payment = case["payment"]
    recipients = seed.get("cases", []) + seed.get("extra_cases", [])
    item = next((x for x in recipients if x["payment"]["payment_id"] == payment["payment_id"]), None)
    if not item:
        raise ValueError("Sample party record is missing")
    recipient = item["recipient"]
    screens = []

    def screen(role, name, exported):
        if not isinstance(exported, dict) or exported.get("name_score") is None:
            raise ValueError("Sample screening facts are incomplete")
        # Entry types are absent from the export. These snapshots use OFAC's
        # LAST, First convention for individuals; disclose the reconstruction.
        listed_name = exported.get("best_match") or ""
        screens.append({"role": role, "name": name, "candidates": [{
            "name_score": exported["name_score"],
            "type": exported.get("type") or ("individual" if "," in listed_name else "entity"),
            "dob_status": exported.get("dob_status") or "unknown",
            "nationality_status": exported.get("nationality_status") or "unknown",
        }]})

    screen("recipient", payment["recipient"], data.get("recipient_screen"))
    screen("sender", payment["sender"], data.get("sender_screen"))
    for owner in data.get("owner_screens", []):
        screen("owner", owner["owner"], owner)
    ownership = [
        {"owner": o["name"], "owned": recipient["name"], "pct": o["pct"],
         "stake": "exact", "verified": True, "conflict": False}
        for o in recipient.get("owners", [])
    ]
    pairs = {(o["owner"], o["owned"]) for o in ownership}
    for link in case["model"].get("ownership_chain", []):
        if (link.get("owner"), link.get("owned")) not in pairs:
            ownership.append({
                "owner": link["owner"], "owned": link["owned"], "pct": link.get("pct"),
                "stake": link.get("stake"), "verified": link.get("verified") is True,
                "conflict": link.get("conflict") is True,
            })
    findings = case["model"].get("findings")
    if not findings or any("verified" not in f for f in findings):
        raise ValueError("Saved citation verification facts are missing")
    return {
        "recipient": recipient["name"], "recipient_kind": recipient["kind"],
        "screens": screens, "ownership": ownership,
        "citations": [{"verified": f["verified"] is True} for f in findings],
        "linked_prior_case": bool(data.get("linked_cases")),
        "links": data.get("linked_cases", []),
    }


def replay_case(original, seed, profile):
    retained = False
    try:
        facts = original.get("gate_facts") or exported_facts(original, seed)
        decision = gate.decide(facts, strictness=profile["strictness"])
        baseline = original["gate"]
        severity = {"clear": 0, "hold": 1, "human_gate": 2}
        if not original.get("gate_facts") and baseline["rule"] in FIXED_RULES and severity[decision["tier"]] < severity[baseline["tier"]]:
            retained = True
            decision = {**baseline, "strictness": profile["strictness"],
                        "explanation": baseline["explanation"] + " Original restriction retained: the abbreviated sample export cannot reproduce every original fact."}
    except (KeyError, TypeError, ValueError):
        # Missing evidence must not produce a new clear outcome.
        decision = {"tier": "hold", "rule": "sample_evidence_incomplete",
                    "strictness": profile["strictness"],
                    "explanation": "Saved sample evidence is incomplete; hold pending a complete re-screen."}
        if original.get("gate", {}).get("tier") == "human_gate":
            decision = {**original["gate"], "strictness": profile["strictness"]}
            retained = True
    case = deepcopy(original)
    case["gate"] = decision
    case["human"] = None
    for key in ("simulation", "report_filed", "needs_second_reviewer", "requests_sent"):
        case.pop(key, None)
    case["payment"]["status"] = "cleared" if decision["tier"] == "clear" else "held"
    case["status"] = "closed" if decision["tier"] == "clear" else "open"
    recommendation = case["model"].get("recommendation")
    case["overruled_model"] = recommendation is not None and {"clear": "clear", "hold": "hold", "escalate": "human_gate"}.get(recommendation) != decision["tier"]
    case["risk_replay"] = {
        "profile": profile["id"], "label": profile["label"], "strictness": profile["strictness"],
        "evidence": "batch_fixture" if original.get("fixture_ownership") else "exported_summary",
        "original_restriction_retained": retained,
    }
    case["drafts"] = {
        "document_request": "Please provide current ownership records and government identification with date of birth." if decision["tier"] == "hold" else None,
        "escalation": f"Sample rules replay: {decision['explanation']}" if decision["tier"] != "clear" else None,
    }
    return case


class RiskReplay:
    def __init__(self, cases, audit, seed, batch=None, batch_loader=None):
        self.lock = RLock()
        self.cases, self.audit, self.seed = cases, audit, deepcopy(seed)
        self.baseline = deepcopy(cases)
        self.batch = deepcopy(batch)
        self.batch_loader = batch_loader
        self.selected_dataset = "samples16"
        self.applied_dataset = None
        self.selected = "balanced"
        self.applied = None
        self.history = []
        self.last_run = None

    def snapshot(self):
        with self.lock:
            datasets = [{"id": "samples16", "label": "Original sample cases", "count": len(self.baseline)}]
            if self.batch is not None:
                datasets.append({"id": "batch100", "label": "100-payment batch", "count": len(self.batch["payments"])})
            return deepcopy({
                "mode": "demo", "selected": self.selected, "applied": self.applied,
                "profiles": list(PROFILES), "datasets": datasets,
                "selected_dataset": self.selected_dataset, "applied_dataset": self.applied_dataset,
                "sample_count": next(d["count"] for d in datasets if d["id"] == self.selected_dataset),
                "last_run": self.last_run, "history": self.history, "limitations": self.limitations(self.selected_dataset),
            })

    def dataset_for(self, dataset):
        dataset = dataset if dataset is not None else self.selected_dataset
        if not isinstance(dataset, str) or dataset not in {"samples16", "batch100"} or (dataset == "batch100" and self.batch is None):
            raise ValueError("Choose samples16 or batch100.")
        return dataset

    def limitations(self, dataset):
        if dataset == "batch100":
            from app.batch_risk import LIMITATIONS as BATCH_LIMITATIONS
            return BATCH_LIMITATIONS
        return LIMITATIONS

    def save(self, value, dataset=None):
        profile_for(value)
        with self.lock:
            dataset = self.dataset_for(dataset)
            self.selected = value
            self.selected_dataset = dataset
            self.audit.append({"ts": now(), "case_id": "risk-policy", "actor": "demo",
                               "event": "risk_appetite_selected", "detail": {"profile": value, "dataset": dataset}})
            return self.snapshot()

    def rerun(self, value, dataset=None):
        profile = profile_for(value)
        with self.lock:
            dataset = self.dataset_for(dataset)
            baseline = self.baseline
            if dataset == "batch100":
                if self.batch_loader is None:
                    from app.batch_risk import BatchScreen
                    self.batch_loader = BatchScreen(self.batch, self.seed)
                baseline = self.batch_loader.load()
            cases = [replay_case(c, self.seed, profile) for c in baseline]
            run_id, at = uuid4().hex, now()
            results = []
            for before, after in zip(baseline, cases):
                after["risk_replay"].update(run_id=run_id, ran_at=at)
                results.append({
                    "case_id": after["case_id"], "recipient": after["payment"]["recipient"],
                    "amount": after["payment"]["amount"], "currency": after["payment"]["currency"],
                    "before": {k: before["gate"][k] for k in ("tier", "rule")},
                    "after": deepcopy(after["gate"]),
                    "changed": before["gate"]["tier"] != after["gate"]["tier"] or before["gate"]["rule"] != after["gate"]["rule"],
                    "expected": deepcopy(before.get("expected")),
                })
            counts = Counter(c["gate"]["tier"] for c in cases)
            comparisons = []
            for policy in PROFILES:
                compared = [replay_case(c, self.seed, policy) for c in baseline]
                totals = Counter(c["gate"]["tier"] for c in compared)
                comparisons.append({
                    **policy, "counts": {t: totals[t] for t in ("clear", "hold", "human_gate")},
                    "unsafe_clearances": sum(c.get("expected", {}).get("tier") in {"hold", "human_gate"} and c["gate"]["tier"] == "clear" for c in compared),
                    "unnecessary_holds": sum(c.get("expected", {}).get("tier") == "clear" and c["gate"]["tier"] != "clear" for c in compared),
                    "expected_matches": sum(c.get("expected", {}).get("tier") == c["gate"]["tier"] for c in compared) if dataset == "batch100" else None,
                })
            run = {
                "run_id": run_id, "mode": "demo", "profile": value, "label": profile["label"],
                "strictness": profile["strictness"], "ran_at": at,
                "counts": {tier: counts[tier] for tier in ("clear", "hold", "human_gate")},
                "dataset": dataset, "sample_count": len(cases),
                "comparison_baseline": "Balanced rules on this official snapshot" if dataset == "batch100" else "Original automatic sample decision",
                "source": deepcopy(baseline[0].get("batch_source")) if dataset == "batch100" else None,
                "profile_comparison": comparisons,
                "changed_count": sum(r["changed"] for r in results), "results": results,
                "limitations": self.limitations(dataset),
            }
            # Commit all results together; handlers share this same lock.
            self.cases[:] = cases
            self.selected = self.applied = value
            self.selected_dataset = self.applied_dataset = dataset
            self.last_run = run
            self.history.insert(0, {k: deepcopy(v) for k, v in run.items() if k != "results"})
            self.history = self.history[:20]
            for result in results:
                self.audit.append({"ts": at, "case_id": result["case_id"], "actor": "demo:rules",
                                   "event": "risk_appetite_replayed",
                                   "detail": {"run_id": run_id, "profile": value, "dataset": dataset,
                                              "before": result["before"], "after": result["after"]}})
            return deepcopy(run)
