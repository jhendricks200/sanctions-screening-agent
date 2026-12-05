"""Load parties and reset collections. Run: python -m seed.seed"""
import json
from pathlib import Path

from app import db

CASES_FILE = Path(__file__).parent / "cases.json"


def load_cases() -> dict:
    return json.loads(CASES_FILE.read_text())


def main() -> None:
    data = load_cases()
    for coll in (db.parties(), db.payments(), db.cases(), db.audit()):
        coll.delete_many({})
    db.parties().insert_many([data["sender"], *[c["recipient"] for c in data["cases"]]])
    db.ensure_indexes()
    print(f"parties: {db.parties().count_documents({})}, payments, cases and audit reset")


if __name__ == "__main__":
    main()
