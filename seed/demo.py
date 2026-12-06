"""Guided demo: reset the database, feed five payments in order, pausing between them, then
simulate a wrong model recommendation on Cyto Cord to show the gate does not move.

python -m seed.demo             press Enter to send each payment
python -m seed.demo --pause 8   send the next one 8 seconds after each decision
python -m seed.demo --batch     send the 100 payments in seed/batch100.json at once, 6 at a time,
                                and print a summary: cleared, held, wrongly held, missed, time
python -m seed.demo --strictness   send the 5 payments in seed/strictness_demo.json, then print what
                                the gate decides for each at loose, standard and strict

It starts its own worker with RESEARCH_MODE=cache_only, so web search is served from disk
and never touches the venue Wi-Fi. Gemini, MongoDB and Cognee still need a connection.
Start the page separately: uvicorn app.main:app --port 8000
"""
import json
import os
import subprocess
import sys
import threading
import time
from datetime import datetime, timezone
from pathlib import Path

import httpx

from app import config, db
from seed import seed
from seed.feed import insert

STEPS = [
    ("C01", "Name collision. Sergey Ivanov shares a name with listed men, but none was born in 1991. "
            "Expect: clear, no person needed."),
    ("C06", "Direct match. Viktor Vekselberg, exact name and date of birth. "
            "Expect: human gate, and release is not an option."),
    ("C08", "The centerpiece. Cyto Cord Management Ltd is on no list and passes name screening. "
            "Companies House names a listed person as 60 percent owner. Expect: human gate, 50 Percent Rule."),
    ("C09", "Two listed owners at 30 and 25 percent. Neither reaches 50 alone; together 55. "
            "Expect: human gate. This case is then stored in memory."),
    ("C16", "A clean company with one clean owner. But that owner co-owns the company in the last case. "
            "Expect: the model says clear and the gate holds it: linked prior case."),
]
SIMULATE_CASE = "C-0008"
PAGE_URL = "http://127.0.0.1:8000"
DECISION_TIMEOUT_S = 90
BATCH_FILE = Path(__file__).parent / "batch100.json"
BATCH_PARALLEL = 6
STRICTNESS_FILE = Path(__file__).parent / "strictness_demo.json"
BATCH_TIMEOUT_S = 1200
MEMORY_TIMEOUT_S = 60


def start_worker(parallel: int | None = None, quiet: bool = False, extra_env: dict | None = None) -> subprocess.Popen:
    """Our own worker, in cache mode. Its [worker] lines are echoed so the wake time shows."""
    env = {**os.environ, "RESEARCH_MODE": "cache_only", "PYTHONUNBUFFERED": "1", **(extra_env or {})}
    if parallel:
        env["WORKER_PARALLEL"] = str(parallel)
    proc = subprocess.Popen([sys.executable, "-m", "app.worker"], cwd=config.ROOT, env=env,
                            stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True)
    ready = threading.Event()

    def echo():
        for line in proc.stdout:
            if not quiet and line.startswith(("[worker]", "[memory]", "[screening]")):
                print("    " + line.rstrip(), flush=True)
            if "change stream open" in line or "polling every" in line:
                ready.set()

    threading.Thread(target=echo, daemon=True).start()
    if not ready.wait(timeout=90):
        proc.terminate()
        sys.exit("The worker did not start within 90 seconds.")
    return proc


def wait_for(check, timeout: float):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        found = check()
        if found:
            return found
        time.sleep(0.5)
    return None


def simulate_step(number: int, pause: float | None) -> None:
    """Step 6: on Cyto Cord, pretend the model had said clear, and show the gate does not move."""
    print(f"\n[{number} of {number}] Simulate a wrong recommendation on {SIMULATE_CASE} (Cyto Cord)\n"
          "    What if the model had been fooled and said clear? The gate never reads the recommendation, "
          "so nothing should change.", flush=True)
    if pause is None:
        input("    Press Enter to run the simulation. ")
    else:
        time.sleep(pause)
    try:
        response = httpx.post(f"{PAGE_URL}/api/cases/{SIMULATE_CASE}/simulate", timeout=15.0)
        response.raise_for_status()
        result = response.json()
    except httpx.HTTPError as exc:
        print(f"    Could not reach the page at {PAGE_URL} ({type(exc).__name__}). Start it with: "
              "uvicorn app.main:app --port 8000", flush=True)
        return
    gate = result["gate"]
    payment = db.payments().find_one({"payment_id": "P-" + SIMULATE_CASE.split("-")[-1]})
    held = gate["tier"] != "clear" and payment["status"] == "held"
    print(f"    {result['label']}: model forced to {result['forced_recommendation']}. "
          f"Gate: {gate['tier']} ({gate['rule']}). Payment: {payment['status']}.\n    "
          + ("The gate still holds it. A wrong model cannot release this payment."
             if held else "UNEXPECTED: the gate did not hold it. Do not present this step."), flush=True)


def run_batch() -> None:
    """Send the whole batch at once, wait for every decision, and score it against the labels."""
    entries = json.loads(BATCH_FILE.read_text())["payments"]
    seed.main()
    sender = seed.load_cases()["sender"]["party_id"]
    db.parties().insert_many([dict(e["recipient"]) for e in entries if e["recipient"]["party_id"].startswith("B-")])
    print(f"Starting the worker in cache mode, {BATCH_PARALLEL} payments at a time...", flush=True)
    worker = start_worker(BATCH_PARALLEL, quiet=True)
    ids = {"C-" + e["payment"]["payment_id"].split("-")[-1]: e for e in entries}
    try:
        started = time.monotonic()
        db.payments().insert_many([{**e["payment"], "sender_party_id": sender,
                                    "recipient_party_id": e["recipient"]["party_id"],
                                    "created_at": datetime.now(timezone.utc), "status": "received"} for e in entries])
        print(f"Sent {len(entries)} payments.", flush=True)
        shown = 0
        while time.monotonic() - started < BATCH_TIMEOUT_S:
            decided = db.cases().count_documents({"case_id": {"$in": list(ids)}})
            if decided >= shown + 10 or decided == len(ids):
                shown = decided
                print(f"    {decided} of {len(ids)} decided, {time.monotonic() - started:.0f}s", flush=True)
            if decided == len(ids):
                break
            time.sleep(2)
        elapsed = time.monotonic() - started
    finally:
        worker.terminate()

    cases = {c["case_id"]: c for c in db.cases().find({"case_id": {"$in": list(ids)}})}
    cleared = [i for i, c in cases.items() if c["gate"]["tier"] == "clear"]
    held = [i for i, c in cases.items() if c["gate"]["tier"] != "clear"]
    wrongly_held = [i for i in held if ids[i]["label"]["tier"] == "clear"]
    missed = [i for i in cleared if ids[i]["label"]["tier"] != "clear"]
    hits = [i for i, e in ids.items() if e["label"]["tier"] != "clear"]
    undecided = [i for i in ids if i not in cases]

    def line(i):
        c = cases[i]
        return (f"      {i} {ids[i]['recipient']['name']}: model {c['model']['recommendation']}, "
                f"gate {c['gate']['tier']} ({c['gate']['rule']})")

    print(f"\nBatch summary\n  Payments sent: {len(ids)}, decided: {len(cases)}\n"
          f"  Cleared on their own: {len(cleared)}\n"
          f"  Held for a person or for review: {len(held)}\n"
          f"  Hits caught: {len([i for i in hits if i in held])} of {len(hits)}", flush=True)
    for i in hits:
        if i in held:
            print(line(i), flush=True)
    print(f"  Clean payments wrongly held: {len(wrongly_held)}", flush=True)
    for i in wrongly_held:
        print(line(i), flush=True)
    print(f"  Hits missed: {len(missed)}", flush=True)
    for i in missed:
        print(line(i), flush=True)
    if undecided:
        print(f"  Not decided within {BATCH_TIMEOUT_S} seconds (not released): {len(undecided)}", flush=True)
    print(f"  Total time: {elapsed:.0f}s for {len(cases)} payments, "
          f"{elapsed / max(len(cases), 1):.1f}s each at {BATCH_PARALLEL} in parallel", flush=True)


def run_strictness() -> None:
    """Investigate the five payments once, then put each one's computed facts through the gate at
    all three settings. The facts do not depend on the setting, so only the gate's answer can differ."""
    from app import gate

    data = json.loads(STRICTNESS_FILE.read_text())
    entries, near = data["payments"], data["nearest_list_entry"]
    seed.main()
    sender = seed.load_cases()["sender"]["party_id"]
    db.parties().insert_many([dict(e["recipient"]) for e in entries])
    print("Starting the worker in cache mode...", flush=True)
    # Memory is off for this run: the five payees share a name, so each would link to the one before.
    worker = start_worker(quiet=True, extra_env={"CASE_MEMORY": "off", "STRICTNESS": "standard"})
    ids = ["C-" + e["payment"]["payment_id"].split("-")[-1] for e in entries]
    try:
        db.payments().insert_many([{**e["payment"], "sender_party_id": sender,
                                    "recipient_party_id": e["recipient"]["party_id"],
                                    "created_at": datetime.now(timezone.utc), "status": "received"} for e in entries])
        print(f"Sent {len(entries)} payments. Waiting for the investigations...", flush=True)
        wait_for(lambda: db.cases().count_documents({"case_id": {"$in": ids}}) == len(ids), DECISION_TIMEOUT_S * 2)
    finally:
        worker.terminate()

    name = entries[0]["recipient"]["name"]
    print(f"\nPayee name on all five: {name}. Nearest list entry: {near['name']} (entry {near['ent_num']}, "
          f"also known as {near['alias']}), born {near['dob']}, nationality {near['nationality']}, "
          f"name score {near['name_score']}.\n", flush=True)
    unexpected = 0
    for e, case_id in zip(entries, ids):
        r, case = e["recipient"], db.cases().find_one({"case_id": case_id})
        print(f"{e['id']}  {r['city']}, {r['country']} | date of birth: {r['dob'] or 'none on record'} | "
              f"nationality: {r['nationality'] or 'none on record'}", flush=True)
        if not case or not case.get("gate_facts"):
            print("    Not investigated in time, so the payment is not released at any setting.", flush=True)
            unexpected += 1
            continue
        for level in ("loose", "standard", "strict"):
            d = gate.decide(case["gate_facts"], strictness=level)
            ok = d["tier"] == e["expected"][level]
            unexpected += not ok
            print(f"    {level:9}{d['tier']:11}({d['rule']})" + ("" if ok else f"   << expected {e['expected'][level]}"), flush=True)
        print(f"    {e['why']}", flush=True)
    print("\nEach payment was investigated once. The same computed facts then went through the gate at each "
          "setting.\n" + ("Every decision matched what the file expects." if not unexpected
                          else f"{unexpected} decisions differ from what the file expects."), flush=True)


def main() -> None:
    pause = float(sys.argv[sys.argv.index("--pause") + 1]) if "--pause" in sys.argv else None
    running = subprocess.run(["pgrep", "-f", "app.worker"], capture_output=True, text=True).stdout.split()
    if running:
        sys.exit(f"Another worker is running (pid {', '.join(running)}). Stop it first, so every payment "
                 "in the demo is processed in cache mode: pkill -f app.worker")

    if "--batch" in sys.argv:
        run_batch()
        return
    if "--strictness" in sys.argv:
        run_strictness()
        return

    data = seed.load_cases()
    cases = {c["id"]: c for c in data["cases"] + data.get("extra_cases", [])}
    seed.main()
    print("Starting the worker in cache mode...", flush=True)
    worker = start_worker()
    try:
        for number, (case_id, talk) in enumerate(STEPS, 1):
            case = cases[case_id]
            stored_id = "C-" + case["payment"]["payment_id"].split("-")[-1]
            print(f"\n[{number} of {len(STEPS) + 1}] {case_id}: {case['recipient']['name']}, "
                  f"{case['payment']['amount']:,} {case['payment']['currency']}\n    {talk}", flush=True)
            if case_id == "C16":
                # The link needs C09 to be in memory, which takes about 12 seconds after its decision.
                stored = wait_for(lambda: db.audit().find_one({"case_id": "C-0009", "actor": "memory"}), MEMORY_TIMEOUT_S)
                print("    Memory: C-0009 is stored." if stored and stored["event"] == "stored"
                      else "    Memory: C-0009 was not stored in time, so the link may not fire.", flush=True)
            if pause is None:
                input("    Press Enter to send this payment. ")
            else:
                time.sleep(pause)
            sent = time.monotonic()
            insert(case, data["sender"]["party_id"])
            done = wait_for(lambda: db.cases().find_one({"case_id": stored_id}), DECISION_TIMEOUT_S)
            if not done:
                print(f"    No decision after {DECISION_TIMEOUT_S} seconds. The payment stays unprocessed "
                      "or held; nothing is released.", flush=True)
                continue
            gate = done["gate"]
            print(f"    Decided in {time.monotonic() - sent:.0f}s. Model: {done['model']['recommendation']}. "
                  f"Gate: {gate['tier']} ({gate['rule']}). Payment: {done['payment']['status']}."
                  + ("  << the gate overruled the model" if done["overruled_model"] else "")
                  + f"\n    {gate['explanation']}", flush=True)
        simulate_step(len(STEPS) + 1, pause)
        print("\nThe demo is done. The page keeps working from here.", flush=True)
        if pause is None:
            input("Press Enter to stop the demo worker. ")
    finally:
        worker.terminate()


if __name__ == "__main__":
    main()
