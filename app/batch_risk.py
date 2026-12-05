"""Rules-only batch fixture screening against an isolated official OFAC snapshot."""
from copy import deepcopy
from datetime import datetime, timezone
import hashlib
import json

from app import gate, screening, sdn

LIMITATIONS = (
    "Rules-only test of the 100 batch payments against an official OFAC download. "
    "Names, DOB and nationality are screened using complete current candidates. "
    "Ownership is declared synthetic test-fixture data, not independently researched or verified. "
    "No AI investigation, external ownership research, citation verification, live payment action, or case-memory discovery occurs. "
    "Expected labels are evaluated only after decisions and never used as gate inputs. "
    "Results may differ from the original batch expectations. Demo state resets on server restart."
)


class BatchScreen:
    def __init__(self, batch, seed, fetch=None):
        self.batch = deepcopy(batch)
        self.seed = deepcopy(seed)
        self.fetch = fetch or sdn._official_source
        self.cached = None
        self.cached_at = None
        self.index = None

    def load(self):
        now = datetime.now(timezone.utc)
        if self.cached is not None and 0 <= (now - self.cached_at).total_seconds() < 24 * 3600:
            return deepcopy(self.cached)
        entries, aliases, source = self.fetch()
        if not entries or any(not str(e.get("name") or "").strip() for e in entries):
            raise RuntimeError("The official OFAC download contains no entries; batch was not run.")
        index = sdn.isolated_index(entries)
        if len(index.ENTRIES) != len(entries):
            raise RuntimeError("Duplicate OFAC entry IDs; batch was not run.")
        checked_at = datetime.now(timezone.utc)
        provenance = {
            "source": source, "source_checked_at": checked_at.isoformat(),
            "entry_count": len(entries), "alias_count": aliases,
            "content_sha256": hashlib.sha256(json.dumps(entries, sort_keys=True).encode()).hexdigest(),
        }
        parties = {p["name"]: p for p in
                   [self.seed["sender"]] + [c["recipient"] for c in self.seed.get("cases", []) + self.seed.get("extra_cases", [])] +
                   [p["recipient"] for p in self.batch["payments"]]}
        cache = {}

        def screen(party):
            key = (party["name"], party.get("dob"), party.get("nationality"))
            if key not in cache:
                cache[key] = screening.screen(*key, index=index)
            return deepcopy(cache[key])

        def top(candidates):
            c = candidates[0] if candidates else {}
            return {
                "best_match": c.get("name"), "ent_num": c.get("ent_num"), "type": c.get("type"),
                "name_score": c.get("name_score"), "dob_status": c.get("dob_status", "unknown"),
                "nationality_status": c.get("nationality_status", "unknown"),
            }

        result = []
        seen_payments = set()
        for payment in self.batch["payments"]:
            p, recipient = payment["payment"], payment["recipient"]
            if p["payment_id"] in seen_payments:
                raise ValueError("Duplicate batch payment ID")
            seen_payments.add(p["payment_id"])
            screens = [
                {"role": "recipient", "name": recipient["name"], "candidates": screen(recipient)},
                {"role": "sender", "name": self.seed["sender"]["name"], "candidates": screen(self.seed["sender"])},
            ]
            ownership, owners_seen = [], set()

            def declared(party, depth=1, trail=frozenset()):
                for owner in party.get("owners", []):
                    ownership.append({
                        "owner": owner["name"], "owned": party["name"], "pct": owner["pct"],
                        "stake": "exact", "verified": True, "conflict": False,
                        "source": "declared test fixture (not independently verified)",
                    })
                    if owner["name"] not in owners_seen:
                        owners_seen.add(owner["name"])
                        screens.append({"role": "owner", "name": owner["name"], "candidates": screen(owner)})
                    if owner.get("kind") == "company" and depth < gate.MAX_DEPTH and owner["name"] not in trail:
                        related = parties.get(owner["name"])
                        if related:
                            declared(related, depth + 1, trail | {party["name"]})

            declared(recipient)
            facts = {
                "recipient": recipient["name"], "recipient_kind": recipient["kind"],
                "screens": screens, "ownership": ownership, "citations": [],
                "linked_prior_case": False, "links": [],
            }
            # Expected labels are deliberately absent from this decision call.
            baseline = gate.decide(facts, strictness="standard")
            case = {
                "case_id": "C-" + p["payment_id"].split("-")[-1], "status": "open",
                "payment": {**p, "sender": self.seed["sender"]["name"], "recipient": recipient["name"],
                            "status": "cleared" if baseline["tier"] == "clear" else "held"},
                "model": {"recommendation": None,
                          "summary": "No AI investigation was run. This is deterministic screening of a batch test fixture.",
                          "findings": [], "ownership_chain": [
                              {**o, "fixture_only": True} for o in ownership]},
                "facts": {
                    "recipient_screen": top(screens[0]["candidates"]),
                    "sender_screen": top(screens[1]["candidates"]),
                    "owner_screens": [{"owner": s["name"], **top(s["candidates"])} for s in screens[2:]],
                    "sanctioned_ownership_pct": gate.sanctioned_pct(facts), "linked_cases": [],
                },
                "gate": baseline, "gate_facts": facts, "human": None, "overruled_model": False,
                "timings": {"received_at": checked_at.isoformat(), "decided_at": datetime.now(timezone.utc).isoformat()},
                "sources": [], "drafts": {}, "batch_source": provenance,
                "fixture_ownership": True, "expected": deepcopy(payment.get("label", {})),
            }
            result.append(case)
        if len(result) != 100:
            raise ValueError("The batch must contain exactly 100 payments")
        self.cached, self.cached_at, self.index = result, checked_at, index
        return deepcopy(result)
