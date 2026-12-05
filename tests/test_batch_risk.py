from copy import deepcopy
from datetime import timedelta
import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from app import sdn
from app.batch_risk import BatchScreen
from app.risk import RiskReplay

ROOT = Path(__file__).resolve().parents[1]


def fixtures():
    return (
        json.loads((ROOT / "seed/batch100.json").read_text()),
        json.loads((ROOT / "seed/cases.json").read_text()),
        json.loads((ROOT / "seed/sample_cases.json").read_text()),
    )


def official_fixture():
    return [{
        "ent_num": 1, "name": "SENTINEL, Test", "type": "individual",
        "aliases": [], "dobs": ["1970-01-01"], "nationalities": ["Testland"],
        "remarks": "", "program": "TEST FIXTURE",
    }], 0, "Official source test double"


def loader_fixture():
    batch, seed, cases = fixtures()
    batch["payments"][0]["recipient"].update(
        name="Test Sentinel", kind="person", dob="1970-01-01", nationality="Testland", owners=[])
    return batch, seed, cases, BatchScreen(batch, seed, fetch=official_fixture)


def test_all_100_inputs_receive_complete_name_candidates():
    batch, seed, cases, loader = loader_fixture()
    result = loader.load()
    assert len(result) == 100 and len({c["case_id"] for c in result}) == 100
    assert result[0]["gate"]["tier"] == "human_gate"
    assert result[0]["gate_facts"]["screens"][0]["candidates"][0]["type"] == "individual"
    assert all(c["model"]["recommendation"] is None for c in result)
    assert all(c["fixture_ownership"] for c in result)
    assert all(c["batch_source"]["source_checked_at"] for c in result)
    assert len(result[0]["batch_source"]["content_sha256"]) == 64


def test_expected_labels_do_not_drive_screening_decisions():
    batch, seed, cases, loader = loader_fixture()
    before = loader.load()
    # Deliberately assign every expected tier to the opposite of the computed one.
    for entry, outcome in zip(batch["payments"], before):
        entry["label"]["tier"] = "clear" if outcome["gate"]["tier"] != "clear" else "human_gate"
    after = BatchScreen(batch, seed, fetch=official_fixture).load()
    assert [c["gate"] for c in before] == [c["gate"] for c in after]
    assert after[0]["expected"]["tier"] == "clear" and after[0]["gate"]["tier"] == "human_gate"


def test_offline_index_does_not_replace_live_index():
    existing = deepcopy(sdn.ENTRIES)
    loader_fixture()[-1].load()
    assert sdn.ENTRIES == existing


def test_batch_snapshot_reused_within_freshness_window_but_not_after_expiry():
    batch, seed, cases, loader = loader_fixture()
    loader.load()
    loader.fetch = lambda: (_ for _ in ()).throw(TimeoutError("unavailable"))
    assert len(loader.load()) == 100
    loader.cached_at -= timedelta(hours=25)
    with pytest.raises(TimeoutError):
        loader.load()


def test_batch_profiles_update_all_100_queue_items_and_compare_against_balanced():
    batch, seed, cases, loader = loader_fixture()
    risk = RiskReplay(cases, [], seed, batch=batch, batch_loader=loader)
    risk.save("conservative", "batch100")
    assert risk.snapshot()["sample_count"] == 100 and len(cases) == 16
    run = risk.rerun("conservative", "batch100")
    assert len(cases) == len(run["results"]) == run["sample_count"] == 100
    assert run["dataset"] == "batch100" and len(run["profile_comparison"]) == 3
    assert sum(run["counts"].values()) == 100
    assert run["profile_comparison"][0]["unsafe_clearances"] >= 1  # real labels vs test source
    assert not any(c["overruled_model"] for c in cases)  # no AI was called
    assert all(c["risk_replay"]["evidence"] == "batch_fixture" for c in cases)
    assert all(c["case_id"].startswith("C-1") for c in cases)
    assert run["results"][0]["after"]["tier"] == "human_gate"
    # Return to the original dataset without contaminating it with batch IDs.
    restored = risk.rerun("balanced", "samples16")
    assert len(cases) == len(restored["results"]) == 16
    assert all(c["case_id"].startswith("C-00") for c in cases)


def test_batch_download_failure_preserves_selection_queue_and_previous_run():
    batch, seed, cases = fixtures()
    failed = SimpleNamespace(load=lambda: (_ for _ in ()).throw(TimeoutError("offline")))
    risk = RiskReplay(cases, [], seed, batch=batch, batch_loader=failed)
    risk.rerun("balanced", "samples16")
    previous, queue = risk.snapshot(), deepcopy(cases)
    with pytest.raises(TimeoutError):
        risk.rerun("conservative", "batch100")
    assert risk.snapshot() == previous and cases == queue


@pytest.mark.parametrize("dataset", ["wrong", [], {}])
def test_invalid_dataset_fails_without_mutation(dataset):
    batch, seed, cases = fixtures()
    risk = RiskReplay(cases, [], seed, batch=batch)
    before = risk.snapshot()
    with pytest.raises((ValueError, TypeError)):
        risk.rerun("balanced", dataset)
    assert risk.snapshot() == before


def test_batch_requires_exactly_100_unique_inputs():
    batch, seed, cases, loader = loader_fixture()
    batch["payments"].pop()
    with pytest.raises(ValueError, match="exactly 100"):
        BatchScreen(batch, seed, fetch=official_fixture).load()
    batch, seed, cases, loader = loader_fixture()
    batch["payments"][1]["payment"]["payment_id"] = batch["payments"][0]["payment"]["payment_id"]
    with pytest.raises(ValueError, match="Duplicate batch payment"):
        BatchScreen(batch, seed, fetch=official_fixture).load()


def test_official_export_allows_only_secure_official_origin_or_known_publishing_bucket():
    assert sdn._official_download_url("https://sanctionslistservice.ofac.treas.gov/api/PublicationPreview/exports/SDN.CSV", "SDN.CSV")
    assert sdn._official_download_url("https://wc2h-sls-prod-public-published.s3.us-gov-west-1.amazonaws.com/Published/example/SDN.CSV?signed=value", "SDN.CSV")
    for url in (
        "http://wc2h-sls-prod-public-published.s3.us-gov-west-1.amazonaws.com/Published/example/SDN.CSV",
        "https://evil.example/Published/example/SDN.CSV",
        "https://wc2h-sls-prod-public-published.s3.us-gov-west-1.amazonaws.com.evil.example/Published/example/SDN.CSV",
        "https://wc2h-sls-prod-public-published.s3.us-gov-west-1.amazonaws.com/Published/example/OTHER.CSV",
    ):
        assert not sdn._official_download_url(url, "SDN.CSV")
