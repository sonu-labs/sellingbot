"""User-facing developer API keys — the *same* store the website uses.

The bot and the website (`tgastore.rulebreaker.cc`) share one MongoDB database,
so a key minted in the bot works on the website API and vice-versa.  The
contract mirrored from the website (`lib/routes/apikey.js` + `lib/routes/v1.js`):

* collection ``api_keys``::

      { _id: "TGAS2############",      # the key itself
        user_id: "123456789",          # numeric Telegram id (as a string)
        user_telegram: 123456789,      # numeric Telegram id
        created_at: <datetime>,
        last_used_at: <datetime|null> }

* collection ``api_logs`` (written by the website's ``/api/v1`` handler)::

      { api_key_id, user_id, user_telegram, username, action, method,
        query, status_code, success, created_at, duration_ms }

* key format: ``TGAS`` + server digit + 10 random digits (this deployment is
  Server 2 → ``TGAS2…``). ``API_KEY_SERVER`` overrides the digit.
* one key per user (``MAX_KEYS``), revoke first to mint a new one.

Nothing here talks to Telegram; the bot screens live in ``bot.py``.
"""

from __future__ import annotations

import os
import secrets
from datetime import datetime, timezone

KEY_PREFIX = "TGAS"
MAX_KEYS = 1
LOG_LIMIT = 10
LOG_LIMIT_MAX = 50

DEFAULT_DOCS_URL = "https://tgastore.rulebreaker.cc/docs"
DEFAULT_BASE_URL = "https://tgastore.rulebreaker.cc/api/v1"


def api_server_tag() -> str:
    """Digit that tags keys with the server this deployment sells from."""
    raw = str(os.getenv("API_KEY_SERVER", "2") or "")
    digits = [ch for ch in raw if ch in "123456789"]
    return digits[0] if digits else "2"


def generate_key() -> str:
    """``TGAS<server><10 digits>`` — identical to the website's generator."""
    digits = "".join(str(secrets.randbelow(10)) for _ in range(10))
    return f"{KEY_PREFIX}{api_server_tag()}{digits}"


def docs_url() -> str:
    return (os.getenv("API_DOCS_URL") or DEFAULT_DOCS_URL).strip()


def base_url() -> str:
    return (os.getenv("API_BASE_URL") or DEFAULT_BASE_URL).strip()


def mask_key(key) -> str:
    text = str(key or "")
    if not text:
        return "—"
    if len(text) <= 8:
        return "•" * len(text)
    return f"{text[:5]}••••••{text[-4:]}"


def _owner_filter(user_id) -> dict:
    """Match a key/log by either ownership field the website writes."""
    try:
        numeric = int(user_id)
    except (TypeError, ValueError):
        numeric = None
    clauses = [{"user_id": str(user_id)}]
    if numeric is not None:
        clauses.append({"user_telegram": numeric})
        clauses.append({"user_id": str(numeric)})
    return {"$or": clauses}


def _as_dt(value):
    """Timestamps come back as ``datetime`` (pymongo) or ISO strings."""
    if value is None:
        return None
    if isinstance(value, datetime):
        return value if value.tzinfo else value.replace(tzinfo=timezone.utc)
    text = str(value).strip()
    if not text:
        return None
    try:
        parsed = datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError:
        return None
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)


def human_time(value) -> str:
    """Small relative timestamp for the bot screens."""
    moment = _as_dt(value)
    if moment is None:
        return "—"
    delta = (datetime.now(timezone.utc) - moment).total_seconds()
    if delta < 60:
        return "just now"
    if delta < 3600:
        return f"{int(delta // 60)} min ago"
    if delta < 86400:
        return f"{int(delta // 3600)} h ago"
    if delta < 7 * 86400:
        return f"{int(delta // 86400)} d ago"
    return moment.strftime("%d %b %Y")


def list_keys(api_keys_col, user_id) -> list[dict]:
    try:
        docs = list(api_keys_col.find(_owner_filter(user_id)))
    except Exception:
        return []
    docs.sort(key=lambda d: str(d.get("created_at") or ""), reverse=True)
    return docs


def active_key(api_keys_col, user_id):
    keys = list_keys(api_keys_col, user_id)
    return keys[0] if keys else None


def create_key(api_keys_col, user_id, *, force: bool = False) -> tuple[bool, str]:
    """Mint one key. Returns ``(ok, key_or_error_message)``."""
    if not force and len(list_keys(api_keys_col, user_id)) >= MAX_KEYS:
        return False, "You already have an API key. Reset or revoke it first."
    payload = {
        "user_id": str(user_id),
        "user_telegram": int(user_id),
        "created_at": datetime.now(timezone.utc),
        "last_used_at": None,
    }
    for _ in range(5):                      # retry on a (very unlikely) clash
        key = generate_key()
        try:
            api_keys_col.insert_one({"_id": key, **payload})
            return True, key
        except Exception as exc:
            if exc.__class__.__name__ != "DuplicateKeyError":
                return False, "Could not create a key right now. Please try again."
    return False, "Could not create a key right now. Please try again."


def revoke_key(api_keys_col, user_id, key=None) -> int:
    """Delete the user's key(s). Returns how many were removed."""
    query = dict(_owner_filter(user_id))
    if key:
        query = {"$and": [{"_id": str(key)}, query]}
    try:
        result = api_keys_col.delete_many(query)
        return int(getattr(result, "deleted_count", 0) or 0)
    except Exception:
        return 0


def reset_key(api_keys_col, user_id) -> tuple[bool, str]:
    """Revoke every key and mint a fresh one."""
    revoke_key(api_keys_col, user_id)
    return create_key(api_keys_col, user_id, force=True)


def recent_logs(api_logs_col, user_id, limit: int = LOG_LIMIT) -> list[dict]:
    limit = max(1, min(int(limit or LOG_LIMIT), LOG_LIMIT_MAX))
    try:
        cursor = api_logs_col.find(_owner_filter(user_id))
    except Exception:
        return []
    docs = list(cursor)
    docs.sort(key=lambda d: str(d.get("created_at") or ""), reverse=True)
    return docs[:limit]


def log_summary(log: dict) -> dict:
    """Normalise one ``api_logs`` document for display."""
    ok = log.get("success")
    if ok is None:
        ok = int(log.get("status_code") or 0) < 400
    action = str(log.get("action") or "request")
    method = str(log.get("method") or "GET").upper()
    code = log.get("status_code")
    try:
        code = int(code) if code is not None else None
    except (TypeError, ValueError):
        code = None
    return {
        "action": action,
        "method": method,
        "status_code": code,
        "success": bool(ok),
        "when": human_time(log.get("created_at")),
        "duration_ms": log.get("duration_ms"),
        "query": log.get("query") or {},
    }
