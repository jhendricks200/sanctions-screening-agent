"""Change stream watcher with a polling fallback."""
import threading
import time
from concurrent.futures import ThreadPoolExecutor

from bson import json_util
from pymongo import ReturnDocument
from pymongo.errors import PyMongoError

from app import config, db, pipeline, sdn

TOKEN_FILE = config.ROOT / ".resume_token"
MAX_RECONNECTS = 3
POLL_SECONDS = 2
PARALLEL = config.WORKER_PARALLEL  # payments processed at once

_pool = ThreadPoolExecutor(max_workers=PARALLEL)
_queued: set[str] = set()
_lock = threading.Lock()


def _load_token():
    try:
        return json_util.loads(TOKEN_FILE.read_text())
    except (OSError, ValueError):
        return None


def process(payment_id: str) -> None:
    """Runs in a pool thread. Claims the payment from received to processing, so no
    payment runs twice, and fails closed on its own: an error here holds this payment
    and touches no other."""
    try:
        payment = db.payments().find_one_and_update(
            {"payment_id": payment_id, "status": "received"},
            {"$set": {"status": "processing"}},
            return_document=ReturnDocument.AFTER,
        )
        if not payment:
            return
        started = time.monotonic()
        case = pipeline.run_payment(payment)
        print(f"[worker] {payment_id} -> {case['gate']['tier']} ({case['gate']['rule']}) "
              f"in {time.monotonic() - started:.1f}s", flush=True)
    except Exception as exc:
        print(f"[worker] {payment_id} failed ({type(exc).__name__}), holding it", flush=True)
        try:
            db.payments().update_one({"payment_id": payment_id, "status": "processing"}, {"$set": {"status": "held"}})
        except PyMongoError:
            pass
    finally:
        with _lock:
            _queued.discard(payment_id)


def submit(payment_id: str) -> None:
    """Hand a payment to the pool once, however many times it is seen."""
    with _lock:
        if payment_id in _queued:
            return
        _queued.add(payment_id)
    print(f"[worker] {payment_id} started ({len(_queued)} in flight or waiting)", flush=True)
    _pool.submit(process, payment_id)


def sweep() -> None:
    for payment in db.payments().find({"status": "received"}, {"payment_id": 1}).sort("created_at", 1):
        submit(payment["payment_id"])


def watch() -> None:
    """Watch inserts inside a reconnect loop. Returns after three failed reconnects."""
    failures = 0
    token = _load_token()
    while failures < MAX_RECONNECTS:
        try:
            with db.payments().watch([{"$match": {"operationType": "insert"}}], resume_after=token) as stream:
                print("[worker] change stream open", flush=True)
                failures = 0
                sweep()  # anything inserted while disconnected
                for change in stream:
                    woke = time.time()
                    doc = change["fullDocument"]
                    created = doc.get("created_at")
                    lag = f", {(woke - created.timestamp()) * 1000:.0f} ms after insert" if created else ""
                    print(f"[worker] change stream woke for {doc['payment_id']}{lag}", flush=True)
                    submit(doc["payment_id"])
                    token = stream.resume_token
                    TOKEN_FILE.write_text(json_util.dumps(token))
        except PyMongoError as exc:
            failures += 1
            token = _load_token() if failures == 1 else None  # a stale token must not block reconnecting
            print(f"[worker] change stream error {failures}/{MAX_RECONNECTS}: {type(exc).__name__}", flush=True)
            time.sleep(1)


def poll() -> None:
    print("[worker] polling every 2 seconds", flush=True)
    while True:
        try:
            sweep()
        except PyMongoError as exc:
            print(f"[worker] poll error: {type(exc).__name__}", flush=True)
        time.sleep(POLL_SECONDS)


def main() -> None:
    sdn.ensure_index()
    print(f"[worker] list index ready: {len(sdn.ENTRIES)} entries", flush=True)
    if config.TRIGGER_MODE == "change_stream":
        watch()
    poll()


if __name__ == "__main__":
    main()
