"""Runtime Server 2 provider credentials (TG-Lion + TGPVA).

Server 2 talks to two providers.  Until now their credentials could only come
from the environment (``TGLION_API_KEY`` / ``TGLION_ID`` / ``TGPVA_API_KEY``),
which means every key rotation needed a redeploy.  This module lets an admin
set them from the bot's admin panel (🖥 Servers → 🔑 S2 API Keys) and stores
them in the shared ``settings`` collection under ``_id="server2_api"``.

Precedence (checked on every read, no restart needed):

* database value first,
* environment value as fallback.

Storage note: the bot has no encryption-at-rest layer for provider keys; the
SMM module and the All-Apps OTP panel already store provider keys in MongoDB
after private-chat entry.  This follows that same established pattern: only a
masked form (last 4 characters) is ever displayed and the full value is never
written to logs, audits or error messages.
"""

from __future__ import annotations

import time
from datetime import datetime

SETTINGS_ID = "server2_api"

# field -> (label, env variable, hint shown in the admin panel)
FIELDS: dict[str, tuple[str, str, str]] = {
    "tglion_api_key": (
        "TG-Lion API key",
        "TGLION_API_KEY",
        "TG-Lion panel → API key (apiKey=… in requests).",
    ),
    "tglion_id": (
        "TG-Lion ID",
        "TGLION_ID",
        "Your TG-Lion account ID (YourID=… in requests).",
    ),
    "tgpva_api_key": (
        "TGPVA API key",
        "TGPVA_API_KEY",
        "TGPVA panel → API key (apiKey=… in requests).",
    ),
}

MAX_VALUE_LENGTH = 512
CACHE_TTL = 5.0  # seconds; keeps Mongo off the hot path of every S2 tap

_cache: dict[str, tuple[float, dict]] = {}


def _defaults() -> dict:
    doc = {"_id": SETTINGS_ID}
    for field in FIELDS:
        doc[field] = None
    doc["updated_at"] = None
    doc["updated_by"] = None
    return doc


def invalidate() -> None:
    """Drop the cached document (called after every admin change)."""
    _cache.clear()


def get_settings(settings_col, *, use_cache: bool = True) -> dict:
    """Return the settings document, backfilling keys added later."""
    cache_key = "doc"
    if use_cache:
        hit = _cache.get(cache_key)
        if hit and time.time() - hit[0] < CACHE_TTL:
            return dict(hit[1])

    doc = settings_col.find_one({"_id": SETTINGS_ID})
    if not doc:
        fresh = _defaults()
        settings_col.insert_one(dict(fresh))
        doc = fresh
    else:
        missing = {k: v for k, v in _defaults().items() if k not in doc and k != "_id"}
        if missing:
            settings_col.update_one({"_id": SETTINGS_ID}, {"$set": missing}, upsert=True)
            doc.update(missing)

    doc = dict(doc)
    _cache[cache_key] = (time.time(), doc)
    return doc


def validate_value(field: str, raw) -> str:
    """Validate an admin-supplied credential and return it cleaned."""
    if field not in FIELDS:
        raise ValueError("Unknown credential.")
    value = str(raw or "").strip().strip("\"'")
    if not value:
        raise ValueError("Value cannot be empty.")
    if len(value) > MAX_VALUE_LENGTH:
        raise ValueError("Value is too long.")
    if any(ch.isspace() for ch in value):
        raise ValueError("Value must not contain spaces. Send only the value.")
    if field == "tglion_id" and not value.isdigit():
        raise ValueError("TG-Lion ID must be a number (digits only).")
    if field != "tglion_id" and len(value) < 8:
        raise ValueError("That does not look like an API key (too short).")
    return value


def mask_value(value) -> str:
    """Masked display form; never returns more than the last 4 characters."""
    text = str(value or "")
    if not text:
        return "Not set"
    if len(text) < 8:
        return "••••"
    return f"••••••••{text[-4:]}"


def resolve(settings: dict, field: str, env_value) -> tuple[str, str | None]:
    """Return ``(value, source)`` where source is "database", "environment" or None."""
    db_value = str((settings or {}).get(field) or "").strip()
    if db_value:
        return db_value, "database"
    env = str(env_value or "").strip()
    if env:
        return env, "environment"
    return "", None


def effective(settings_col, field: str, env_value) -> str:
    """Effective credential for runtime use (database → environment)."""
    try:
        settings = get_settings(settings_col)
    except Exception:  # never break a purchase because of a settings read
        return str(env_value or "").strip()
    return resolve(settings, field, env_value)[0]


def set_value(settings_col, field: str, raw, admin_id) -> dict:
    value = validate_value(field, raw)
    get_settings(settings_col)
    settings_col.update_one(
        {"_id": SETTINGS_ID},
        {"$set": {field: value, "updated_at": datetime.utcnow(), "updated_by": admin_id}},
        upsert=True,
    )
    invalidate()
    return get_settings(settings_col, use_cache=False)


def clear_value(settings_col, field: str, admin_id) -> dict:
    """Remove the database value so the environment variable applies again."""
    if field not in FIELDS:
        raise ValueError("Unknown credential.")
    get_settings(settings_col)
    settings_col.update_one(
        {"_id": SETTINGS_ID},
        {"$set": {field: None, "updated_at": datetime.utcnow(), "updated_by": admin_id}},
        upsert=True,
    )
    invalidate()
    return get_settings(settings_col, use_cache=False)


def status_lines(settings_col, env_values: dict) -> list[tuple[str, str, str]]:
    """``[(label, masked value, source label)]`` for the admin panel."""
    try:
        settings = get_settings(settings_col)
    except Exception:
        settings = {}
    rows = []
    for field, (label, env_name, _hint) in FIELDS.items():
        value, source = resolve(settings, field, env_values.get(env_name))
        src = {"database": "panel", "environment": "env"}.get(source or "", "missing")
        rows.append((label, mask_value(value) if value else "Not set", src))
    return rows
