from copy import deepcopy
from io import BytesIO
import json
from pathlib import Path
import runpy
from types import SimpleNamespace

import pytest

from app.risk import PROFILES, RiskReplay, profile_for, replay_case

ROOT = Path(__file__).resolve().parents[1]


def sample_data():
    return (json.loads((ROOT / "seed/sample_cases.json").read_text()),
            json.loads((ROOT / "seed/cases.json").read_text()))


def borderline(dob="unknown", nationality="mismatch"):
    cases, _ = sample_data()
    case = deepcopy(cases[-1])
    case["gate"] = {"tier": "hold", "rule": "identity_unresolved", "explanation": "Missing identity evidence"}
    case["gate_facts"] = {
        "recipient": "Sample Person", "recipient_kind": "person",
        "screens": [{"role": "recipient", "name": "Sample Person", "candidates": [{
            "type": "individual", "name_score": 85, "dob_status": dob,
            "nationality_status": nationality,
        }]}],
        "ownership": [], "citations": [{"verified": True}], "linked_prior_case": False,
    }
    return case


def test_profiles_map_to_existing_gate_levels():
    assert {p["id"]: p["strictness"] for p in PROFILES} == {
        "aggressive": "loose", "balanced": "standard", "conservative": "strict",
    }


@pytest.mark.parametrize("value", [None, "", "unsafe", "loose", [], {}])
def test_invalid_profiles_are_rejected(value):
    with pytest.raises(ValueError):
        profile_for(value)


def test_aggressive_resolves_missing_dob_only_when_nationality_differs():
    case = borderline()
    assert replay_case(case, {}, profile_for("aggressive"))["gate"]["tier"] == "clear"
    assert replay_case(case, {}, profile_for("balanced"))["gate"]["tier"] == "hold"
    assert replay_case(case, {}, profile_for("conservative"))["gate"]["tier"] == "hold"
    case = borderline(nationality="unknown")
    assert replay_case(case, {}, profile_for("aggressive"))["gate"]["tier"] == "hold"


def test_conservative_holds_dob_mismatch_when_nationality_matches():
    case = borderline(dob="mismatch", nationality="match")
    assert replay_case(case, {}, profile_for("balanced"))["gate"]["tier"] == "clear"
    assert replay_case(case, {}, profile_for("conservative"))["gate"]["tier"] == "hold"


@pytest.mark.parametrize("profile", ["aggressive", "balanced", "conservative"])
def test_confirmed_identity_and_failed_citations_are_not_relaxed(profile):
    case = borderline(dob="match")
    assert replay_case(case, {}, profile_for(profile))["gate"]["tier"] == "human_gate"
    case["gate_facts"]["citations"] = [{"verified": False}]
    assert replay_case(case, {}, profile_for(profile))["gate"]["rule"] == "citation_failed"


def test_missing_exported_facts_cannot_clear():
    cases, seed = sample_data()
    case = cases[-1]
    case["facts"] = {}
    result = replay_case(case, seed, profile_for("aggressive"))
    assert result["gate"]["tier"] == "hold"
    assert result["gate"]["rule"] == "sample_evidence_incomplete"


def test_saving_does_not_apply_or_mutate_the_queue():
    cases, seed = sample_data()
    original = deepcopy(cases)
    risk = RiskReplay(cases, [], seed)
    saved = risk.save("conservative")
    assert saved["selected"] == "conservative" and saved["applied"] is None
    assert cases == original and saved["last_run"] is None


@pytest.mark.parametrize("profile", ["aggressive", "balanced", "conservative"])
def test_all_original_payments_replay_without_mutating_baseline(profile):
    cases, seed = sample_data()
    original = deepcopy(cases)
    audit = [{"event": "existing_history"}]
    risk = RiskReplay(cases, audit, seed)
    run = risk.rerun(profile)
    assert len(run["results"]) == 16
    assert sum(run["counts"].values()) == 16
    assert risk.baseline == original
    assert all(c["human"] is None for c in cases)
    assert all(c["risk_replay"]["profile"] == profile for c in cases)
    assert risk.snapshot()["applied"] == profile
    assert audit[0]["event"] == "existing_history" and len(audit) == 17
    for before, after in zip(original, cases):
        if before["gate"]["tier"] == "human_gate":
            assert after["gate"]["tier"] == "human_gate"
        assert after["payment"]["status"] == ("cleared" if after["gate"]["tier"] == "clear" else "held")
    assert run["counts"] == {"clear": 5, "hold": 3, "human_gate": 8}


def test_rerun_discards_demo_actions_but_keeps_audit_and_original_ai():
    cases, seed = sample_data()
    risk = RiskReplay(cases, [], seed)
    ai = deepcopy(cases[0]["model"])
    cases[0].update(human={"action": "block"}, requests_sent=[{"email_id": "mock"}], report_filed=True)
    cases[0]["payment"]["status"] = "blocked"
    risk.audit.append({"event": "human_block"})
    risk.rerun("aggressive")
    assert cases[0]["model"] == ai and cases[0]["human"] is None
    assert "requests_sent" not in cases[0] and "report_filed" not in cases[0]
    assert risk.audit[0]["event"] == "human_block"


def test_snapshots_are_isolated_and_invalid_rerun_does_not_change_state():
    cases, seed = sample_data()
    risk = RiskReplay(cases, [], seed)
    risk.rerun("balanced")
    before = risk.snapshot()
    with pytest.raises(ValueError):
        risk.rerun("invalid")
    assert risk.snapshot() == before
    before["selected"] = "invalid"
    assert risk.snapshot()["selected"] == "balanced"


def test_repeated_runs_keep_comparison_against_original_not_previous_run():
    case = borderline()
    risk = RiskReplay([case], [], {})
    first = risk.rerun("aggressive")
    second = risk.rerun("balanced")
    assert first["changed_count"] == 1 and second["changed_count"] == 0
    assert second["results"][0]["before"]["tier"] == "hold"


@pytest.fixture
def handler_module(monkeypatch):
    import http.server
    monkeypatch.setattr("sys.argv", ["mock_api.py", str(ROOT), "8765"])
    monkeypatch.setattr(http.server, "ThreadingHTTPServer",
                        lambda *args: SimpleNamespace(serve_forever=lambda: None))
    return runpy.run_path(str(ROOT / "dev/mock_api.py"))


def request(module, method, path, body=None):
    handler = module["H"].__new__(module["H"])
    handler.path = path
    raw = json.dumps(body).encode() if body is not None else b""
    handler.headers = {"Content-Length": str(len(raw))}
    handler.rfile = BytesIO(raw)
    response = {}
    handler.send = lambda code, value, *args: response.update(code=code, body=value)
    getattr(handler, "do_" + method)()
    return response


def test_risk_api_save_rerun_reload_and_queue_share_the_same_results(handler_module):
    m = handler_module
    initial = request(m, "GET", "/api/risk")
    assert initial["body"]["selected"] == "balanced"
    saved = request(m, "PUT", "/api/risk", {"profile": "conservative"})
    assert saved["code"] == 200 and saved["body"]["applied"] is None
    run = request(m, "POST", "/api/risk/rerun", {"profile": "conservative"})
    assert run["code"] == 200 and len(run["body"]["results"]) == 16
    assert request(m, "GET", "/api/risk")["body"]["applied"] == "conservative"
    assert request(m, "GET", "/api/risk/runs/latest")["body"]["run_id"] == run["body"]["run_id"]
    queue = request(m, "GET", "/api/cases")["body"]
    assert len(queue) == 16
    assert all(c["gate"]["strictness"] == "strict" for c in queue)
    assert request(m, "GET", "/risk-appetite")["code"] == 200
    assert b'href="/risk-appetite"' in request(m, "GET", "/")["body"]
    for method, route in [("PUT", "/api/risk"), ("POST", "/api/risk/rerun")]:
        assert request(m, method, route, {"profile": "not-a-profile"})["code"] == 422
        assert request(m, method, route)["code"] == 422
