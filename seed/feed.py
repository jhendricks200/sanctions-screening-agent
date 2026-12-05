"""Insert the payments one at a time on a timer.

python -m seed.feed            all fifteen, in order, a few seconds apart
python -m seed.feed C08        one case
python -m seed.feed C16        the linked-case demo, after C09 has been decided
"""
import sys
import time
from datetime import datetime, timezone

from app import db
from seed.seed import load_cases

DELAY_SECONDS = 4


def insert(case: dict, sender_id: str) -> None:
    db.payments().insert_one({
        **case["payment"],
        "sender_party_id": sender_id,
        "recipient_party_id": case["recipient"]["party_id"],
        "created_at": datetime.now(timezone.utc),
        "status": "received",
    })
    print(f"inserted {case['payment']['payment_id']} ({case['id']}: {case['recipient']['name']})", flush=True)


def main() -> None:
    data = load_cases()
    wanted = set(sys.argv[1:])
    # Extra cases (C16, the linked-case demo) are inserted only when asked for by id.
    cases = [c for c in data["cases"] if not wanted or c["id"] in wanted]
    cases += [c for c in data.get("extra_cases", []) if c["id"] in wanted]
    for i, case in enumerate(cases):
        if i:
            time.sleep(DELAY_SECONDS)
        insert(case, data["sender"]["party_id"])


if __name__ == "__main__":
    main()
