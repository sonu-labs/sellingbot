"""Runtime FamPay API key — set from the admin panel, stored in MongoDB.

The FamPay verification key used to be a hard-coded default in ``config.py``,
which meant it travelled with the source code.  It now lives only in the shared
``settings`` collection (``_id="fampay_payment"``) and is written from
**Admin → 💳 Payment Settings → 🔑 FamPay API Key**.

Precedence on every read (no restart needed):

* database value first (whatever the admin saved in the panel),
* ``FAMPAY_API_KEY`` environment variable as a fallback for old deployments.

Nothing is hard-coded: with neither the panel value nor the env var set the
gateway simply reports "not configured" to the admin panel and the buyer sees a
neutral "temporarily unavailable" message (never a configuration error).

Only a masked form (last 4 characters) is ever displayed; the full key is never
written to logs, audits or error messages.
"""

from __future__ import annotations

import time
from datetime import datetime

SETTINGS_ID = "fampay_payment"
FIELD = "api_key"
MAX_KEY_LENGTH = 512
CACHE_TTL = 5.0  # seconds; keeps Mongo off the hot path of every verification

_cache: dict[str, tuple[float, dict]] = {}
_bound_col = None


def bind(settings_col) -> None:
    """Register the shared ``settings`` collection (called once from bot.py)."""
    global _bound_col
    _bound_col = settings_col
    invalidate()


def invalidate() -> None:
    """Drop the cached document (called after every admin change)."""
    _cache.clear()


def _collection(settings_col=None):
    if settings_col is not None:
        return settings_col
    if _bound_col is not None:
        return _bound_col
    try:  # lazy fallback: a caller that never bound the collection
        import db as _db

        return _db.settings_col
    except Exception:  # pragma: no cover - no DB available (tooling, tests)
        return None


def get_settings(settings_col=None, *, use_cache: bool = True) -> dict:
    """Return ``{"_id": ..., "api_key": ..., "updated_at": ..., "updated_by": ...}``."""
    col = _collection(settings_col)
    if col is None:
        return {"_id": SETTINGS_ID, FIELD: None, "updated_at": None, "updated_by": None}

    if use_cache:
        hit = _cache.get("doc")
        if hit and time.time() - hit[0] < CACHE_TTL:
            return dict(hit[1])

    doc = col.find_one({"_id": SETTINGS_ID})
    if not doc:
        fresh = {"_id": SETTINGS_ID, FIELD: None, "updated_at": None, "updated_by": None}
        col.insert_one(dict(fresh))
        doc = fresh
    doc = dict(doc)
    _cache["doc"] = (time.time(), doc)
    return doc


def validate_key(raw) -> str:
    """Validate an admin-supplied API key and return it cleaned."""
    value = str(raw or "").strip().strip("\"'")
    if not value:
        raise ValueError("The API key cannot be empty.")
    if len(value) > MAX_KEY_LENGTH:
        raise ValueError("That key is too long.")
    if any(ch.isspace() for ch in value):
        raise ValueError("Send only the key — no spaces, no extra words.")
    if len(value) < 12:
        raise ValueError("That does not look like a FamPay API key (too short).")
    return value


def mask_key(value) -> str:
    """Masked display form; never more than the last 4 characters."""
    text = str(value or "")
    if not text:
        return "Not set"
    if len(text) < 8:
        return "••••"
    return f"••••••••{text[-4:]}"


def resolve_api_key(settings_col=None, env_value=None) -> tuple[str, str | None]:
    """Return ``(key, source)`` with source ``"panel"``, ``"env"`` or ``None``."""
    if env_value is None:
        try:
            import config as _config

            env_value = getattr(_config, "FAMPAY_API_KEY", "")
        except Exception:  # pragma: no cover
            env_value = ""
    try:
        panel_value = str(get_settings(settings_col).get(FIELD) or "").strip()
    except Exception:  # never break a purchase because of a settings read
        panel_value = ""
    if panel_value:
        return panel_value, "panel"
    env = str(env_value or "").strip()
    if env:
        return env, "env"
    return "", None


def set_key(raw, settings_col=None, admin_id=None) -> dict:
    """Save a new key from the admin panel."""
    value = validate_key(raw)
    col = _collection(settings_col)
    if col is None:
        raise RuntimeError("No database connection available.")
    get_settings(col)
    col.update_one(
        {"_id": SETTINGS_ID},
        {"$set": {FIELD: value, "updated_at": datetime.utcnow(), "updated_by": admin_id}},
        upsert=True,
    )
    invalidate()
    return get_settings(col, use_cache=False)


def clear_key(settings_col=None, admin_id=None) -> dict:
    """Remove the stored key so the environment fallback applies again."""
    col = _collection(settings_col)
    if col is None:
        raise RuntimeError("No database connection available.")
    get_settings(col)
    col.update_one(
        {"_id": SETTINGS_ID},
        {"$set": {FIELD: None, "updated_at": datetime.utcnow(), "updated_by": admin_id}},
        upsert=True,
    )
    invalidate()
    return get_settings(col, use_cache=False)


def status(settings_col=None) -> tuple[str, str, bool]:
    """``(masked key, source label, is_set)`` for the admin panel."""
    try:
        key, source = resolve_api_key(settings_col)
    except Exception:  # pragma: no cover
        key, source = "", None
    label = {"panel": "panel", "env": "env"}.get(source or "", "not set")
    return mask_key(key), label, bool(key)
