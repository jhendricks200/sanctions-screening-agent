"""Guided demo: reset the database, feed five payments in order, pausing between them, then
simulate a wrong model recommendation on Cyto Cord to show the gate does not move.

python -m seed.demo             press Enter to send each payment
python -m seed.demo --pause 8   send the next one 8 seconds after each decision

It starts its own worker with RESEARCH_MODE=cache_only, so web search is served from disk
and never touches the venue Wi-Fi. Gemini, MongoDB and Cognee still need a connection.
Start the page separately: uvicorn app.main:app --port 8000
"""
import os
import subprocess
import sys
import threading
import time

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
MEMORY_TIMEOUT_S = 60


def start_worker() -> subprocess.Popen:
    """Our own worker, in cache mode. Its [worker] lines are echoed so the wake time shows."""
    env = {**os.environ, "RESEARCH_MODE": "cache_only", "PYTHONUNBUFFERED": "1"}
    proc = subprocess.Popen([sys.executable, "-m", "app.worker"], cwd=config.ROOT, env=env,
                            stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True)
    ready = threading.Event()

    def echo():
        for line in proc.stdout:
            if line.startswith(("[worker]", "[memory]", "[screening]")):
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


def main() -> None:
    pause = float(sys.argv[sys.argv.index("--pause") + 1]) if "--pause" in sys.argv else None
    running = subprocess.run(["pgrep", "-f", "app.worker"], capture_output=True, text=True).stdout.split()
    if running:
        sys.exit(f"Another worker is running (pid {', '.join(running)}). Stop it first, so every payment "
                 "in the demo is processed in cache mode: pkill -f app.worker")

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
