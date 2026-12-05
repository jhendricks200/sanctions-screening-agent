"""Load parties and reset collections. Run: python -m seed.seed"""
import json
import subprocess
import sys
from pathlib import Path

from app import config, db, memory

CASES_FILE = Path(__file__).parent / "cases.json"


def load_cases() -> dict:
    return json.loads(CASES_FILE.read_text())


def main() -> None:
    data = load_cases()
    for coll in (db.parties(), db.payments(), db.cases(), db.audit()):
        coll.delete_many({})
    db.parties().insert_many([data["sender"], *[c["recipient"] for c in data["cases"] + data.get("extra_cases", [])]])
    db.ensure_indexes()
    config.CACHE_DIR.mkdir(exist_ok=True)
    for case in data["cases"]:
        if case.get("web_seed"):  # a planted search result, such as the C15 press release
            (config.CACHE_DIR / f"seed-{case['id']}.json").write_text(
                json.dumps({"seeded": True, **case["web_seed"]}, indent=1))
    if memory.enabled():
        # The case memory holds earlier runs' cases, which would link to payments not yet sent.
        # Wiped in its own process, so this one never holds the memory's files open.
        wiped = subprocess.run([sys.executable, "-m", "app.memory", "reset"], cwd=config.ROOT,
                               capture_output=True, timeout=180).returncode == 0
        print("case memory wiped" if wiped else "case memory NOT wiped: old cases may still link")
    print(f"parties: {db.parties().count_documents({})}, payments, cases and audit reset")


if __name__ == "__main__":
    main()
