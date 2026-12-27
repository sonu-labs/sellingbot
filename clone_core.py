"""Clone store core — slots, per-clone settings, wallet data, pricing, API client.

Nothing here talks to Telegram: this module is pure bookkeeping so both the
clone engine (``clone.py``) and the unit tests can use it without a bot object.

Design rules (owner request):

* a clone is **fully isolated** — its users/orders/deposits/settings live in
  ``clone<n>_*`` collections and the main bot's wallet is never touched;
* the only link to the main bot is **HTTP** — the clone buys stock from the
  public Developer API with an API key the clone owner pastes in his own panel;
* **one user = one clone bot**, and one bot token can only ever run one clone;
* every amount is stored in INR; the display currency is only a view.
"""

from __future__ import annotations

import os
import re
import time
from datetime import datetime, timezone
from typing import Any

import developer_api

# ===================== configuration =====================
SETTINGS_ID = "clone_bots"
DEFAULT_SLOTS = 10
MAX_SLOTS = 50
COUNTRY_PAGE = 20
API_TIMEOUT = 25
INR_PER_USD = 100.0
SELLING_MARKUP = 1.2            # website formula: provider USD × 1.2 × ₹100
DEFAULT_MARKUP = 10.0
DEFAULT_MIN_DEPOSIT = 50.0
DEFAULT_REFERRAL_PERCENT = 2.0
RESTART_TEXT = "✅ Bot Restarted Successfully"

TOKEN_RE = re.compile(r"^\d{5,12}:[A-Za-z0-9_-]{30,}$")

# Which clone every running task belongs to (slot number → CloneApp).
REGISTRY: dict[int, Any] = {}
TASKS: dict[int, Any] = {}
# Why a clone stopped — surfaced in the admin hub so a dead bot is never silent.
LAST_ERROR: dict[int, str] = {}


# ===================== helpers =====================
def _now() -> datetime:
    return datetime.now(timezone.utc)


def money(value) -> str:
    try:
        return f"₹{float(value):,.2f}"
    except (TypeError, ValueError):
        return "₹0.00"


def mask_token(token) -> str:
    """``123456789:AAH…9c3f`` → ``123456789:••••••9c3f``."""
    text = str(token or "").strip()
    if not text:
        return "Not set"
    bot_id, _, secret = text.partition(":")
    if not secret:
        return "••••"
    return f"{bot_id}:••••••{secret[-4:]}"


def mask_secret_key(key) -> str:
    return developer_api.mask_key(key)


def validate_token(raw) -> str:
    token = str(raw or "").strip().strip("\"'")
    if not token:
        raise ValueError("Bot token is empty.")
    if not TOKEN_RE.match(token):
        raise ValueError(
            "This does not look like a bot token. Send the full token from "
            "@BotFather (format: 123456789:AAH…)."
        )
    return token


def _as_user_id(value):
    if value is None:
        return None
    try:
        return int(str(value).strip())
    except (TypeError, ValueError):
        return None


# ===================== pricing =====================
def _price_multiplier(markup: Any) -> float:
    try:
        pct = float(markup)
    except (TypeError, ValueError):
        pct = 0.0
    pct = max(0.0, min(500.0, pct))
    return 1.0 + pct / 100.0


def price_inr(provider_usd, markup: Any = 0.0) -> float:
    """Selling price in ₹ for a raw provider USD cost."""
    try:
        usd = float(provider_usd)
    except (TypeError, ValueError):
        return 0.0
    return round(usd * SELLING_MARKUP * INR_PER_USD * _price_multiplier(markup), 2)


def api_price_inr(api_usd, markup: Any = 0.0) -> float:
    """Price from an API response (already marked up) → ₹ + clone profit %."""
    try:
        usd = float(api_usd)
    except (TypeError, ValueError):
        return 0.0
    return round(usd * INR_PER_USD * _price_multiplier(markup), 2)


def usdt_to_inr(amount) -> float:
    try:
        return round(float(amount) * INR_PER_USD, 2)
    except (TypeError, ValueError):
        return 0.0


def country_rows(countries: dict, markup: Any = 0.0) -> list[dict]:
    """Normalise ``available_countries`` into cheapest-first rows."""
    rows = []
    for code, meta in (countries or {}).items():
        if not isinstance(meta, dict):
            continue
        try:
            qty = int(meta.get("qty") or 0)
        except (TypeError, ValueError):
            qty = 0
        price = price_inr(meta.get("price"), markup)
        if qty <= 0 or price <= 0:
            continue
        rows.append({
            "code": str(meta.get("code") or code).upper(),
            "name": str(meta.get("name") or code),
            "qty": qty,
            "price": price,
        })
    rows.sort(key=lambda r: (r["price"], r["name"]))
    return rows


# ===================== master config (main bot side) =====================
def _defaults() -> dict:
    return {
        "_id": SETTINGS_ID,
        "api_base": None,
        "markup": DEFAULT_MARKUP,
        "slots": {},
        "updated_at": None,
        "updated_by": None,
    }


_CACHE: dict[str, tuple[float, dict]] = {}
_CACHE_TTL = 3.0


def invalidate() -> None:
    _CACHE.clear()


def get_config(settings_col, *, cache: bool = True) -> dict:
    if cache:
        hit = _CACHE.get("doc")
        if hit and time.time() - hit[0] < _CACHE_TTL:
            return hit[1]
    doc = None
    try:
        doc = settings_col.find_one({"_id": SETTINGS_ID})
    except Exception:
        doc = None
    if not doc:
        fresh = _defaults()
        try:
            settings_col.insert_one(dict(fresh, slots={}))
        except Exception:
            pass
        doc = fresh
    doc = dict(doc)
    doc.setdefault("slots", {})
    for key, value in _defaults().items():
        if key not in doc:
            doc[key] = value
    _CACHE["doc"] = (time.time(), doc)
    return doc


def api_base(settings_col) -> str:
    base = str(get_config(settings_col).get("api_base") or "").strip()
    return base or developer_api.base_url()


def default_markup(settings_col) -> float:
    try:
        return float(get_config(settings_col).get("markup") or DEFAULT_MARKUP)
    except (TypeError, ValueError):
        return DEFAULT_MARKUP


PROFIT_FIELDS = {1: "profit_s1", 2: "profit_s2"}


def effective_profit(cfg: dict, server: int, fallback: float = 0.0) -> float:
    """Profit % for one server: its own field, then ``markup``, then ``fallback``.

    The clone owner sets **two separate** profit numbers (Server 1 and Server 2).
    A clone that never touched them keeps the old single ``markup`` value, so no
    existing bot changes its prices after the upgrade.
    """
    cfg = cfg or {}
    for key in (PROFIT_FIELDS.get(int(server), ""), "markup"):
        if not key:
            continue
        value = cfg.get(key)
        if value is None or value == "":
            continue
        try:
            return max(0.0, float(value))
        except (TypeError, ValueError):
            continue
    try:
        return max(0.0, float(fallback or 0.0))
    except (TypeError, ValueError):
        return 0.0


# ===================== the main store's own wallet =====================
MAIN_USERS_COLLECTION = "users"


def main_store_user(db, owner_id):
    """The clone owner's account **in the main store bot**."""
    uid = _as_user_id(owner_id)
    if db is None or uid is None:
        return None
    try:
        return db[MAIN_USERS_COLLECTION].find_one({"_id": uid})
    except Exception:
        return None


def main_store_balance(db, owner_id) -> float:
    """How much money the clone owner still has in the main store bot."""
    doc = main_store_user(db, owner_id) or {}
    try:
        return round(float(doc.get("balance") or 0), 2)
    except (TypeError, ValueError):
        return 0.0


def main_store_debit(db, owner_id, amount) -> bool:
    """Atomic debit from the clone owner's **main store** wallet.

    ``False`` means the owner does not have enough money there, so the clone
    must not sell — the buyer sees “purchase failed, contact support”.
    """
    uid = _as_user_id(owner_id)
    try:
        amount = round(float(amount), 2)
    except (TypeError, ValueError):
        return False
    if db is None or uid is None or amount <= 0:
        return False
    result = db[MAIN_USERS_COLLECTION].update_one(
        {"_id": uid, "balance": {"$gte": amount}},
        {"$inc": {"balance": -amount}},
    )
    return bool(getattr(result, "modified_count", 0))


def main_store_credit(db, owner_id, amount) -> float:
    """Credit back the clone owner's main store wallet (rollback / refund)."""
    uid = _as_user_id(owner_id)
    try:
        amount = round(float(amount), 2)
    except (TypeError, ValueError):
        return main_store_balance(db, owner_id)
    if db is None or uid is None or amount <= 0:
        return main_store_balance(db, owner_id)
    db[MAIN_USERS_COLLECTION].update_one(
        {"_id": uid},
        {"$inc": {"balance": amount}},
        upsert=True,
    )
    return main_store_balance(db, owner_id)


def set_api_base(settings_col, base, admin_id=None) -> str:
    value = validate_api_base(base)
    settings_col.update_one(
        {"_id": SETTINGS_ID},
        {"$set": {"api_base": value, "updated_at": _now(), "updated_by": admin_id}},
        upsert=True,
    )
    invalidate()
    return value


def set_default_markup(settings_col, markup) -> float:
    try:
        value = float(str(markup).replace("%", "").strip())
    except (TypeError, ValueError):
        raise ValueError("Profit percentage must be a number (for example 15).")
    if value < 0 or value > 500:
        raise ValueError("Profit percentage must be between 0 and 500.")
    settings_col.update_one(
        {"_id": SETTINGS_ID},
        {"$set": {"markup": value, "updated_at": _now()}},
        upsert=True,
    )
    invalidate()
    return value


def validate_api_key(raw) -> str:
    value = str(raw or "").strip().strip("\"'")
    if len(value) < 6:
        raise ValueError("That API key is too short.")
    if any(ch.isspace() for ch in value):
        raise ValueError("The API key must not contain spaces.")
    return value


def validate_api_base(raw) -> str:
    value = str(raw or "").strip().rstrip("/")
    if not value.startswith(("http://", "https://")):
        raise ValueError("Send the full URL, starting with https://.")
    return value


# ===================== slots =====================
def slots_count() -> int:
    try:
        wanted = int(os.getenv("CLONE_SLOTS", str(DEFAULT_SLOTS)))
    except (TypeError, ValueError):
        wanted = DEFAULT_SLOTS
    return max(1, min(wanted, MAX_SLOTS))


def env_token(n: int) -> str:
    return str(os.getenv(f"CLONE_BOT_TOKEN{n}", "") or "").strip()


def slot_numbers(settings_col=None) -> list[int]:
    """Every slot number in use: the env range plus any higher saved slot."""
    top = slots_count()
    if settings_col is not None:
        try:
            saved = get_config(settings_col).get("slots") or {}
        except Exception:
            saved = {}
        for key, value in saved.items():
            if not str(key).isdigit():
                continue
            if isinstance(value, dict) and str(value.get("token") or "").strip():
                top = max(top, int(key))
    return list(range(1, min(top, MAX_SLOTS) + 1))


def slot_config(settings_col, n: int) -> dict:
    """Resolved slot: panel value first, then ``CLONE_BOT_TOKEN<n>`` env."""
    n = int(n)
    doc = get_config(settings_col)
    saved = dict((doc.get("slots") or {}).get(str(n)) or {})
    token = str(saved.get("token") or "").strip()
    source = "panel" if token else None
    if not token:
        token = env_token(n)
        source = "env" if token else None
    owner = saved.get("owner_id")
    if owner is None and token:
        env_owner = str(os.getenv(f"CLONE_OWNER{n}", "") or "").strip()
        if env_owner.isdigit():
            owner = int(env_owner)
    return {
        "slot": n,
        "token": token,
        "token_source": source,
        "owner_id": _as_user_id(owner),
        "username": str(saved.get("username") or ""),
        "enabled": bool(saved.get("enabled", bool(token))),
        "markup": saved.get("markup"),
        "created_at": saved.get("created_at"),
        "running": n in REGISTRY,
    }


def all_slots(settings_col) -> list[dict]:
    return [slot_config(settings_col, n) for n in slot_numbers(settings_col)]


def owner_slot(settings_col, user_id) -> int | None:
    """The slot owned by ``user_id`` (one clone per user), if any."""
    wanted = _as_user_id(user_id)
    if wanted is None:
        return None
    for slot in all_slots(settings_col):
        if slot["owner_id"] == wanted and slot["token"]:
            return int(slot["slot"])
    return None


def token_in_use(settings_col, token: str, *, ignore_slot=None) -> int | None:
    for slot in all_slots(settings_col):
        if ignore_slot is not None and int(slot["slot"]) == int(ignore_slot):
            continue
        if slot["token"] and slot["token"] == token:
            return int(slot["slot"])
    return None


def next_free_slot(settings_col) -> int | None:
    numbers = slot_numbers(settings_col)
    for n in numbers:
        if not slot_config(settings_col, n)["token"]:
            return n
    if len(numbers) < MAX_SLOTS:
        return max(numbers) + 1 if numbers else 1
    return None


def save_slot(settings_col, n: int, *, token=None, owner_id=None, username=None,
              enabled=None, markup=None) -> dict:
    n = int(n)
    if n < 1 or n > MAX_SLOTS:
        raise ValueError("That clone slot is not available.")
    doc = get_config(settings_col)
    slots = dict(doc.get("slots") or {})
    slot = dict(slots.get(str(n)) or {})
    if token is not None:
        slot["token"] = validate_token(token)
        slot["created_at"] = _now()
    if owner_id is not None:
        slot["owner_id"] = _as_user_id(owner_id)
        if slot["owner_id"] is None:
            raise ValueError("Owner id must be a numeric Telegram ID.")
    if username is not None:
        slot["username"] = str(username).lstrip("@")
    if enabled is not None:
        slot["enabled"] = bool(enabled)
    if markup is not None:
        try:
            slot["markup"] = float(markup)
        except (TypeError, ValueError):
            raise ValueError("Profit percentage must be a number.")
    slots[str(n)] = slot
    settings_col.update_one(
        {"_id": SETTINGS_ID},
        {"$set": {"slots": slots, "updated_at": _now()}},
        upsert=True,
    )
    invalidate()
    return slot_config(settings_col, n)


def delete_slot(settings_col, n: int) -> None:
    n = int(n)
    doc = get_config(settings_col)
    slots = dict(doc.get("slots") or {})
    slots.pop(str(n), None)
    settings_col.update_one(
        {"_id": SETTINGS_ID},
        {"$set": {"slots": slots, "updated_at": _now()}},
        upsert=True,
    )
    invalidate()


def disconnect_slot(settings_col, n: int) -> None:
    """Disconnect a clone: the token/slot disappears, the owner's data stays.

    A user who disconnects can create a new bot later; it starts with exactly
    the same users, balances, orders and settings, because all of that is keyed
    by his Telegram id (see :func:`owner_collections`).
    """
    delete_slot(settings_col, n)


def assign_slot(settings_col, n: int, *, token, owner_id, username="") -> dict:
    """Bind ``token`` to slot ``n`` for ``owner_id`` with the one-clone rule."""
    token = validate_token(token)
    owner = _as_user_id(owner_id)
    if owner is None or owner <= 0:
        raise ValueError("Owner id must be a numeric Telegram ID.")
    other = owner_slot(settings_col, owner)
    if other is not None and int(other) != int(n):
        raise ValueError(
            f"This user already owns Clone #{other} — one user can create only "
            "one clone bot. Use Set Owner to give this slot to somebody else."
        )
    clash = token_in_use(settings_col, token, ignore_slot=n)
    if clash is not None:
        raise ValueError(f"This token is already used by Clone #{clash}.")
    return save_slot(settings_col, n, token=token, owner_id=owner,
                     username=username, enabled=True)


def create_clone(settings_col, user_id, token, *, username="") -> int:
    """Register a brand-new clone for ``user_id``; returns its slot number."""
    token = validate_token(token)
    if owner_slot(settings_col, user_id) is not None:
        raise ValueError(
            "You already created your clone bot — one user can create only one."
        )
    if token_in_use(settings_col, token) is not None:
        raise ValueError("This token is already used by another clone.")
    slot = next_free_slot(settings_col)
    if slot is None:
        raise ValueError("No clone slot is free right now. Please contact support.")
    assign_slot(settings_col, slot, token=token, owner_id=user_id, username=username)
    return int(slot)


# ===================== per-owner collections =====================
def owner_collections(db, owner_id) -> dict:
    """Collections that belong to one **owner**, not to one bot.

    The data follows the Telegram id of the person who created the bot, so a
    new token (or a stopped / disconnected bot) always finds the same users,
    balances, orders, deposits and settings again. Nothing here is ever deleted
    by stop or disconnect — only a live bot is taken away.
    """
    prefix = f"clone_u{int(owner_id)}_"
    return {
        "users": db[prefix + "users"],
        "orders": db[prefix + "orders"],
        "deposits": db[prefix + "deposits"],
        "settings": db[prefix + "settings"],
        # SMM orders / settings of this clone: the clone's own checker polls
        # them and the main store's SMM screens never mix them with store data.
        "smm_orders": db[prefix + "smm_orders"],
        "smm_settings": db[prefix + "smm_settings"],
    }


def clone_collections(db, n: int, owner_id=None) -> dict:
    """Owner-scoped collections; a slot-only clone (env / no owner) stays per slot."""
    if _as_user_id(owner_id):
        return owner_collections(db, owner_id)
    prefix = f"clone{int(n)}_"
    return {
        "users": db[prefix + "users"],
        "orders": db[prefix + "orders"],
        "deposits": db[prefix + "deposits"],
        "settings": db[prefix + "settings"],
        "smm_orders": db[prefix + "smm_orders"],
        "smm_settings": db[prefix + "smm_settings"],
    }


def migrate_slot_data(db, settings_col, n) -> bool:
    """Move a legacy per-slot clone into its owner's data space (once).

    Earlier builds stored everything under ``clone<n>_*``. After the move to
    owner-scoped collections that data would look lost, so every document is
    copied over once — balances, orders and deposits included. Idempotent: it
    only runs while the owner's collections are still empty.
    """
    if db is None or settings_col is None:
        return False
    try:
        owner = slot_config(settings_col, n).get("owner_id")
        if not _as_user_id(owner):
            return False
        target = owner_collections(db, owner)
        if len(list(target["users"].find({}))) or len(list(target["orders"].find({}))):
            return False
        prefix = f"clone{int(n)}_"
        moved = False
        for name, col in target.items():
            legacy = db[prefix + name]
            for doc in legacy.find({}):
                if not isinstance(doc, dict) or "_id" not in doc:
                    continue
                col.update_one({"_id": doc["_id"]}, {"$set": dict(doc)}, upsert=True)
                moved = True
        if moved:
            invalidate()
        return moved
    except Exception:
        return False


def clone_stats(db, n: int, owner_id=None) -> dict:
    """Live totals for one clone: users, orders, sales, recharges, codes."""
    stats = {"users": 0, "orders": 0, "sales": 0.0, "deposits": 0.0, "codes": 0,
             "pending_deposits": 0, "balances": 0.0, "smm_orders": 0,
             "smm_sales": 0.0}
    if db is None or n is None:
        return stats
    try:
        cols = clone_collections(db, n, owner_id)
        users = list(cols["users"].find({}))
        stats["users"] = len(users)
        for doc in users:
            try:
                stats["balances"] += float(doc.get("balance") or 0)
            except (TypeError, ValueError):
                pass
        for doc in cols["orders"].find({}):
            stats["orders"] += 1
            try:
                stats["sales"] += float(doc.get("price") or 0)
            except (TypeError, ValueError):
                pass
            if doc.get("code"):
                stats["codes"] += 1
        # Social Media Services sold by this clone (its own shelf).
        try:
            for doc in cols["smm_orders"].find({}):
                stats["smm_orders"] += 1
                try:
                    stats["smm_sales"] += float(doc.get("price") or 0)
                except (TypeError, ValueError):
                    pass
        except Exception:
            pass
        for doc in cols["deposits"].find({}):
            status = str(doc.get("status") or "")
            if status == "approved":
                try:
                    stats["deposits"] += float(doc.get("amount") or 0)
                except (TypeError, ValueError):
                    pass
            elif status == "pending":
                stats["pending_deposits"] += 1
    except Exception as exc:               # a broken clone must not break the panel
        stats["error"] = str(exc)[:120]
    stats["sales"] = round(stats["sales"], 2)
    stats["deposits"] = round(stats["deposits"], 2)
    stats["balances"] = round(stats["balances"], 2)
    stats["smm_sales"] = round(stats["smm_sales"], 2)
    return stats


CLONE_SETTINGS_ID = "settings"

CLONE_DEFAULTS = {
    "_id": CLONE_SETTINGS_ID,
    # branding
    "bot_name": None,
    "support": None,
    "sales_channel": None,
    "admin_channel": None,
    "updates_channel": None,           # handle shown on public cards
    # stock API — the endpoint is fixed by the main store and never editable
    "api_key": None,
    # business
    "markup": None,                    # legacy / fallback profit for both servers
    "profit_s1": None,                 # Server 1 (Main Server) profit %
    "profit_s2": None,                 # Server 2 (Good Quality) profit %
    "min_deposit": DEFAULT_MIN_DEPOSIT,
    "referral_percent": DEFAULT_REFERRAL_PERCENT,
    "maintenance": False,
    "started_once": False,
    # payments — every provider is per clone (the owner's own account)
    "fampay_key": None,
    "fampay_upi": None,
    "fampay_name": None,
    "fampay_qr_file_id": None,
    "binance_key": None,
    "binance_secret": None,
    "oxapay_key": None,
    "manual_upi_id": None,
    "manual_upi_name": None,
    "manual_upi_qr": None,
    # bookkeeping
    "created_at": None,
    "updated_at": None,
}

SECRET_FIELDS = {
    "api_key", "fampay_key", "binance_key", "binance_secret", "oxapay_key",
}


def clone_settings(col) -> dict:
    doc = None
    try:
        doc = col.find_one({"_id": CLONE_SETTINGS_ID})
    except Exception:
        doc = None
    if not doc:
        fresh = dict(CLONE_DEFAULTS, created_at=_now())
        try:
            col.insert_one(dict(fresh))
        except Exception:
            pass
        return fresh
    doc = dict(doc)
    for key, value in CLONE_DEFAULTS.items():
        doc.setdefault(key, value)
    return doc


def update_clone_settings(col, **changes) -> dict:
    if not changes:
        return clone_settings(col)
    clone_settings(col)                      # make sure the doc exists
    col.update_one(
        {"_id": CLONE_SETTINGS_ID},
        {"$set": {**changes, "updated_at": _now()}},
        upsert=True,
    )
    return clone_settings(col)


def set_clone_api_key(col, key) -> str:
    value = validate_api_key(key)
    update_clone_settings(col, api_key=value)
    return value


# ===================== wallet =====================
def get_or_create_clone_user(col, user_id: int, username: str | None = None,
                             first_name: str | None = None) -> dict:
    doc = col.find_one({"_id": user_id})
    changes = {}
    if username and (doc or {}).get("username") != username:
        changes["username"] = username
    if first_name and (doc or {}).get("first_name") != first_name:
        changes["first_name"] = first_name
    if doc:
        if changes:
            col.update_one({"_id": user_id}, {"$set": changes})
            doc = dict(doc, **changes)
        return doc
    fresh = {
        "_id": user_id,
        "username": username or "",
        "first_name": first_name or "",
        "balance": 0.0,
        "language": None,
        "currency": "INR",
        "joined_at": _now(),
        "banned": False,
        "referred_by": None,
        "referrals": 0,
        "earned": 0.0,
    }
    col.insert_one(dict(fresh))
    return fresh


def credit_balance(col, user_id: int, amount: float) -> float:
    doc = col.find_one({"_id": user_id}) or {"balance": 0.0}
    new_balance = round(float(doc.get("balance", 0.0)) + float(amount), 2)
    col.update_one({"_id": user_id}, {"$set": {"balance": new_balance}}, upsert=True)
    return new_balance


def cut_balance(col, user_id: int, amount: float) -> tuple[float, float]:
    """Owner-side deduction — never leaves a user below zero.

    Returns ``(cut, remaining)``. Raises ``ValueError`` for a bad amount or an
    unknown user, so the panel can show the owner exactly what went wrong.
    """
    try:
        amount = round(float(amount), 2)
    except (TypeError, ValueError):
        raise ValueError("Send a valid amount.")
    if amount <= 0:
        raise ValueError("Amount must be greater than zero.")
    uid = _as_user_id(user_id)
    if uid is None:
        raise ValueError("Send a numeric Telegram user ID.")
    doc = col.find_one({"_id": uid})
    if not doc:
        raise ValueError("No user with this ID has started the bot.")
    balance = round(float(doc.get("balance") or 0), 2)
    if balance <= 0:
        raise ValueError("This user has no balance to cut.")
    cut = round(min(balance, amount), 2)
    if not debit_balance(col, uid, cut):
        raise ValueError("The balance changed — please try again.")
    return cut, round(balance - cut, 2)


def debit_balance(col, user_id: int, amount: float) -> bool:
    """Atomic debit; returns ``False`` when the balance is too low."""
    result = col.update_one(
        {"_id": user_id, "balance": {"$gte": amount}},
        {"$inc": {"balance": -amount}},
    )
    return bool(getattr(result, "modified_count", 0))


def transfer_balance(col, from_id: int, to_id: int, amount: float) -> tuple[bool, str]:
    """Move wallet money between two users of the same clone."""
    from_id, to_id = int(from_id), int(to_id)
    try:
        amount = round(float(amount), 2)
    except (TypeError, ValueError):
        return False, "Send a valid amount."
    if amount <= 0:
        return False, "Amount must be greater than zero."
    if from_id == to_id:
        return False, "You cannot transfer to your own account."
    target = col.find_one({"_id": to_id})
    if not target:
        return False, "Receiver not found — the ID must have started this bot."
    try:
        minimum = float(TRANSFER_MIN)
    except NameError:                      # pragma: no cover - constant always set
        minimum = 1.0
    if amount < minimum:
        return False, f"Minimum transfer is {money(minimum)}."
    if not debit_balance(col, from_id, amount):
        return False, "Insufficient balance."
    try:
        credit_balance(col, to_id, amount)
    except Exception:
        credit_balance(col, from_id, amount)          # roll back
        return False, "Transfer failed, please try again."
    return True, f"{money(amount)} transferred successfully."


TRANSFER_MIN = 1.0


# ===================== referral =====================
def referral_link(bot_username: str, user_id: int) -> str:
    handle = str(bot_username or "").lstrip("@")
    if not handle:
        return ""
    return f"https://t.me/{handle}?start=ref_{int(user_id)}"


def apply_referral(col, new_user_id: int, referrer_id, percent: float,
                   deposit_amount: float) -> float:
    """Credit ``percent`` of a deposit to the referrer; returns the bonus."""
    try:
        percent = max(0.0, min(50.0, float(percent)))
        deposit_amount = float(deposit_amount)
    except (TypeError, ValueError):
        return 0.0
    referrer = _as_user_id(referrer_id)
    if not referrer or referrer == int(new_user_id) or deposit_amount <= 0 or percent <= 0:
        return 0.0
    if not col.find_one({"_id": referrer}):
        return 0.0
    bonus = round(deposit_amount * percent / 100.0, 2)
    if bonus <= 0:
        return 0.0
    credit_balance(col, referrer, bonus)
    col.update_one({"_id": referrer}, {"$inc": {"earned": bonus}}, upsert=True)
    return bonus


def register_referral(col, new_user_id: int, referrer_id) -> bool:
    referrer = _as_user_id(referrer_id)
    if not referrer or referrer == int(new_user_id):
        return False
    user = col.find_one({"_id": int(new_user_id)}) or {}
    if user.get("referred_by"):
        return False
    if not col.find_one({"_id": referrer}):
        return False
    col.update_one({"_id": int(new_user_id)}, {"$set": {"referred_by": referrer}})
    col.update_one({"_id": referrer}, {"$inc": {"referrals": 1}}, upsert=True)
    return True


# ===================== main API client =====================
class ApiError(Exception):
    """Raised when the store API answers with ``status: error``."""


# Some deployments sit behind Cloudflare / a bare ``requests`` user agent gets
# blocked or answered with a redirect (``/api/v1`` → ``/api/v1/``), which used to
# look like "the key is wrong" in the owner panel. A normal browser-looking UA
# plus redirect following keeps the API call working in every case.
API_HEADERS = {
    "User-Agent": ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                   "(KHTML, like Gecko) Chrome/124.0 Safari/537.36 TGAStore"),
    "Accept": "application/json, text/plain, */*",
    "Accept-Language": "en-US,en;q=0.9",
}


def api_request(base: str, key: str, action: str, **params) -> dict:
    """Call ``<base>?action=…&apiKey=…`` and return the JSON body."""
    import requests

    if not key:
        raise ApiError("The stock API key is not set — open /admin → 🔑 API & Stock.")
    query = {"action": action, "apiKey": key}
    query.update({k: v for k, v in params.items() if v not in (None, "")})
    try:
        response = requests.get(base, params=query, timeout=API_TIMEOUT,
                                headers=API_HEADERS, allow_redirects=True)
        if not 200 <= response.status_code < 300:
            raise ApiError(f"The stock API rejected the request (HTTP "
                           f"{response.status_code}).")
        payload = response.json()
    except ApiError:
        raise
    except ValueError as exc:
        raise ApiError(f"The API answered with invalid data: {exc}") from exc
    except requests.RequestException:
        raise ApiError("Could not reach the stock API.") from None
    if not isinstance(payload, dict):
        raise ApiError("The API answered with invalid data.")
    if str(payload.get("status", "")).lower() == "error":
        raise ApiError(str(payload.get("message") or "API error"))
    return payload


def api_countries(base: str, key: str, markup: Any = 0.0) -> list[dict]:
    payload = api_request(base, key, "available_countries")
    return country_rows(payload.get("countries") or {}, markup)


def api_buy(base: str, key: str, country_code: str) -> dict:
    return api_request(base, key, "getNumber", country_code=country_code)


def api_code(base: str, key: str, number: str) -> dict:
    return api_request(base, key, "getCode", number=number)


def reason_short(message: str) -> str:
    """Trim an API error to something an owner can read."""
    text = " ".join(str(message or "").split())
    return text[:120] or "Service is busy, please try again."
