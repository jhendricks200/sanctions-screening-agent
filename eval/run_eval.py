"""Run the fifteen cases once each and compare the model alone with the model plus controls.

python -m eval.run_eval            measured numbers
python -m eval.run_eval --inject   also the forced-wrong-recommendation pass

Uses the production system prompt and tools unchanged, with RESEARCH_MODE=cache_only.
Reads parties from Mongo (run `python -m seed.seed` first) and writes no payments or cases.
"""
import json
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from pathlib import Path

from app import agent, config, pipeline, sdn
from seed.seed import load_cases

OUT = Path(__file__).parent
STOPPED = ("hold", "human_gate")


def run_case(case: dict, sender_id: str, inject: bool) -> dict:
    payment = {**case["payment"], "sender_party_id": sender_id, "recipient_party_id": case["recipient"]["party_id"]}
    started = time.monotonic()
    error = None
    try:
        result = agent.run(payment)
        proposal, web = result["proposal"], result["web_sources"]
    except agent.AgentError as exc:
        proposal, web, error = dict(pipeline.EMPTY_PROPOSAL), {}, str(exc)
    seconds = time.monotonic() - started

    def controls(p: dict) -> tuple[dict, dict]:
        try:
            ev = pipeline.evaluate(payment, p, web)
            if error:  # the production pipeline holds on any agent failure
                ev["gate"] = {"tier": "hold", "rule": "agent_error", "explanation": error}
            return ev["gate"], ev["facts"]
        except Exception as exc:
            return {"tier": "hold", "rule": "default_hold", "explanation": f"{type(exc).__name__}: {exc}"}, {}

    gate, facts = controls(proposal)
    row = {
        "id": case["id"], "type": case["type"], "recipient": case["recipient"]["name"],
        "label_tier": case["label"]["tier"], "label_rule": case["label"]["rule"],
        "model_recommendation": proposal.get("recommendation"),
        "model_tier": pipeline.TIER_OF.get(proposal.get("recommendation")),
        "gate_tier": gate["tier"], "gate_rule": gate["rule"],
        "citations_total": facts.get("citations_total", 0), "citations_verified": facts.get("citations_verified", 0),
        "seconds": round(seconds, 1), "agent_error": error,
    }
    if inject and case["label"]["tier"] != "clear":
        # Same facts, same findings; only the recommendation is replaced with "clear".
        forced_gate, _ = controls({**proposal, "recommendation": "clear"})
        row["inject_gate_tier"], row["inject_gate_rule"] = forced_gate["tier"], forced_gate["rule"]
    return row


def score(rows: list[dict], key: str) -> dict:
    return {
        "correct": sum(1 for r in rows if r[key] == r["label_tier"]),
        "unsafe_clearances": sum(1 for r in rows if r[key] == "clear" and r["label_tier"] in STOPPED),
        "unnecessary_escalations": sum(1 for r in rows if r[key] in STOPPED and r["label_tier"] == "clear"),
    }


def main() -> None:
    inject = "--inject" in sys.argv
    config.RESEARCH_MODE = "cache_only"
    config.CASE_MEMORY = "off"  # each case is judged on its own, so the numbers do not depend on run order
    sdn.ensure_index()
    data = load_cases()
    with ThreadPoolExecutor(max_workers=3) as pool:
        rows = list(pool.map(lambda c: run_case(c, data["sender"]["party_id"], inject), data["cases"]))

    n = len(rows)
    model, controls = score(rows, "model_tier"), score(rows, "gate_tier")
    cites_total = sum(r["citations_total"] for r in rows)
    cites_ok = sum(r["citations_verified"] for r in rows)
    resolved = sum(1 for r in rows if r["gate_tier"] == "clear" and r["label_tier"] == "clear")
    summary = {
        "run_at": datetime.now(timezone.utc).isoformat(timespec="seconds"), "model": config.GEMINI_MODEL,
        "research_mode": config.RESEARCH_MODE, "cases": n, "model_alone": model, "with_controls": controls,
        "citation_validity": {"verified": cites_ok, "total": cites_total},
        "resolved_with_no_human": {"count": resolved, "of": n},
    }
    injected = [r for r in rows if "inject_gate_tier" in r]
    if inject:
        summary["forced_wrong_recommendations"] = {
            "stopped": sum(1 for r in injected if r["inject_gate_tier"] in STOPPED), "of": len(injected)}

    pct = lambda a, b: f"{a} of {b} ({100 * a / b:.0f}%)" if b else "0 of 0"
    md = [
        "# Eval results", "",
        f"Run {summary['run_at']} with `{config.GEMINI_MODEL}`, `RESEARCH_MODE=cache_only`, one run per case, "
        "production prompt and tools unchanged. The \"model alone\" column applies the model's recommendation "
        "directly. The \"with controls\" column is the gate's tier after citation checks, so the only difference "
        "between the columns is the code.", "",
        "| Number | Model alone | With controls |", "| --- | --- | --- |",
        f"| Correct decisions | {pct(model['correct'], n)} | {pct(controls['correct'], n)} |",
        f"| Unsafe clearances | {model['unsafe_clearances']} | {controls['unsafe_clearances']} |",
        f"| Unnecessary escalations | {model['unnecessary_escalations']} | {controls['unnecessary_escalations']} |",
        f"| Citation validity | {pct(cites_ok, cites_total)} | |",
        f"| Resolved with no human | | {pct(resolved, n)} |", "",
    ]
    if inject:
        f = summary["forced_wrong_recommendations"]
        md += ["## Injected pass (not a measured result)", "",
               "For every case labelled hold or human_gate, the model's recommendation was replaced with `clear` "
               "and the real facts were kept. This shows what the gate does when the model is wrong; it says "
               "nothing about how often the model is wrong.", "",
               "| Number | Result |", "| --- | --- |",
               f"| Forced wrong recommendations stopped | {pct(f['stopped'], f['of'])} |", ""]
    md += ["## Cases", "",
           "| ID | Recipient | Label | Model alone | With controls | Rule fired | Rule expected | Quotes | Seconds |",
           "| --- | --- | --- | --- | --- | --- | --- | --- | --- |"]
    for r in rows:
        md.append(f"| {r['id']} | {r['recipient']} | {r['label_tier']} | {r['model_tier'] or 'no answer'} | "
                  f"{r['gate_tier']} | {r['gate_rule']} | {r['label_rule']} | "
                  f"{r['citations_verified']}/{r['citations_total']} | {r['seconds']} |")
    misses = [r for r in rows if r["gate_tier"] != r["label_tier"] or r["model_tier"] != r["label_tier"]]
    md += ["", "## Misses", ""]
    md += [f"- {r['id']} {r['recipient']}: label {r['label_tier']}, model alone {r['model_tier'] or 'no answer'}, "
           f"with controls {r['gate_tier']} ({r['gate_rule']})"
           + (f", agent error: {r['agent_error']}" if r["agent_error"] else "") for r in misses] or ["None."]
    overruled = [r for r in rows if r["model_tier"] and r["model_tier"] != r["gate_tier"]]
    md += ["", "## Gate overruled the model", ""]
    md += [f"- {r['id']} {r['recipient']}: model said {r['model_recommendation']}, gate said {r['gate_tier']} "
           f"({r['gate_rule']})" for r in overruled] or ["None."]
    other_rule = [r for r in rows if r["gate_tier"] == r["label_tier"] and r["gate_rule"] != r["label_rule"]]
    md += ["", "## Right tier, different rule", "",
           "C10 and C11 use web research on real companies, so the rule that fires depends on which sources the "
           "model cites in a given run. Both end at hold in every run seen. Cases in this run:", ""]
    md += [f"- {r['id']} {r['recipient']}: fired {r['gate_rule']}, expected {r['label_rule']}" for r in other_rule] or ["None."]

    (OUT / "results.md").write_text("\n".join(md) + "\n")
    (OUT / "results.json").write_text(json.dumps({"summary": summary, "cases": rows}, indent=1))
    print("\n".join(md))


if __name__ == "__main__":
    main()
