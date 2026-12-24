"""Runtime UPI + Cwallet gateway credentials — set from the admin panel.

Both gateways used to be readable only from ``config.py`` / environment, so a
key rotation meant a redeploy.  An admin can now add or replace them from
**Admin → 💳 Payment Settings**:

* ``UPI_API_KEY``      — the INR payment-link gateway key (``api_key=`` field)
* ``UPI_API_URL``      — that gateway's endpoint
* ``CWALLET_API_KEY``  — the USDT Cwallet merchant key (``Authorization: Bearer``)
* ``CWALLET_API_URL``  — the Cwallet base URL
* ``BINANCE_API_KEY``  — the Binance Pay / Spot API key (``X-MBX-APIKEY``)
* ``BINANCE_SECRET``   — the HMAC secret that signs the Binance Pay query

Values are stored in the shared ``settings`` collection (``_id="gateway_api"``)
and resolved on every call, so a change applies to the very next deposit with
no restart.

Precedence: **admin panel value → environment/config fallback → not configured**.
Only a masked form (last 4 characters) of a key is ever displayed, and the full
value is never written to logs.
"""

from __future__ import annotations

import time
from datetime import datetime
from urllib.parse import urlparse

SETTINGS_ID = "gateway_api"
CACHE_TTL = 5.0

# field -> label shown in the admin panel
FIELDS: dict[str, str] = {
    "upi_api_key": "UPI API Key",
    "upi_api_url": "UPI API URL",
    "cwallet_api_key": "USDT Cwallet API Key",
    "cwallet_api_url": "USDT Cwallet API URL",
    "binance_api_key": "Binance API Key",
    "binance_secret": "Binance Secret Key",
    "prime_pay_api_key": "Prime Pay API Key",
    "prime_pay_webhook_secret": "Prime Pay Webhook Secret",
}

KEY_FIELDS = ("upi_api_key", "cwallet_api_key", "binance_api_key", "binance_secret", "prime_pay_api_key", "prime_pay_webhook_secret")
URL_FIELDS = ("upi_api_url", "cwallet_api_url")

DEFAULT_URLS = {
    "upi_api_url": "https://bot.jackdev.tech/paymentlinkbot/api.php",
    "cwallet_api_url": "https://cwallet.rulebreaker.cc",
}

MAX_KEY_LENGTH = 512
MAX_URL_LENGTH = 512

_cache: dict[str, tuple[float, dict]] = {}
_bound_col = None


def bind(settings_col) -> None:
    """Register the shared ``settings`` collection (called once from bot.py)."""
    global _bound_col
    _bound_col = settings_col
    invalidate()


def invalidate() -> None:
    _cache.clear()


def _collection(settings_col=None):
    if settings_col is not None:
        return settings_col
    if _bound_col is not None:
        return _bound_col
    try:  # lazy fallback for callers that never bound the collection
        import db as _db

        return _db.settings_col
    except Exception:  # pragma: no cover - no DB available (tooling)
        return None


def _defaults() -> dict:
    doc = {"_id": SETTINGS_ID, "updated_at": None, "updated_by": None}
    for field in FIELDS:
        doc[field] = None
    return doc


def get_settings(settings_col=None, *, use_cache: bool = True) -> dict:
    col = _collection(settings_col)
    if col is None:
        return _defaults()

    if use_cache:
        hit = _cache.get("doc")
        if hit and time.time() - hit[0] < CACHE_TTL:
            return dict(hit[1])

    doc = col.find_one({"_id": SETTINGS_ID})
    if not doc:
        fresh = _defaults()
        col.insert_one(dict(fresh))
        doc = fresh
    else:
        missing = {k: v for k, v in _defaults().items() if k not in doc and k != "_id"}
        if missing:
            col.update_one({"_id": SETTINGS_ID}, {"$set": missing}, upsert=True)
            doc.update(missing)
    doc = dict(doc)
    _cache["doc"] = (time.time(), doc)
    return doc


def validate_value(field: str, raw) -> str:
    """Validate an admin-supplied key / URL and return it cleaned."""
    if field not in FIELDS:
        raise ValueError("Unknown gateway field.")
    value = str(raw or "").strip().strip("\"'")
    if not value:
        raise ValueError("Value cannot be empty.")
    if any(ch.isspace() for ch in value):
        raise ValueError("Send only the value - no spaces.")
    if field in URL_FIELDS:
        if len(value) > MAX_URL_LENGTH:
            raise ValueError("That URL is too long.")
        parsed = urlparse(value)
        if parsed.scheme not in {"http", "https"} or not parsed.netloc:
            raise ValueError("Send a full URL starting with http:// or https://")
        return value.rstrip("/") if field == "cwallet_api_url" else value
    if len(value) > MAX_KEY_LENGTH:
        raise ValueError("That key is too long.")
    if len(value) < 6:
        raise ValueError("That does not look like an API key (too short).")
    if field == "prime_pay_api_key" and not value.startswith("pws_"):
        raise ValueError("Use the Static Crypto API key starting with pws_.")
    return value


def mask_value(value) -> str:
    """Masked display form; never more than the last 4 characters."""
    text = str(value or "")
    if not text:
        return "Not set"
    if len(text) < 8:
        return "••••"
    return f"••••••••{text[-4:]}"


def mask_url(value) -> str:
    text = str(value or "")
    if not text:
        return "Not set"
    parsed = urlparse(text)
    if parsed.netloc:
        return f"{parsed.scheme}://{parsed.netloc}/…"
    return text[:24] + ("…" if len(text) > 24 else "")


def _env_value(field: str) -> str:
    """Environment / config fallback for a field."""
    try:
        import config as _config
    except Exception:  # pragma: no cover
        return ""
    mapping = {
        "upi_api_key": "UPI_API_KEY",
        "upi_api_url": "UPI_API_URL",
        "cwallet_api_key": "CWALLET_API_KEY",
        "cwallet_api_url": "CWALLET_API_URL",
        "binance_api_key": "BINANCE_API_KEY",
        "binance_secret": "BINANCE_SECRET",
        "prime_pay_api_key": "PRIME_PAY_API_KEY",
        "prime_pay_webhook_secret": "PRIME_PAY_WEBHOOK_SECRET",
    }
    name = mapping[field]
    value = getattr(_config, name, None)
    if not value:
        import os

        value = os.getenv(name, "")
    return str(value or "")


def resolve(field: str, settings_col=None, env_value: str | None = None) -> tuple[str, str | None]:
    """Return ``(value, source)`` where source is ``"panel"``, ``"env"`` or ``None``."""
    if field not in FIELDS:
        raise ValueError("Unknown gateway field.")
    try:
        panel_value = str(get_settings(settings_col).get(field) or "").strip()
    except Exception:  # never break a deposit because of a settings read
        panel_value = ""
    if panel_value:
        return panel_value, "panel"
    env = _env_value(field) if env_value is None else str(env_value or "")
    env = env.strip()
    if env:
        return env, "env"
    if field in URL_FIELDS:
        return DEFAULT_URLS[field], "default"
    return "", None


def resolve_credentials(field_key: str, field_url: str, settings_col=None):
    """``(key, url)`` for a gateway, resolved independently (panel → env → default)."""
    key, _ = resolve(field_key, settings_col)
    url, _ = resolve(field_url, settings_col)
    return key, url


def set_value(field: str, raw, settings_col=None, admin_id=None) -> dict:
    value = validate_value(field, raw)
    col = _collection(settings_col)
    if col is None:
        raise RuntimeError("No database connection available.")
    get_settings(col)
    col.update_one(
        {"_id": SETTINGS_ID},
        {"$set": {field: value, "updated_at": datetime.utcnow(), "updated_by": admin_id}},
        upsert=True,
    )
    invalidate()
    return get_settings(col, use_cache=False)


def clear_value(field: str, settings_col=None, admin_id=None) -> dict:
    if field not in FIELDS:
        raise ValueError("Unknown gateway field.")
    col = _collection(settings_col)
    if col is None:
        raise RuntimeError("No database connection available.")
    get_settings(col)
    col.update_one(
        {"_id": SETTINGS_ID},
        {"$set": {field: None, "updated_at": datetime.utcnow(), "updated_by": admin_id}},
        upsert=True,
    )
    invalidate()
    return get_settings(col, use_cache=False)


def status_lines(settings_col=None) -> list[tuple[str, str, str, str]]:
    """``[(field, label, masked value, source)]`` for the admin panel."""
    rows = []
    for field, label in FIELDS.items():
        try:
            value, source = resolve(field, settings_col)
        except Exception:  # pragma: no cover
            value, source = "", None
        shown = mask_url(value) if field in URL_FIELDS else mask_value(value)
        rows.append((field, label, shown, source or "not set"))
    return rows


def status(field: str, settings_col=None) -> tuple[str, str, bool]:
    """``(masked value, source label, is_set)`` for one field."""
    try:
        value, source = resolve(field, settings_col)
    except Exception:  # pragma: no cover
        value, source = "", None
    shown = mask_url(value) if field in URL_FIELDS else mask_value(value)
    return shown, (source or "not set"), bool(value)
