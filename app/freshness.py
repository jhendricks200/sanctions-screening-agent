"""OFAC import provenance and fail-closed freshness checks."""
import math
import os
from datetime import datetime, timezone


def timestamp():
    return datetime.now(timezone.utc).isoformat()


def assess(record=None, *, now=None, max_age_hours=None, active_import_id=None):
    now = now or datetime.now(timezone.utc)
    record = record or {}
    limit = max_age_hours if max_age_hours is not None else os.getenv("OFAC_MAX_AGE_HOURS", "24")
    result = {
        "status": "unknown", "safe_to_clear": False,
        "last_imported_at": record.get("last_imported_at"),
        "source_checked_at": record.get("source_checked_at"),
        "entry_count": record.get("entry_count"), "source": record.get("source"),
        "import_id": record.get("import_id"), "content_sha256": record.get("content_sha256"),
        "last_attempt_at": record.get("last_attempt_at"),
        "last_error": record.get("last_error"),
        "age_hours": None, "max_age_hours": None,
        "reason": "No verified OFAC import history is available. Live clearances are blocked.",
    }
    try:
        limit = float(limit)
        if not math.isfinite(limit) or limit <= 0:
            raise ValueError("invalid limit")
        result["max_age_hours"] = limit
        if record.get("state") in {"loading", "failed"}:
            result["status"] = record["state"]
            result["reason"] = "The latest OFAC import is incomplete or failed. Live clearances are blocked."
            return result
        if not record.get("last_imported_at") or not record.get("source_checked_at"):
            return result
        if record.get("state") != "ready" or not record.get("import_id") or not record.get("entry_count", 0):
            return result
        imported = datetime.fromisoformat(record["last_imported_at"])
        checked = datetime.fromisoformat(record["source_checked_at"])
        if imported.tzinfo is None or checked.tzinfo is None:
            raise ValueError("timestamps must include timezone")
        age = (now - checked).total_seconds() / 3600
        if age < 0 or imported > now or imported < checked:
            raise ValueError("invalid timestamp order")
        result["age_hours"] = round(age, 2)
        if active_import_id is not None and active_import_id != record["import_id"]:
            result.update(status="out_of_sync", reason="This process has an older OFAC index. Restart it before clearing payments.")
        elif age >= limit:
            result.update(status="stale", reason=f"OFAC was last downloaded at least {limit:g} hours ago. Refresh before live clearance.")
        else:
            result.update(status="fresh", safe_to_clear=True,
                          reason="Imported from a recent official download. This is a freshness window, not continuous OFAC monitoring.")
    except (ValueError, TypeError, OverflowError):
        result.update(status="unknown", reason="OFAC timestamps or freshness policy are invalid. Live clearances are blocked.")
    return result


def current(*, require_active=False):
    """Never treat a database error or an unversioned process as healthy."""
    try:
        from app import db, sdn
        record = db.db()["ofac_imports"].find_one({"_id": "current"})
        active = (sdn.ACTIVE_IMPORT_ID or "unversioned") if require_active else None
        return assess(record, active_import_id=active)
    except Exception:
        result = assess()
        result["reason"] = "OFAC import history is unavailable. Live clearances are blocked."
        return result


def guard_decision(out, status=None):
    """Apply immediately before persisting a live payment decision."""
    status = status if status is not None else current(require_active=True)
    out["ofac_data"] = status
    if not status["safe_to_clear"] and out["gate"]["tier"] == "clear":
        out["gate"] = {"tier": "hold", "rule": "ofac_data_unverified",
                       "explanation": status["reason"]}
    return out


def can_release(case, status=None):
    """A newly refreshed list does not retroactively validate an older decision."""
    status = status if status is not None else current(require_active=True)
    screened = case.get("ofac_data") or {}
    return bool(status["safe_to_clear"] and screened.get("safe_to_clear")
                and screened.get("import_id") == status.get("import_id"))
