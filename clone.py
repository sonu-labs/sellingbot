"""Clone bots — a buyer can run their *own* store bot on their own token.

A clone is a complete, independent store bot:

* **its own token** — stored per slot (`CLONE_BOT_TOKEN1`, `CLONE_BOT_TOKEN2`,
  `CLONE_BOT_TOKEN3` … env fallback, or set from the panel and stored in
  MongoDB), started as a second polling task inside the same worker;
* **its own data** — collections are namespaced `clone<n>_users`,
  `clone<n>_orders`, `clone<n>_deposits`, `clone<n>_settings`; a clone never
  touches the main bot's users, orders or wallet;
* **the owner is the admin** — whoever registers the token owns that bot and can
  open `/admin` inside it: API key + endpoint, profit percentage (markup),
  channels, support, manual UPI/Cwallet details, maintenance. **One user can
  create exactly one clone bot**;
* **created from the main bot** — the user taps *My Own Bot* in the main bot,
  sends a BotFather token and his clone starts immediately; running state
  (start / restart / stop / delete) is managed **only** from the main bot's
  admin panel, which also shows every clone with its live user + sales totals;
* **restart notice** — when the worker restarts, every clone messages its owner
  a short ``Bot Restarted Successfully``;
* **stock comes from the main API** — the clone buys through the public
  developer API (`<api_base>?action=…`) with an API key the main bot's admin
  sets once in **🖤 Clone Bots → 🔑 Master API Key**. No database link, no
  shared code path: only HTTP + a key.

Payments inside a clone stay **manual approval** (UPI QR / UPI ID / Cwallet ID):
the buyer sends the amount + UTR, the clone owner taps ✅ Approve.

Clone user menu (same layout as the main bot)::

    ✈️ Buy Telegram Account
    💳 Recharge | 👤 Account
    ➕ More     | 👨‍💻 Support

Tapping **Buy Telegram Account** goes straight to the country list — no server
picker — because a clone only sells Server 2 stock.
"""

from __future__ import annotations

import asyncio
import logging
import os
import re
import time
from datetime import datetime, timezone
from html import escape
from typing import Any, Callable

import requests

from aiogram import Bot, Dispatcher, F
from aiogram.client.default import DefaultBotProperties
from aiogram.filters import Command, StateFilter
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.fsm.storage.memory import MemoryStorage
from aiogram.types import (
    CallbackQuery,
    CopyTextButton,
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    Message,
)
from aiogram.utils.keyboard import InlineKeyboardBuilder

import country_flags
import developer_api
import sales_log
from rich_messages import (
    API_DOCS_EMOJI_ID,
    TELEGRAM_EMOJI_ID,
    RichBot,
    premium_button,
    safe_edit_or_send,
    tg_icon,
)

logger = logging.getLogger("clone")

# ===================== configuration =====================
SETTINGS_ID = "clone_bots"
DEFAULT_SLOTS = 10
MAX_SLOTS = 50
RESTART_TEXT = "✅ Bot Restarted Successfully"
COUNTRY_PAGE = 20
API_TIMEOUT = 25
INR_PER_USD = 100.0
SELLING_MARKUP = 1.2
DEFAULT_MARKUP = 10.0
DEFAULT_MIN_DEPOSIT = 50.0

TOKEN_RE = re.compile(r"^\d{5,12}:[A-Za-z0-9_-]{30,}$")

# Which clone every running task belongs to (slot number → CloneApp).
REGISTRY: dict[int, "CloneApp"] = {}
TASKS: dict[int, asyncio.Task] = {}
# Why a clone stopped (shown in the admin hub so a dead bot is never silent).
LAST_ERROR: dict[int, str] = {}


def slots_count() -> int:
    """How many clone slots this deployment offers (default 3)."""
    try:
        wanted = int(os.getenv("CLONE_SLOTS", str(DEFAULT_SLOTS)))
    except (TypeError, ValueError):
        wanted = DEFAULT_SLOTS
    return max(1, min(wanted, MAX_SLOTS))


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


def env_token(n: int) -> str:
    return str(os.getenv(f"CLONE_BOT_TOKEN{n}", "") or "").strip()


# ===================== helpers =====================
def mask_token(token) -> str:
    """``123456789:AAH…9c3f`` → ``123456789:••••••9c3f``."""
    text = str(token or "").strip()
    if not text:
        return "Not set"
    bot_id, _, secret = text.partition(":")
    if not secret:
        return "••••"
    return f"{bot_id}:••••••{secret[-4:]}"


def validate_token(raw) -> str:
    token = str(raw or "").strip().strip("\"'")
    if not token:
        raise ValueError("Bot token khali hai.")
    if not TOKEN_RE.match(token):
        raise ValueError(
            "Ye token sahi nahi lag raha. BotFather se poora token bhejo "
            "(format: 123456789:AAH...)."
        )
    return token


def _price_multiplier(markup: Any) -> float:
    try:
        pct = float(markup)
    except (TypeError, ValueError):
        pct = 0.0
    pct = max(0.0, min(500.0, pct))
    return 1.0 + pct / 100.0


def price_inr(provider_usd, markup: Any = 0.0) -> float:
    """Clone selling price in ₹ for a provider USD price."""
    try:
        usd = float(provider_usd)
    except (TypeError, ValueError):
        return 0.0
    return round(usd * SELLING_MARKUP * INR_PER_USD * _price_multiplier(markup), 2)


def api_price_inr(api_usd, markup: Any = 0.0) -> float:
    """Price from an API response (already marked up) → ₹ + clone markup."""
    try:
        usd = float(api_usd)
    except (TypeError, ValueError):
        return 0.0
    return round(usd * INR_PER_USD * _price_multiplier(markup), 2)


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


def money(value) -> str:
    try:
        return f"₹{float(value):,.2f}"
    except (TypeError, ValueError):
        return "₹0.00"


def _now() -> datetime:
    return datetime.now(timezone.utc)


def mask_secret_key(key) -> str:
    return developer_api.mask_key(key)


# ===================== settings document =====================
def _defaults() -> dict:
    return {
        "_id": SETTINGS_ID,
        "api_key": None,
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


def master_api_key(settings_col) -> str:
    return str(get_config(settings_col).get("api_key") or "").strip()


def api_base(settings_col) -> str:
    base = str(get_config(settings_col).get("api_base") or "").strip()
    return base or developer_api.base_url()


def default_markup(settings_col) -> float:
    try:
        return float(get_config(settings_col).get("markup") or DEFAULT_MARKUP)
    except (TypeError, ValueError):
        return DEFAULT_MARKUP


def _as_user_id(value):
    """Telegram ids are numeric; anything else becomes ``None``."""
    if value is None:
        return None
    try:
        return int(str(value).strip())
    except (TypeError, ValueError):
        return None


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
    """First slot without a token, or a fresh one while under ``MAX_SLOTS``."""
    numbers = slot_numbers(settings_col)
    for n in numbers:
        if not slot_config(settings_col, n)["token"]:
            return n
    if len(numbers) < MAX_SLOTS:
        return max(numbers) + 1 if numbers else 1
    return None


def assign_slot(settings_col, n: int, *, token, owner_id, username="") -> dict:
    """Bind ``token`` to slot ``n`` for ``owner_id`` with the one-clone rule."""
    token = validate_token(token)
    owner = _as_user_id(owner_id)
    if owner is None or owner <= 0:
        raise ValueError("Owner ka Telegram ID number hona chahiye.")
    other = owner_slot(settings_col, owner)
    if other is not None and int(other) != int(n):
        raise ValueError(
            f"Ye user ka clone already hai (Clone #{other}) — "
            "1 user sirf 1 clone bot bana sakta hai. "
            "Pehle 👤 Set Owner se alag owner do."
        )
    clash = token_in_use(settings_col, token, ignore_slot=n)
    if clash is not None:
        raise ValueError(f"Ye token already Clone #{clash} me lag chuka hai.")
    return save_slot(settings_col, n, token=token, owner_id=owner,
                     username=username, enabled=True)


def create_clone(settings_col, user_id, token, *, username="") -> int:
    """Register a brand-new clone for ``user_id``; returns its slot number."""
    token = validate_token(token)
    if owner_slot(settings_col, user_id) is not None:
        raise ValueError("Aapka clone bot already bana hua hai — 1 user sirf 1 clone bana sakta hai.")
    if token_in_use(settings_col, token) is not None:
        raise ValueError("Ye token pehle se kisi clone me lag chuka hai.")
    slot = next_free_slot(settings_col)
    if slot is None:
        raise ValueError("Abhi koi clone slot free nahi hai. Support se contact karo.")
    assign_slot(settings_col, slot, token=token, owner_id=user_id, username=username)
    return int(slot)


def clone_stats(db, n: int) -> dict:
    """Live totals for one clone: users, orders, sales, deposits."""
    stats = {"users": 0, "orders": 0, "sales": 0.0, "deposits": 0.0, "codes": 0}
    if db is None:
        return stats
    try:
        cols = clone_collections(db, n)
        stats["users"] = len(list(cols["users"].find({})))
        for doc in cols["orders"].find({}):
            stats["orders"] += 1
            try:
                stats["sales"] += float(doc.get("price") or 0)
            except (TypeError, ValueError):
                pass
            if doc.get("code"):
                stats["codes"] += 1
        for doc in cols["deposits"].find({"status": "approved"}):
            if str(doc.get("status") or "approved") != "approved":
                continue
            try:
                stats["deposits"] += float(doc.get("amount") or 0)
            except (TypeError, ValueError):
                pass
    except Exception as exc:               # a broken clone must not break the panel
        logger.warning("clone %s stats failed: %r", n, exc)
    stats["sales"] = round(stats["sales"], 2)
    stats["deposits"] = round(stats["deposits"], 2)
    return stats


def save_slot(settings_col, n: int, *, token=None, owner_id=None, username=None,
              enabled=None, markup=None) -> dict:
    n = int(n)
    if n < 1 or n > MAX_SLOTS:
        raise ValueError("Ye clone slot available nahi hai.")
    doc = get_config(settings_col)
    slots = dict(doc.get("slots") or {})
    slot = dict(slots.get(str(n)) or {})
    if token is not None:
        slot["token"] = validate_token(token)
        slot["created_at"] = _now()
    if owner_id is not None:
        try:
            slot["owner_id"] = int(owner_id)
        except (TypeError, ValueError):
            raise ValueError("Owner ka Telegram ID number hona chahiye.")
    if username is not None:
        slot["username"] = str(username).lstrip("@")
    if enabled is not None:
        slot["enabled"] = bool(enabled)
    if markup is not None:
        try:
            slot["markup"] = float(markup)
        except (TypeError, ValueError):
            raise ValueError("Markup ek number hona chahiye (%).")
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


def set_master_api_key(settings_col, key, admin_id=None) -> str:
    value = str(key or "").strip().strip("\"'")
    if len(value) < 6:
        raise ValueError("API key bahut chhoti hai.")
    if any(ch.isspace() for ch in value):
        raise ValueError("Key me space nahi hona chahiye.")
    settings_col.update_one(
        {"_id": SETTINGS_ID},
        {"$set": {"api_key": value, "updated_at": _now(), "updated_by": admin_id}},
        upsert=True,
    )
    invalidate()
    return value


def set_api_base(settings_col, base, admin_id=None) -> str:
    value = str(base or "").strip().rstrip("/")
    if not value.startswith(("http://", "https://")):
        raise ValueError("Poora URL bhejo (https:// se shuru).")
    settings_col.update_one(
        {"_id": SETTINGS_ID},
        {"$set": {"api_base": value, "updated_at": _now(), "updated_by": admin_id}},
        upsert=True,
    )
    invalidate()
    return value


# ===================== clone data (isolated) =====================
def clone_collections(db, n: int) -> dict:
    """Per-clone collections — a clone never sees main-bot data."""
    prefix = f"clone{int(n)}_"
    return {
        "users": db[prefix + "users"],
        "orders": db[prefix + "orders"],
        "deposits": db[prefix + "deposits"],
        "settings": db[prefix + "settings"],
    }


CLONE_SETTINGS_ID = "settings"

CLONE_DEFAULTS = {
    "_id": CLONE_SETTINGS_ID,
    "api_key": None,
    "api_base": None,
    "started_once": False,
    "sales_channel": None,
    "admin_channel": None,
    "support": None,
    "upi_id": None,
    "upi_name": None,
    "upi_qr_file_id": None,
    "cwallet_id": None,
    "markup": None,
    "maintenance": False,
    "min_deposit": DEFAULT_MIN_DEPOSIT,
    "updated_at": None,
}


def clone_settings(col) -> dict:
    doc = None
    try:
        doc = col.find_one({"_id": CLONE_SETTINGS_ID})
    except Exception:
        doc = None
    if not doc:
        fresh = dict(CLONE_DEFAULTS)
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


def validate_api_key(raw) -> str:
    value = str(raw or "").strip().strip("\"'")
    if len(value) < 6:
        raise ValueError("API key bahut chhoti hai.")
    if any(ch.isspace() for ch in value):
        raise ValueError("Key me space nahi hona chahiye.")
    return value


def validate_api_base(raw) -> str:
    value = str(raw or "").strip().rstrip("/")
    if not value.startswith(("http://", "https://")):
        raise ValueError("Poora URL bhejo (https:// se shuru).")
    return value


def set_clone_api_key(col, key) -> str:
    """The clone owner sets his own API key inside his bot's /admin panel."""
    value = validate_api_key(key)
    update_clone_settings(col, api_key=value)
    return value


def set_clone_api_base(col, base) -> str:
    value = validate_api_base(base)
    update_clone_settings(col, api_base=value)
    return value


def get_or_create_clone_user(col, user_id: int, username: str | None = None) -> dict:
    doc = col.find_one({"_id": user_id})
    if doc:
        if username and doc.get("username") != username:
            col.update_one({"_id": user_id}, {"$set": {"username": username}})
            doc = dict(doc, username=username)
        return doc
    fresh = {
        "_id": user_id,
        "username": username or "",
        "balance": 0.0,
        "joined_at": _now(),
        "banned": False,
    }
    col.insert_one(dict(fresh))
    return fresh


def credit_balance(col, user_id: int, amount: float) -> float:
    doc = col.find_one({"_id": user_id}) or {"balance": 0.0}
    new_balance = round(float(doc.get("balance", 0.0)) + float(amount), 2)
    col.update_one({"_id": user_id}, {"$set": {"balance": new_balance}}, upsert=True)
    return new_balance


# ===================== main API client =====================
class ApiError(Exception):
    """Raised when the store API answers with ``status: error``."""


def api_request(base: str, key: str, action: str, **params) -> dict:
    """Call ``<base>?action=…&apiKey=…`` and return the JSON body."""
    if not key:
        raise ApiError("API key set nahi hai — admin panel se set karo.")
    query = {"action": action, "apiKey": key}
    query.update({k: v for k, v in params.items() if v not in (None, "")})
    try:
        response = requests.get(base, params=query, timeout=API_TIMEOUT)
        payload = response.json()
    except ValueError as exc:
        raise ApiError(f"API ne galat jawab diya: {exc}") from exc
    except requests.RequestException as exc:
        raise ApiError(f"API se connect nahi ho paya: {exc}") from exc
    if not isinstance(payload, dict):
        raise ApiError("API ne galat jawab diya.")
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


# ===================== keyboards / texts =====================
def main_menu_markup() -> InlineKeyboardMarkup:
    """The clone's dashboard: same layout as the main bot."""
    rows = [
        [premium_button(text="✈️ Buy Telegram Account", callback_data="cl_buy",
                        icon_custom_emoji_id=TELEGRAM_EMOJI_ID)],
        [
            premium_button(text="💳 Recharge", callback_data="cl_recharge"),
            premium_button(text="👤 Account", callback_data="cl_account"),
        ],
        [
            premium_button(text="➕ More", callback_data="cl_more"),
            premium_button(text="👨‍💻 Support", callback_data="cl_support"),
        ],
    ]
    return InlineKeyboardMarkup(inline_keyboard=rows)


def welcome_text(name: str, user: dict, bot_title: str) -> str:
    return (
        f"<h2>✈️ {escape(bot_title)}</h2>"
        "<blockquote>👋 <b>Welcome, "
        f"{escape(name or 'Friend')}!</b><br>"
        f"🆔 <b>Your ID:</b> <code>{user.get('_id')}</code><br>"
        f"💰 <b>Balance:</b> <code>{money(user.get('balance'))}</code>"
        "</blockquote>"
        "<p>✨ <i>Choose an option below:</i></p>"
    )


def countries_markup(rows: list[dict], page: int) -> InlineKeyboardMarkup:
    kb = InlineKeyboardBuilder()
    start = page * COUNTRY_PAGE
    for row in rows[start:start + COUNTRY_PAGE]:
        label = country_flags.label(row["name"])
        kb.button(text=f"{label} — {money(row['price'])}", callback_data=f"cl_c:{row['code']}")
    kb.adjust(1)
    pages = max(1, (len(rows) + COUNTRY_PAGE - 1) // COUNTRY_PAGE)
    if pages > 1:
        nav = []
        for idx in range(pages):
            nav.append(premium_button(
                text=f"• {idx + 1} •" if idx == page else str(idx + 1),
                callback_data=f"cl_cp:{idx}",
            ))
        kb.row(*nav)
    kb.row(InlineKeyboardButton(text="⬅️ Back", callback_data="cl_home"))
    return kb.as_markup()


def countries_text(rows: list[dict], page: int) -> str:
    pages = max(1, (len(rows) + COUNTRY_PAGE - 1) // COUNTRY_PAGE)
    return (
        "<h2>🌍 Telegram — Choose Country</h2>"
        "<blockquote>"
        f"📦 <b>Stock lines:</b> <code>{len(rows):,}</code><br>"
        f"📄 <b>Page:</b> <code>{page + 1} / {pages}</code><br>"
        "⚡ Cheapest first · instant delivery"
        "</blockquote>"
        "<p>👇 <i>Tap a country to see the price and buy:</i></p>"
    )


def reason_short(message: str) -> str:
    """Trim an API error to something a buyer can read."""
    text = " ".join(str(message or "").split())
    return text[:120] or "Service is busy, try again."


# ===================== the clone bot =====================
class CloneApp:
    """One clone bot: own token, own dispatcher, own collections."""

    def __init__(self, slot: int, token: str, *, db, settings_col, owner_id=None,
                 title: str | None = None):
        self.slot = int(slot)
        self.token = token
        self.db = db
        self.settings_col = settings_col
        self.owner_id = owner_id
        self.title = title or "TGA Store"
        self.username = ""
        self._alert_at = 0.0
        self.cols = clone_collections(db, self.slot)
        # RichBot upgrades every message to a Rich Message, so the same
        # <h2>/<blockquote> markup the main bot uses renders in the clone too.
        # A plain Bot would reject those tags and the clone would look dead.
        self.bot_title = title or "TGA Store"
        self.bot = RichBot(token=token, default=DefaultBotProperties(parse_mode="HTML"))
        self.dp = Dispatcher(storage=MemoryStorage())
        self.task: asyncio.Task | None = None
        self._stopping = False
        self.register()

    # ---------- helpers ----------
    def is_owner(self, user_id) -> bool:
        return self.owner_id is not None and int(user_id) == int(self.owner_id)

    def settings(self) -> dict:
        return clone_settings(self.cols["settings"])

    def markup(self) -> float:
        value = self.settings().get("markup")
        return default_markup(self.settings_col) if value is None else float(value)

    def api_key(self) -> str:
        """Clone's own key (set in its /admin) or the main bot's master key."""
        own = str(self.settings().get("api_key") or "").strip()
        return own or master_api_key(self.settings_col)

    def endpoint(self) -> str:
        own = str(self.settings().get("api_base") or "").strip()
        return own or api_base(self.settings_col)

    def stats(self) -> dict:
        return clone_stats(self.db, self.slot)

    def owner_handle(self) -> str:
        return str(self.settings().get("support") or "").lstrip("@")

    async def log_sales(self, text: str, channels: tuple = ("sales_channel",)) -> bool:
        cfg = self.settings()
        sent = False
        for field in channels:
            target = cfg.get(field)
            if not target:
                continue
            try:
                await self.bot.send_message(target, text, parse_mode="HTML")
                sent = True
            except Exception as exc:
                logger.error("clone %s log to %s failed: %r", self.slot, field, exc)
        return sent

    def public_reason(self, message: str, user_id=None) -> str:
        """Raw API errors go to the owner, never to a buyer."""
        if user_id is not None and self.is_owner(user_id):
            return reason_short(message)
        return "Service busy hai, thodi der baad try karo."

    async def alert_owner(self, message: str) -> None:
        """Tell the owner about an API problem (max once per 2 minutes)."""
        now = time.time()
        if now - self._alert_at < 120:
            return
        self._alert_at = now
        try:
            await self.notify_owner(
                "<h2>⚠️ API Problem</h2>"
                f"<blockquote>{escape(reason_short(message))}</blockquote>"
                "<p>Aapki API key / balance check karo — <code>/admin</code> se key "
                "badal sakte ho.</p>"
            )
        except Exception:
            pass

    async def notify_owner(self, text: str) -> bool:
        cfg = self.settings()
        for target in (cfg.get("admin_channel"), self.owner_id):
            if not target:
                continue
            try:
                await self.bot.send_message(target, text, parse_mode="HTML")
                return True
            except Exception as exc:
                logger.error("clone %s owner alert failed: %r", self.slot, exc)
        return False

    # ---------- registration ----------
    def register(self) -> None:
        dp = self.dp
        cols = self.cols
        users, orders, deposits = cols["users"], cols["orders"], cols["deposits"]

        class CloneStates(StatesGroup):
            paying = State()
            admin_value = State()

        self.States = CloneStates
        admin_fields: dict[str, tuple[str, str]] = {
            "api_key": ("🔑 API Key",
                        "Main bot ki Developer API key bhejo (TGAS…). "
                        "Isi se stock aayega. Message delete ho jayega."),
            "api_base": ("🌐 API Endpoint",
                         "Poora API URL bhejo (jaise https://host/api/v1). "
                         "Khali chhodo to default chalega."),
            "markup": ("📈 Profit %",
                       "Apna profit percentage bhejo (jaise 15). Price isi se badhta hai."),
            "sales_channel": ("📢 Sales Log Channel", "Channel ka ID ya @username bhejo."),
            "admin_channel": ("🛠 Admin Log Channel", "Channel ka ID ya @username bhejo."),
            "support": ("👨‍💻 Support Username", "Support username bhejo (bina @)."),
            "upi_id": ("🏦 UPI ID", "UPI ID bhejo (jaise name@bank)."),
            "upi_name": ("👤 UPI Payee Name", "Payee ka naam bhejo."),
            "cwallet_id": ("🪙 Cwallet ID", "Cwallet manual ID bhejo."),
            "min_deposit": ("💰 Minimum Deposit", "Minimum ₹ amount bhejo."),
        }
        self.ADMIN_FIELDS = admin_fields

        async def show_home(target, user_id: int, edit: bool = False):
            user = get_or_create_clone_user(users, user_id)
            text = welcome_text(user.get("username"), user, self.title)
            if edit:
                await safe_edit_or_send(self.bot, target, text, reply_markup=main_menu_markup())
            else:
                await target.answer(text, parse_mode="HTML", reply_markup=main_menu_markup())

        async def render_countries(target, page: int = 0):
            base, key = self.endpoint(), self.api_key()
            try:
                rows = await asyncio.to_thread(api_countries, base, key, self.markup())
            except ApiError as exc:
                await self.alert_owner(str(exc))
                return await safe_edit_or_send(
                    self.bot, target,
                    "<h2>⚠️ Service Busy</h2>"
                    "<blockquote>Abhi stock load nahi ho paya. Thodi der baad "
                    "try karo.</blockquote>",
                    reply_markup=InlineKeyboardMarkup(inline_keyboard=[[
                        premium_button(text="🔄 Try Again", callback_data="cl_buy"),
                        premium_button(text="⬅️ Back", callback_data="cl_home"),
                    ]]),
                )
            if not rows:
                return await safe_edit_or_send(
                    self.bot, target,
                    "<h2>📭 Out of Stock</h2>"
                    "<blockquote>Abhi koi country available nahi hai. Thodi der baad try karo.</blockquote>",
                    reply_markup=InlineKeyboardMarkup(inline_keyboard=[[
                        premium_button(text="🔄 Refresh", callback_data="cl_buy"),
                        premium_button(text="⬅️ Back", callback_data="cl_home"),
                    ]]),
                )
            pages = max(1, (len(rows) + COUNTRY_PAGE - 1) // COUNTRY_PAGE)
            page = max(0, min(page, pages - 1))
            await safe_edit_or_send(self.bot, target, countries_text(rows, page),
                                    reply_markup=countries_markup(rows, page))

        # ---- /start and home ----
        @dp.message(Command("start"))
        async def cmd_start(message: Message):
            await show_home(message, message.from_user.id)

        @dp.callback_query(F.data == "cl_home")
        async def cb_home(cq: CallbackQuery):
            await show_home(cq.message, cq.from_user.id, edit=True)
            await cq.answer()

        # ---- Buy Telegram Account → country list directly (no server picker) ----
        @dp.callback_query(F.data == "cl_buy")
        async def cb_buy(cq: CallbackQuery):
            if self.settings().get("maintenance"):
                return await cq.answer("🛠 Bot maintenance me hai. Thodi der baad try karo.",
                                       show_alert=True)
            await cq.answer()
            await render_countries(cq.message, 0)

        @dp.callback_query(F.data.startswith("cl_cp:"))
        async def cb_page(cq: CallbackQuery):
            try:
                page = int(cq.data.split(":")[1])
            except (IndexError, ValueError):
                page = 0
            await cq.answer()
            await render_countries(cq.message, page)

        @dp.callback_query(F.data.startswith("cl_c:"))
        async def cb_country(cq: CallbackQuery):
            code = cq.data.split(":", 1)[1].upper()
            base, key = self.endpoint(), self.api_key()
            try:
                rows = await asyncio.to_thread(api_countries, base, key, self.markup())
            except ApiError as exc:
                await self.alert_owner(str(exc))
                return await cq.answer(self.public_reason(str(exc), cq.from_user.id),
                                       show_alert=True)
            row = next((r for r in rows if r["code"] == code), None)
            if not row:
                return await cq.answer("Ye country ab available nahi hai.", show_alert=True)
            user = get_or_create_clone_user(users, cq.from_user.id)
            enough = float(user.get("balance") or 0.0) >= row["price"]
            kb = InlineKeyboardMarkup(inline_keyboard=[
                [premium_button(
                    text=f"✅ Buy Now — {money(row['price'])}" if enough else "💳 Recharge First",
                    callback_data=f"cl_go:{code}" if enough else "cl_recharge",
                )],
                [premium_button(text="⬅️ Back", callback_data="cl_buy")],
            ])
            await safe_edit_or_send(
                self.bot, cq.message,
                "<h2>🛒 Order Confirmation</h2>"
                "<blockquote>"
                f"{tg_icon()} <b>Service:</b> Telegram<br>"
                f"🌍 <b>Country:</b> {country_flags.label(row['name'])}<br>"
                f"🏷️ <b>Price:</b> <code>{money(row['price'])}</code><br>"
                f"📦 <b>Stock:</b> <code>{row['qty']:,}</code>"
                "</blockquote>"
                "<blockquote>📌 <b>Rules</b><br>"
                "• Number charge sirf balance se hota hai<br>"
                "• Code aane tak wahi number use karo<br>"
                "• Refund policy owner decide karta hai</blockquote>"
                "<p>👇 <i>Confirm karke number le lo:</i></p>",
                reply_markup=kb,
            )
            await cq.answer()

        @dp.callback_query(F.data.startswith("cl_go:"))
        async def cb_go(cq: CallbackQuery):
            code = cq.data.split(":", 1)[1].upper()
            cfg = self.settings()
            if cfg.get("maintenance"):
                return await cq.answer("🛠 Bot maintenance me hai.", show_alert=True)
            user_id = cq.from_user.id
            base, key = self.endpoint(), self.api_key()
            await cq.answer("⏳ Number le rahe hain…")
            try:
                rows = await asyncio.to_thread(api_countries, base, key, self.markup())
            except ApiError as exc:
                await self.alert_owner(str(exc))
                return await cq.answer(self.public_reason(str(exc), cq.from_user.id),
                                       show_alert=True)
            row = next((r for r in rows if r["code"] == code), None)
            if not row:
                return await cq.answer("Ye country ab available nahi hai.", show_alert=True)
            user = get_or_create_clone_user(users, user_id, cq.from_user.username)
            if float(user.get("balance") or 0.0) < row["price"]:
                return await cq.answer("❌ Balance kam hai. Pehle recharge karo.", show_alert=True)

            # Debit first (atomic check), refund instantly if the API fails.
            debited = users.update_one(
                {"_id": user_id, "balance": {"$gte": row["price"]}},
                {"$inc": {"balance": -row["price"]}},
            )
            if not getattr(debited, "modified_count", 0):
                return await cq.answer("❌ Balance kam hai. Pehle recharge karo.", show_alert=True)

            try:
                payload = await asyncio.to_thread(api_buy, base, key, code)
            except ApiError as exc:
                users.update_one({"_id": user_id}, {"$inc": {"balance": row["price"]}})
                await self.notify_owner(
                    "<h2>⚠️ Purchase Failed</h2>"
                    "<blockquote>"
                    f"👤 <code>{user_id}</code><br>"
                    f"🌍 {escape(str(code))}<br>"
                    f"💬 {escape(reason_short(str(exc)))}"
                    "</blockquote>"
                    "<p>Balance wapas kar diya gaya hai.</p>"
                )
                return await cq.answer(self.public_reason(str(exc), cq.from_user.id),
                                       show_alert=True)

            number = str(payload.get("Number") or "").strip()
            if not number:
                users.update_one({"_id": user_id}, {"$inc": {"balance": row["price"]}})
                return await cq.answer("❌ Purchase failed — contact support.", show_alert=True)

            final_price = api_price_inr(payload.get("price"), self.markup()) or row["price"]
            if abs(final_price - row["price"]) >= 0.01:
                users.update_one({"_id": user_id}, {"$inc": {"balance": row["price"] - final_price}})
            fresh = users.find_one({"_id": user_id}) or {}
            order = {
                "_id": f"{self.slot}-{int(time.time() * 1000)}",
                "user_id": user_id,
                "username": cq.from_user.username or "",
                "country": row["name"],
                "country_code": code,
                "number": number,
                "price": final_price,
                "status": "purchased",
                "created_at": _now(),
                "public_logged": False,
                "source": "clone",
            }
            try:
                orders.insert_one(dict(order))
            except Exception as exc:
                logger.error("clone %s order insert failed: %r", self.slot, exc)

            markup_inline = InlineKeyboardMarkup(inline_keyboard=[
                [
                    premium_button(text="📩 Get Code", callback_data=f"cl_code:{order['_id']}"),
                    premium_button(text="📋 Copy Number",
                                   copy_text=CopyTextButton(text=f"+{number.lstrip('+')}")),
                ],
                [premium_button(text="⬅️ Menu", callback_data="cl_home")],
            ])
            await safe_edit_or_send(
                self.bot, cq.message,
                "<h2>✅ Number Purchased</h2>"
                "<blockquote>"
                f"🌍 <b>Country:</b> {country_flags.label(row['name'])}<br>"
                f"📞 <b>Number:</b> <code>+{escape(number.lstrip('+'))}</code><br>"
                f"🏷️ <b>Price Paid:</b> <code>{money(final_price)}</code><br>"
                f"💰 <b>Balance:</b> <code>{money(fresh.get('balance'))}</code>"
                "</blockquote>"
                "<p>👇 <i>Telegram me login code bhejo, phir <b>Get Code</b> dabao:</i></p>",
                reply_markup=markup_inline,
            )
            await self.notify_owner(
                "<h2>🛒 New Purchase</h2>"
                "<blockquote>"
                f"👤 <b>User:</b> @{escape(order['username'] or 'N/A')} · <code>{user_id}</code><br>"
                f"🌍 <b>Country:</b> {escape(order['country'])}<br>"
                f"📞 <b>Number:</b> <code>+{escape(number.lstrip('+'))}</code><br>"
                f"🏷️ <b>Price:</b> <code>{money(final_price)}</code>"
                "</blockquote>",
            )

        @dp.callback_query(F.data.startswith("cl_code:"))
        async def cb_code(cq: CallbackQuery):
            order_id = cq.data.split(":", 1)[1]
            order = orders.find_one({"_id": order_id})
            if not order or str(order.get("user_id")) != str(cq.from_user.id):
                return await cq.answer("Order nahi mila.", show_alert=True)
            base, key = self.endpoint(), self.api_key()
            await cq.answer("🔄 Code check kar rahe hain…")
            try:
                payload = await asyncio.to_thread(
                    api_code, base, key, f"+{str(order['number']).lstrip('+')}"
                )
            except ApiError:
                return await cq.answer("⏳ Code abhi nahi aaya. Thodi der baad try karo.",
                                       show_alert=True)
            code = str(payload.get("code") or "").strip()
            password = str(payload.get("pass") or payload.get("password") or "None").strip()
            if not code:
                return await cq.answer("⏳ Code abhi nahi aaya.", show_alert=True)
            orders.update_one({"_id": order_id}, {"$set": {"code": code, "code_at": _now()}})
            kb = InlineKeyboardMarkup(inline_keyboard=[
                [
                    premium_button(text="📋 Copy Code", copy_text=CopyTextButton(text=code)),
                    premium_button(text="📋 Copy 2FA", copy_text=CopyTextButton(text=password)),
                ],
                [premium_button(text="🔄 Get New Code", callback_data=f"cl_code:{order_id}")],
                [premium_button(text="⬅️ Menu", callback_data="cl_home")],
            ])
            await safe_edit_or_send(
                self.bot, cq.message,
                "<h2>✅ Code Received</h2>"
                "<blockquote>"
                f"📞 <b>Number:</b> <code>+{escape(str(order['number']).lstrip('+'))}</code><br>"
                f"💬 <b>Code:</b> <code>{escape(code)}</code><br>"
                f"🔐 <b>2FA Password:</b> <code>{escape(password)}</code>"
                "</blockquote>",
                reply_markup=kb,
            )
            repeat = bool(order.get("public_logged"))
            if not repeat:
                await self.log_sales(sales_log.public_card(
                    country=order.get("country"), application="Telegram",
                    number=order.get("number"), code=code, password=password,
                    server="s2", price=money(order.get("price")),
                ))
                orders.update_one({"_id": order_id}, {"$set": {"public_logged": True}})
            await self.notify_owner(sales_log.admin_card(
                country=order.get("country"), application="Telegram",
                number=order.get("number"), code=code, password=password, server="s2",
                price=money(order.get("price")),
                buyer=f"@{escape(str(order.get('username') or 'N/A'))}",
                user_id=order.get("user_id"),
                header="Code Received Again" if repeat else "New Number Purchase Successful",
            ))

        # ---- Recharge (manual approval only) ----
        @dp.callback_query(F.data == "cl_recharge")
        async def cb_recharge(cq: CallbackQuery):
            cfg = self.settings()
            has_upi = bool(cfg.get("upi_id"))
            has_cwallet = bool(cfg.get("cwallet_id"))
            if not has_upi and not has_cwallet:
                return await cq.answer(
                    "💳 Recharge abhi set nahi hai — support se contact karo.", show_alert=True
                )
            rows = []
            if has_upi:
                rows.append([premium_button(text="🏦 Pay with UPI", callback_data="cl_pay:upi")])
            if has_cwallet:
                rows.append([premium_button(text="🪙 Pay with USDT (Cwallet)",
                                            callback_data="cl_pay:cwallet")])
            rows.append([premium_button(text="⬅️ Back", callback_data="cl_home")])
            await safe_edit_or_send(
                self.bot, cq.message,
                "<h2>💳 Recharge Wallet</h2>"
                "<blockquote>"
                f"💰 <b>Minimum:</b> <code>{money(cfg.get('min_deposit') or DEFAULT_MIN_DEPOSIT)}</code><br>"
                "🕒 <b>Approval:</b> manual (owner approve karega)<br>"
                "📌 Payment ke baad <b>amount + UTR</b> bhejna zaroori hai."
                "</blockquote>"
                "<p>👇 <i>Payment method chuno:</i></p>",
                reply_markup=InlineKeyboardMarkup(inline_keyboard=rows),
            )
            await cq.answer()

        @dp.callback_query(F.data.startswith("cl_pay:"))
        async def cb_pay(cq: CallbackQuery, state: FSMContext):
            method = cq.data.split(":", 1)[1]
            cfg = self.settings()
            if method == "upi":
                lines = (
                    f"🔗 <b>UPI ID:</b> <code>{escape(str(cfg.get('upi_id')))}</code><br>"
                    f"👤 <b>Payee:</b> <code>{escape(str(cfg.get('upi_name') or '—'))}</code>"
                )
            else:
                lines = f"🪙 <b>Cwallet ID:</b> <code>{escape(str(cfg.get('cwallet_id')))}</code>"
            await safe_edit_or_send(
                self.bot, cq.message,
                f"<h2>💳 Pay — {'UPI' if method == 'upi' else 'USDT (Cwallet)'}</h2>"
                f"<blockquote>{lines}</blockquote>"
                f"<blockquote>📝 <b>Next:</b> payment karke <b>amount + UTR</b> bhejo "
                f"(jaise <code>{int(cfg.get('min_deposit') or DEFAULT_MIN_DEPOSIT)} 123456789012</code>)."
                "</blockquote>",
                parse_mode="HTML",
                reply_markup=InlineKeyboardMarkup(inline_keyboard=[
                    [premium_button(text="✅ I've Paid — Send Details", callback_data=f"cl_paid:{method}")],
                    [premium_button(text="⬅️ Back", callback_data="cl_recharge")],
                ]),
            )
            await cq.answer()

        @dp.callback_query(F.data.startswith("cl_paid:"))
        async def cb_paid(cq: CallbackQuery, state: FSMContext):
            method = cq.data.split(":", 1)[1]
            await state.set_state(CloneStates.paying)
            await state.update_data(method=method)
            prompt = await cq.message.answer(
                "<h2>📝 Payment Details</h2>"
                "<blockquote>Amount aur UTR/reference ek message me bhejo — "
                "jaise <code>500 123456789012</code>.</blockquote>",
                parse_mode="HTML",
                reply_markup=InlineKeyboardMarkup(inline_keyboard=[[
                    premium_button(text="❌ Cancel", callback_data="cl_home"),
                ]]),
            )
            await state.update_data(prompt_id=prompt.message_id)
            await cq.answer()

        @dp.message(StateFilter(CloneStates.paying))
        async def on_payment_details(message: Message, state: FSMContext):
            data = await state.get_data()
            await state.clear()
            raw = (message.text or "").strip()
            parts = [p for p in re.split(r"[\s,|]+", raw) if p]
            amount = None
            reference = ""
            if parts:
                try:
                    amount = float(parts[0].replace("₹", "").replace(",", ""))
                except ValueError:
                    amount = None
                reference = " ".join(parts[1:])[:80]
            if not amount or amount <= 0 or not reference:
                return await message.answer(
                    "<h2>⚠️ Format Galat</h2>"
                    "<blockquote>Amount pehle aur reference baad me bhejo, "
                    "jaise <code>500 123456789012</code>.</blockquote>",
                    parse_mode="HTML",
                    reply_markup=InlineKeyboardMarkup(inline_keyboard=[[
                        premium_button(text="🔄 Try Again", callback_data="cl_recharge"),
                    ]]),
                )
            cfg = self.settings()
            minimum = float(cfg.get("min_deposit") or DEFAULT_MIN_DEPOSIT)
            if amount < minimum:
                return await message.answer(
                    f"<h2>⚠️ Minimum Deposit</h2><blockquote>Kam se kam "
                    f"<code>{money(minimum)}</code> bhejo.</blockquote>",
                    parse_mode="HTML",
                )
            deposit = {
                "_id": f"{self.slot}-{message.from_user.id}-{int(time.time())}",
                "user_id": message.from_user.id,
                "username": message.from_user.username or "",
                "amount": round(amount, 2),
                "reference": reference,
                "method": data.get("method") or "upi",
                "status": "pending",
                "created_at": _now(),
            }
            try:
                deposits.insert_one(dict(deposit))
            except Exception as exc:
                logger.error("clone %s deposit insert failed: %r", self.slot, exc)
            await self.notify_owner(
                "<h2>💰 New Deposit Request</h2>"
                "<blockquote>"
                f"👤 <b>User:</b> @{escape(deposit['username'] or 'N/A')} · "
                f"<code>{deposit['user_id']}</code><br>"
                f"💵 <b>Amount:</b> <code>{money(deposit['amount'])}</code><br>"
                f"🔖 <b>Reference:</b> <code>{escape(reference)}</code><br>"
                f"📥 <b>Method:</b> {escape(str(deposit['method']).upper())}"
                "</blockquote>"
            )
            await message.answer(
                "<h2>⏳ Request Sent</h2>"
                "<blockquote>Owner verify karke balance add karega. "
                "Approve hone par tumhe message aa jayega.</blockquote>",
                parse_mode="HTML",
                reply_markup=InlineKeyboardMarkup(inline_keyboard=[[
                    premium_button(text="⬅️ Menu", callback_data="cl_home"),
                ]]),
            )

        @dp.callback_query(F.data.startswith("cl_dep_ok:") | F.data.startswith("cl_dep_no:"))
        async def cb_deposit_decision(cq: CallbackQuery):
            if not self.is_owner(cq.from_user.id):
                return await cq.answer("Sirf owner approve kar sakta hai.", show_alert=True)
            approve = cq.data.startswith("cl_dep_ok:")
            dep_id = cq.data.split(":", 1)[1]
            dep = deposits.find_one({"_id": dep_id})
            if not dep:
                return await cq.answer("Deposit request nahi mili.", show_alert=True)
            if dep.get("status") != "pending":
                return await cq.answer("Ye request already handle ho gayi.", show_alert=True)
            if not approve:
                deposits.update_one({"_id": dep_id}, {"$set": {"status": "rejected", "at": _now()}})
                try:
                    await self.bot.send_message(
                        dep["user_id"],
                        "<h2>❌ Deposit Rejected</h2>"
                        "<blockquote>Payment verify nahi ho paya. Support se contact karo.</blockquote>",
                        parse_mode="HTML",
                    )
                except Exception:
                    pass
                await safe_edit_or_send(self.bot, cq.message,
                                        f"<h2>❌ Rejected</h2><blockquote>{escape(dep_id)}</blockquote>")
                return await cq.answer("Rejected")

            new_balance = credit_balance(users, dep["user_id"], dep["amount"])
            deposits.update_one({"_id": dep_id}, {"$set": {"status": "approved", "at": _now()}})
            try:
                await self.bot.send_message(
                    dep["user_id"],
                    "<h2>✅ Deposit Approved</h2>"
                    "<blockquote>"
                    f"💵 <b>Added:</b> <code>{money(dep['amount'])}</code><br>"
                    f"💰 <b>Balance:</b> <code>{money(new_balance)}</code>"
                    "</blockquote>",
                    parse_mode="HTML",
                )
            except Exception:
                pass
            await safe_edit_or_send(
                self.bot, cq.message,
                f"<h2>✅ Approved</h2><blockquote>{escape(dep_id)}<br>"
                f"💰 <b>New balance:</b> <code>{money(new_balance)}</code></blockquote>",
            )
            await cq.answer("Credited")

        # ---- Account / More / Support ----
        @dp.callback_query(F.data == "cl_account")
        async def cb_account(cq: CallbackQuery):
            user = get_or_create_clone_user(users, cq.from_user.id, cq.from_user.username)
            try:
                count = len(list(orders.find({"user_id": cq.from_user.id})))
            except Exception:
                count = 0
            joined = user.get("joined_at")
            joined_txt = joined.strftime("%d %b %Y") if hasattr(joined, "strftime") else "—"
            await safe_edit_or_send(
                self.bot, cq.message,
                "<h2>👤 My Account</h2>"
                "<blockquote>"
                f"🆔 <b>User ID:</b> <code>{user.get('_id')}</code><br>"
                f"👤 <b>Username:</b> @{escape(user.get('username') or 'N/A')}<br>"
                f"💰 <b>Balance:</b> <code>{money(user.get('balance'))}</code><br>"
                f"📦 <b>Orders:</b> <code>{count}</code><br>"
                f"🗓 <b>Joined:</b> <code>{joined_txt}</code>"
                "</blockquote>",
                reply_markup=InlineKeyboardMarkup(inline_keyboard=[
                    [premium_button(text="💳 Recharge", callback_data="cl_recharge")],
                    [premium_button(text="⬅️ Back", callback_data="cl_home")],
                ]),
            )
            await cq.answer()

        @dp.callback_query(F.data == "cl_more")
        async def cb_more(cq: CallbackQuery):
            rows = [
                [premium_button(text="📦 My Orders", callback_data="cl_orders")],
                [premium_button(text="📚 API Docs", url=developer_api.docs_url(),
                                icon_custom_emoji_id=API_DOCS_EMOJI_ID)],
            ]
            if self.is_owner(cq.from_user.id):
                rows.append([premium_button(text="🛠 Owner Panel", callback_data="cl_admin")])
            rows.append([premium_button(text="⬅️ Back", callback_data="cl_home")])
            await safe_edit_or_send(
                self.bot, cq.message,
                "<h2>➕ More</h2>"
                "<blockquote>📦 Orders, docs aur (owner ke liye) bot settings.</blockquote>",
                reply_markup=InlineKeyboardMarkup(inline_keyboard=rows),
            )
            await cq.answer()

        @dp.callback_query(F.data == "cl_orders")
        async def cb_orders(cq: CallbackQuery):
            rows = []
            docs = list(orders.find({"user_id": cq.from_user.id}))
            docs.sort(key=lambda d: str(d.get("created_at") or ""), reverse=True)
            for doc in docs[:8]:
                label = f"{str(doc.get('country') or 'Order')[:16]} · +{str(doc.get('number') or '').lstrip('+')[-4:]}"
                rows.append([premium_button(text=label, callback_data=f"cl_order:{doc.get('_id')}")])
            rows.append([premium_button(text="⬅️ Back", callback_data="cl_more")])
            text = ("<h2>📦 My Orders</h2>"
                    "<blockquote>Order khol kar code dobara le sakte ho.</blockquote>") \
                if docs else ("<h2>📦 My Orders</h2>"
                              "<blockquote>Abhi koi order nahi hai.</blockquote>")
            await safe_edit_or_send(self.bot, cq.message, text,
                                    reply_markup=InlineKeyboardMarkup(inline_keyboard=rows))
            await cq.answer()

        @dp.callback_query(F.data.startswith("cl_order:"))
        async def cb_order(cq: CallbackQuery):
            order = orders.find_one({"_id": cq.data.split(":", 1)[1]})
            if not order or str(order.get("user_id")) != str(cq.from_user.id):
                return await cq.answer("Order nahi mila.", show_alert=True)
            created = order.get("created_at")
            created_txt = created.strftime("%d %b %Y, %H:%M UTC") if hasattr(created, "strftime") else "—"
            code_line = (f"<br>💬 <b>Code:</b> <code>{escape(str(order.get('code')))}</code>"
                         if order.get("code") else "")
            await safe_edit_or_send(
                self.bot, cq.message,
                "<h2>📦 Order</h2>"
                "<blockquote>"
                f"🌍 <b>Country:</b> {country_flags.label(order.get('country'))}<br>"
                f"📞 <b>Number:</b> <code>+{escape(str(order.get('number')).lstrip('+'))}</code><br>"
                f"🏷️ <b>Price:</b> <code>{money(order.get('price'))}</code>{code_line}<br>"
                f"🗓 <b>Date:</b> {created_txt}"
                "</blockquote>",
                reply_markup=InlineKeyboardMarkup(inline_keyboard=[
                    [premium_button(text="📩 Get Code", callback_data=f"cl_code:{order.get('_id')}")],
                    [premium_button(text="⬅️ My Orders", callback_data="cl_orders")],
                ]),
            )
            await cq.answer()

        @dp.callback_query(F.data == "cl_support")
        async def cb_support(cq: CallbackQuery):
            handle = self.owner_handle()
            if not handle:
                return await cq.answer("Support abhi set nahi hai.", show_alert=True)
            await safe_edit_or_send(
                self.bot, cq.message,
                "<h2>👨‍💻 Support</h2>"
                f"<blockquote>Koi dikkat ho to yahan message karo:<br>@{escape(handle)}</blockquote>",
                reply_markup=InlineKeyboardMarkup(inline_keyboard=[
                    [premium_button(text="👨‍💻 Contact Support", url=f"https://t.me/{handle}")],
                    [premium_button(text="⬅️ Back", callback_data="cl_home")],
                ]),
            )
            await cq.answer()

        # ---- Owner panel ----
        def admin_kb(cfg: dict) -> InlineKeyboardMarkup:
            rows = []
            for field, (label, _hint) in admin_fields.items():
                value = cfg.get(field)
                if field == "markup":
                    shown = f"{float(value if value is not None else self.markup()):g}%"
                elif field == "min_deposit":
                    shown = money(value or DEFAULT_MIN_DEPOSIT)
                elif field == "api_key":
                    shown = mask_secret_key(value) if value else "Not set"
                elif field == "api_base":
                    shown = str(value or "default")
                else:
                    shown = str(value or "—")
                rows.append([premium_button(text=f"{label}: {shown[:22]}",
                                            callback_data=f"cl_adm_set:{field}")])
            rows.append([premium_button(
                text=f"🛠 Maintenance: {'ON' if cfg.get('maintenance') else 'OFF'}",
                callback_data="cl_adm_maint",
            )])
            rows.append([premium_button(text="📢 Send Test Log", callback_data="cl_adm_test")])
            rows.append([premium_button(text="🔄 Refresh", callback_data="cl_admin"),
                         premium_button(text="⬅️ Back", callback_data="cl_home")])
            return InlineKeyboardMarkup(inline_keyboard=rows)

        def admin_text(cfg: dict) -> str:
            stats = self.stats()
            own_key = str(cfg.get("api_key") or "").strip()
            key_line = (mask_secret_key(own_key) if own_key
                        else "Not set (main bot ki key chal rahi hai)")
            return (
                "<h2>🛠 Owner Panel</h2>"
                "<blockquote>"
                f"🤖 <b>Clone:</b> #{self.slot} · <code>{escape(self.bot_title)}</code><br>"
                f"👥 <b>Users:</b> <code>{stats['users']:,}</code> · "
                f"📦 <b>Orders:</b> <code>{stats['orders']:,}</code><br>"
                f"💰 <b>Sales:</b> <code>{money(stats['sales'])}</code> · "
                f"📈 <b>Profit:</b> <code>{float(cfg.get('markup') if cfg.get('markup') is not None else self.markup()):g}%</code>"
                "</blockquote>"
                "<blockquote>"
                f"🔑 <b>API Key:</b> <code>{escape(key_line)}</code><br>"
                f"🌐 <b>Endpoint:</b> <code>{escape(self.endpoint())}</code><br>"
                f"📢 <b>Sales channel:</b> <code>{escape(str(cfg.get('sales_channel') or 'Not set'))}</code><br>"
                f"🛠 <b>Admin channel:</b> <code>{escape(str(cfg.get('admin_channel') or 'Not set'))}</code>"
                "</blockquote>"
                "<p>👇 <i>Neeche se har cheez set karo:</i></p>"
            )

        async def show_admin(target, edit: bool = True):
            cfg = self.settings()
            if edit:
                await safe_edit_or_send(self.bot, target, admin_text(cfg), reply_markup=admin_kb(cfg))
            else:
                await target.answer(admin_text(cfg), parse_mode="HTML", reply_markup=admin_kb(cfg))

        @dp.callback_query(F.data == "cl_admin")
        async def cb_admin(cq: CallbackQuery):
            if not self.is_owner(cq.from_user.id):
                return await cq.answer("Ye sirf bot owner ke liye hai.", show_alert=True)
            await show_admin(cq.message, edit=True)
            await cq.answer()

        @dp.message(Command("admin", "panel", "owner"))
        async def cmd_admin(message: Message):
            """/admin inside the clone — owner sets API key + profit % here."""
            if not self.is_owner(message.from_user.id):
                return await message.answer(
                    "<h2>⛔ Owner Only</h2>"
                    "<blockquote>Ye panel sirf bot owner ke liye hai.</blockquote>"
                )
            await show_admin(message, edit=False)

        @dp.callback_query(F.data.startswith("cl_adm_set:"))
        async def cb_admin_set(cq: CallbackQuery, state: FSMContext):
            if not self.is_owner(cq.from_user.id):
                return await cq.answer("Sirf owner.", show_alert=True)
            field = cq.data.split(":", 1)[1]
            if field not in admin_fields:
                return await cq.answer("Unknown setting.", show_alert=True)
            label, hint = admin_fields[field]
            await state.set_state(CloneStates.admin_value)
            await state.update_data(field=field)
            await cq.message.answer(
                f"<h2>{label}</h2><blockquote>{hint}</blockquote>",
                parse_mode="HTML",
                reply_markup=InlineKeyboardMarkup(inline_keyboard=[[
                    premium_button(text="❌ Cancel", callback_data="cl_admin"),
                ]]),
            )
            await cq.answer()

        @dp.message(StateFilter(CloneStates.admin_value))
        async def on_admin_value(message: Message, state: FSMContext):
            if not self.is_owner(message.from_user.id):
                return
            data = await state.get_data()
            await state.clear()
            field = data.get("field")
            raw = (message.text or "").strip()
            if field not in admin_fields:
                return
            if field == "api_key":                 # never leave a key in chat history
                try:
                    await message.delete()
                except Exception:
                    pass
            try:
                value: Any = raw
                if field == "api_key":
                    value = set_clone_api_key(self.cols["settings"], raw)
                elif field == "api_base":
                    if raw:
                        value = set_clone_api_base(self.cols["settings"], raw)
                    else:
                        update_clone_settings(self.cols["settings"], api_base=None)
                        value = None
                elif field in {"markup", "min_deposit"}:
                    value = float(raw.replace("₹", "").replace("%", "").strip())
                    if value < 0:
                        raise ValueError("Negative value nahi.")
                elif field in {"sales_channel", "admin_channel"}:
                    if not raw:
                        raise ValueError("Channel khali nahi ho sakta.")
                    value = int(raw) if raw.lstrip("-").isdigit() else "@" + raw.lstrip("@")
                elif field == "support":
                    value = raw.lstrip("@")
                if field in {"sales_channel", "admin_channel"} and not raw:
                    value = None
            except ValueError as exc:
                return await message.answer(
                    f"❌ {escape(str(exc) or 'Galat value.')}",
                    parse_mode="HTML",
                    reply_markup=InlineKeyboardMarkup(inline_keyboard=[[
                        premium_button(text="⬅️ Back", callback_data="cl_admin"),
                    ]]),
                )
            if field not in {"api_key", "api_base"}:   # already stored above
                update_clone_settings(self.cols["settings"], **{field: value})
            await message.answer(f"✅ <b>{escape(admin_fields[field][0])}</b> save ho gaya.",
                                 parse_mode="HTML")
            await show_admin(message, edit=False)

        @dp.callback_query(F.data == "cl_adm_maint")
        async def cb_admin_maint(cq: CallbackQuery):
            if not self.is_owner(cq.from_user.id):
                return await cq.answer("Sirf owner.", show_alert=True)
            cfg = self.settings()
            update_clone_settings(self.cols["settings"], maintenance=not cfg.get("maintenance"))
            await show_admin(cq.message, edit=True)
            await cq.answer("Maintenance " + ("ON" if not cfg.get("maintenance") else "OFF"))

        @dp.callback_query(F.data == "cl_adm_test")
        async def cb_admin_test(cq: CallbackQuery):
            if not self.is_owner(cq.from_user.id):
                return await cq.answer("Sirf owner.", show_alert=True)
            card = sales_log.public_card(
                country="India", application="Telegram", number="+919876543210",
                code="123456", password="None", server="s2", price=money(99),
            )
            ok = await self.log_sales(card)
            await cq.answer("✅ Test log bheja" if ok else "⚠️ Channel set nahi hai",
                            show_alert=not ok)

    # ---------- lifecycle ----------
    async def start(self) -> None:
        try:
            await self.bot.delete_webhook(drop_pending_updates=True)
        except Exception as exc:
            logger.warning("clone %s webhook reset failed: %r", self.slot, exc)
        try:
            me = await self.bot.get_me()
            self.bot_title = str(getattr(me, "first_name", "") or self.bot_title)
            if getattr(me, "username", None) and not self.username:
                self.username = str(me.username)
        except Exception as exc:
            logger.warning("clone %s getMe failed: %r", self.slot, exc)
        REGISTRY[self.slot] = self
        LAST_ERROR.pop(self.slot, None)
        logger.info("clone %s started (owner %s, @%s)",
                    self.slot, self.owner_id, self.username)
        await self._notify_restart()
        try:
            await self.dp.start_polling(
                self.bot,
                allowed_updates=self.dp.resolve_used_update_types(),
                handle_signals=False,      # the main bot owns SIGINT/SIGTERM
                close_bot_session=False,   # we close the session in stop()
            )
        except asyncio.CancelledError:
            raise
        except Exception as exc:            # a dead clone must never kill the main bot
            LAST_ERROR[self.slot] = f"{type(exc).__name__}: {exc}"[:160]
            logger.error("clone %s polling stopped: %r", self.slot, exc)
        finally:
            REGISTRY.pop(self.slot, None)

    async def _notify_restart(self) -> None:
        """Short ``Bot Restarted Successfully`` to the owner after a restart.

        The very first start of a fresh clone stays silent — the main bot has
        just told the owner that his clone is ready.
        """
        try:
            first = not bool(self.settings().get("started_once"))
            if first:
                update_clone_settings(self.cols["settings"], started_once=True)
                return
            if not self.owner_id:
                return
            await self.bot.send_message(self.owner_id, RESTART_TEXT)
        except Exception as exc:
            logger.warning("clone %s restart notice failed: %r", self.slot, exc)

    async def stop(self) -> None:
        self._stopping = True
        REGISTRY.pop(self.slot, None)
        try:
            await self.dp.stop_polling()
        except Exception:
            pass
        try:
            await self.bot.session.close()
        except Exception:
            pass

    def spawn(self) -> asyncio.Task:
        task = asyncio.create_task(self.start(), name=f"clone-bot-{self.slot}")
        self.task = task
        TASKS[self.slot] = task
        return task


# ===================== runtime control =====================
async def probe_token(token: str) -> tuple[bool, str]:
    """Check a token with ``getMe``. Returns ``(ok, username_or_error)``."""
    try:
        token = validate_token(token)
    except ValueError as exc:
        return False, str(exc)
    temp = Bot(token=token)
    try:
        me = await temp.get_me()
        return True, str(getattr(me, "username", "") or "")
    except Exception as exc:
        return False, f"Token kaam nahi kar raha: {exc}"
    finally:
        try:
            await temp.session.close()
        except Exception:
            pass


async def start_slot(slot: int, *, db, settings_col, admin_ids=()) -> tuple[bool, str]:
    """Start (or restart) one clone from its saved/env token."""
    slot = int(slot)
    if slot in REGISTRY:
        await stop_slot(slot)
    cfg = slot_config(settings_col, slot)
    token = cfg.get("token")
    if not token:
        return False, "Is slot me koi token set nahi hai."
    owner_id = cfg.get("owner_id")
    if owner_id is None and admin_ids:
        owner_id = int(list(admin_ids)[0])
    try:
        app = CloneApp(slot, token, db=db, settings_col=settings_col, owner_id=owner_id,
                       title=f"TGA Store {slot}")
        app.spawn()
    except Exception as exc:
        LAST_ERROR[slot] = f"{type(exc).__name__}: {exc}"[:160]
        logger.error("clone %s failed to build: %r", slot, exc)
        return False, f"Clone #{slot} start nahi ho paya: {exc}"
    await asyncio.sleep(0)
    return True, f"Clone #{slot} start ho gaya."


async def stop_slot(slot: int) -> tuple[bool, str]:
    slot = int(slot)
    app = REGISTRY.pop(slot, None)
    task = TASKS.pop(slot, None)
    if app is None and task is None:
        return False, "Ye clone chal nahi raha."
    if app is not None:
        await app.stop()
    if task is not None and not task.done():
        task.cancel()
        try:
            await task
        except BaseException:
            pass
    return True, f"Clone #{slot} band kar diya."


async def stop_all() -> None:
    """Stop every running clone (bot shutdown)."""
    for slot in list(REGISTRY) + [n for n in list(TASKS) if n not in REGISTRY]:
        try:
            await stop_slot(slot)
        except Exception as exc:            # pragma: no cover - shutdown best effort
            logger.error("clone %s stop failed: %r", slot, exc)


async def restore_all(*, db, settings_col, admin_ids=()) -> list[int]:
    """Start every enabled slot (called once at boot)."""
    started = []
    for cfg in all_slots(settings_col):
        if not cfg.get("token") or not cfg.get("enabled"):
            continue
        try:
            ok, _msg = await start_slot(cfg["slot"], db=db, settings_col=settings_col,
                                        admin_ids=admin_ids)
            if ok:
                started.append(cfg["slot"])
        except Exception as exc:
            logger.error("clone %s failed to start: %r", cfg["slot"], exc)
    return started


# ===================== main-bot hub (admin only, testing) =====================
def slot_state_text(slot: dict) -> str:
    if slot["running"]:
        return "🟢 running"
    return "⚪ ready" if slot["token"] else "🔴 empty"


def hub_text(settings_col, db=None) -> str:
    slots = all_slots(settings_col)
    used = [sl for sl in slots if sl["token"]]
    running = [sl for sl in used if sl["running"]]
    totals = {"users": 0, "orders": 0, "sales": 0.0}
    lines = []
    for slot in used:
        stats = clone_stats(db, slot["slot"])
        totals["users"] += stats["users"]
        totals["orders"] += stats["orders"]
        totals["sales"] += stats["sales"]
        owner = str(slot["owner_id"]) if slot["owner_id"] else "—"
        error = LAST_ERROR.get(slot["slot"])
        lines.append(
            f"• <b>#{slot['slot']}</b> {slot_state_text(slot)} · "
            f"@{escape(str(slot['username'] or '—'))}<br>"
            f"  👤 <code>{owner}</code> · 👥 <code>{stats['users']:,}</code> users · "
            f"💰 <code>{money(stats['sales'])}</code> · 🛒 <code>{stats['orders']:,}</code>"
            + (f"<br>  ⚠️ {escape(error)}" if error and not slot["running"] else "")
        )
    if not lines:
        lines = ["• Abhi koi clone nahi bana — user <b>My Own Bot</b> se banayega."]
    key = str(get_config(settings_col).get("api_key") or "")
    return (
        "<h2>🤖 Clone Bots</h2>"
        "<blockquote>"
        "Har clone apne token, apne data aur apne owner ke saath chalta hai.<br>"
        "Owner apni API key aur profit % apne bot ke <code>/admin</code> me set karta hai."
        "</blockquote>"
        "<blockquote>"
        f"🧩 <b>Clones:</b> <code>{len(used)}</code> · 🟢 <b>Running:</b> <code>{len(running)}</code><br>"
        f"👥 <b>Total users:</b> <code>{totals['users']:,}</code> · "
        f"💰 <b>Total sales:</b> <code>{money(totals['sales'])}</code><br>"
        f"🔑 <b>Fallback API Key:</b> <code>{escape(mask_secret_key(key) if key else 'Not set')}</code><br>"
        f"🌐 <b>API Endpoint:</b> <code>{escape(api_base(settings_col))}</code><br>"
        f"🏷 <b>Default Profit:</b> <code>{default_markup(settings_col):g}%</code> · "
        f"🧩 <b>Slots:</b> <code>{len(slots)}</code>"
        "</blockquote>"
        "<blockquote>" + "<br>".join(lines) + "</blockquote>"
        "<p>👇 <i>Clone chuno — start / restart / stop / delete sab yahan se:</i></p>"
    )


def hub_markup(settings_col) -> InlineKeyboardMarkup:
    slots = all_slots(settings_col)
    rows = []
    empty = 0
    for slot in slots:
        if not slot["token"]:
            empty += 1
            if empty > 3:                 # only a few spare slots stay visible
                continue
        dot = "🟢" if slot["running"] else ("⚪" if slot["token"] else "➕")
        label = (f"{dot} {slot['slot']} @{slot['username']}" if slot["token"]
                 else f"➕ Clone {slot['slot']}")
        rows.append([premium_button(text=label[:28], callback_data=f"clone_slot:{slot['slot']}")])
    rows.append([premium_button(text="🔑 Fallback API Key", callback_data="clone_setkey",
                                icon_custom_emoji_id=API_DOCS_EMOJI_ID)])
    rows.append([premium_button(text="🌐 API Endpoint", callback_data="clone_setbase")])
    rows.append([premium_button(text="🏷 Default Profit %", callback_data="clone_setmarkup")])
    rows.append([premium_button(text="🔄 Refresh", callback_data="clone_home"),
                 premium_button(text="⬅️ Admin Panel", callback_data="admin_refresh")])
    return InlineKeyboardMarkup(inline_keyboard=rows)


def slot_text(settings_col, slot: dict, db=None) -> str:
    key = master_api_key(settings_col)
    stats = clone_stats(db, slot["slot"])
    return (
        f"<h2>🧩 Clone #{slot['slot']}</h2>"
        "<blockquote>"
        f"📌 <b>Status:</b> {slot_state_text(slot)}<br>"
        f"🤖 <b>Bot:</b> @{escape(slot['username'] or '—')}<br>"
        f"👤 <b>Owner:</b> <code>{slot['owner_id'] if slot['owner_id'] else '—'}</code><br>"
        f"🗝 <b>Token:</b> <code>{escape(mask_token(slot['token']) if slot['token'] else 'Not set')}</code>"
        f"{' · ' + escape(str(slot['token_source'])) if slot['token_source'] else ''}"
        "</blockquote>"
        "<blockquote>"
        f"👥 <b>Users:</b> <code>{stats['users']:,}</code> · "
        f"🛒 <b>Orders:</b> <code>{stats['orders']:,}</code><br>"
        f"💰 <b>Sales:</b> <code>{money(stats['sales'])}</code> · "
        f"💳 <b>Recharges:</b> <code>{money(stats['deposits'])}</code><br>"
        f"🔑 <b>Fallback key:</b> <code>{escape(mask_secret_key(key) if key else 'Not set')}</code>"
        "</blockquote>"
        + (f"<blockquote>⚠️ <b>Last error:</b> <code>{escape(LAST_ERROR[slot['slot']])}</code></blockquote>"
           if LAST_ERROR.get(slot["slot"]) and not slot["running"] else "")
        + "<p>👇 <i>Actions:</i></p>"
    )


def slot_markup(slot: dict) -> InlineKeyboardMarkup:
    n = slot["slot"]
    rows = [[premium_button(text="🗝 Set / Replace Token", callback_data=f"clone_new:{n}")]]
    rows.append([premium_button(text="👤 Set Owner", callback_data=f"clone_owner:{n}")])
    actions = []
    if slot["token"]:
        actions.append(premium_button(
            text="🔄 Restart" if slot["running"] else "▶️ Start", callback_data=f"clone_start:{n}"
        ))
    if slot["running"]:
        actions.append(premium_button(text="⏸ Stop", callback_data=f"clone_stop:{n}"))
    if actions:
        rows.append(actions)
    rows.append([premium_button(text="🗑 Delete Slot", callback_data=f"clone_del:{n}")])
    rows.append([premium_button(text="⬅️ Clone Bots", callback_data="clone_home")])
    return InlineKeyboardMarkup(inline_keyboard=rows)


def register_hub_handlers(dp, *, bot, settings_col, db, admin_ids,
                          is_admin: Callable[[int], bool]):
    """Admin-only hub inside the main bot (``/clone`` + 🤖 Clone Bots)."""

    class HubStates(StatesGroup):
        token = State()
        owner = State()
        api_key = State()
        api_base = State()
        markup = State()

    async def show_hub(target, edit: bool = True):
        if edit:
            await safe_edit_or_send(bot, target, hub_text(settings_col, db),
                                    reply_markup=hub_markup(settings_col))
        else:
            await target.answer(hub_text(settings_col, db), parse_mode="HTML",
                                reply_markup=hub_markup(settings_col))

    @dp.message(Command("clone"))
    async def cmd_clone(message: Message, state: FSMContext):
        if not is_admin(message.from_user.id):
            return await message.answer("⛔ Ye feature sirf admin ke liye hai (testing).")
        await show_hub(message, edit=False)

    @dp.callback_query(F.data == "clone_home")
    async def cb_home(cq: CallbackQuery):
        if not is_admin(cq.from_user.id):
            return await cq.answer("⛔ Admin only.", show_alert=True)
        await show_hub(cq.message, edit=True)
        await cq.answer()

    @dp.callback_query(F.data.startswith("clone_slot:"))
    async def cb_slot(cq: CallbackQuery):
        if not is_admin(cq.from_user.id):
            return await cq.answer("⛔ Admin only.", show_alert=True)
        n = int(cq.data.split(":", 1)[1])
        slot = slot_config(settings_col, n)
        await safe_edit_or_send(bot, cq.message,
                                slot_text(settings_col, slot, db), reply_markup=slot_markup(slot))
        await cq.answer()

    @dp.callback_query(F.data.startswith("clone_new:"))
    async def cb_new(cq: CallbackQuery, state: FSMContext):
        if not is_admin(cq.from_user.id):
            return await cq.answer("⛔ Admin only.", show_alert=True)
        n = int(cq.data.split(":", 1)[1])
        await state.set_state(HubStates.token)
        await state.update_data(slot=n)
        await cq.message.answer(
            f"<h2>🗝 Clone #{n} — Bot Token</h2>"
            "<blockquote>BotFather ka poora token bhejo — jaise "
            "<code>123456789:AAH…</code>.<br>"
            "Token save hote hi clone ka owner wahi user banega jiska token hai, "
            "aur bot start ho jayega.</blockquote>",
            parse_mode="HTML",
            reply_markup=InlineKeyboardMarkup(inline_keyboard=[[
                premium_button(text="❌ Cancel", callback_data="clone_home"),
            ]]),
        )
        await cq.answer()

    @dp.message(StateFilter(HubStates.token))
    async def on_token(message: Message, state: FSMContext):
        if not is_admin(message.from_user.id):
            return
        data = await state.get_data()
        n = int(data.get("slot") or 0)
        await state.clear()
        raw = (message.text or "").strip()
        try:
            await message.delete()
        except Exception:
            pass
        ok, info = await probe_token(raw)
        if not ok:
            await message.answer(
                f"❌ {escape(info)}",
                parse_mode="HTML",
                reply_markup=InlineKeyboardMarkup(inline_keyboard=[[
                    premium_button(text="🔄 Try Again", callback_data=f"clone_new:{n}"),
                ]]),
            )
            return
        owner_id = slot_config(settings_col, n).get("owner_id") or message.from_user.id
        try:
            assign_slot(settings_col, n, token=raw, owner_id=owner_id, username=info)
        except ValueError as exc:
            return await message.answer(f"❌ {escape(str(exc))}", parse_mode="HTML")
        ok_start, msg = await start_slot(n, db=db, settings_col=settings_col, admin_ids=admin_ids)
        await message.answer(
            f"<h2>✅ Clone #{n} Ready</h2>"
            f"<blockquote>🤖 <b>Bot:</b> @{escape(info)}<br>"
            f"🗝 <b>Token:</b> <code>{escape(mask_token(raw))}</code><br>"
            f"👤 <b>Owner:</b> <code>{message.from_user.id}</code><br>"
            f"{'🟢 Started' if ok_start else '⚠️ ' + escape(msg)}</blockquote>"
            "<p>Us bot me <code>/start</code> karke <b>Menu</b> check karo, "
            "aur <code>More → Owner Panel</code> se settings karo.</p>",
            parse_mode="HTML",
            reply_markup=hub_markup(settings_col),
        )

    @dp.callback_query(F.data.startswith("clone_start:"))
    async def cb_start(cq: CallbackQuery):
        if not is_admin(cq.from_user.id):
            return await cq.answer("⛔ Admin only.", show_alert=True)
        n = int(cq.data.split(":", 1)[1])
        save_slot(settings_col, n, enabled=True)
        ok, msg = await start_slot(n, db=db, settings_col=settings_col, admin_ids=admin_ids)
        await show_hub(cq.message, edit=True)
        await cq.answer(msg if ok else msg, show_alert=not ok)

    @dp.callback_query(F.data.startswith("clone_stop:"))
    async def cb_stop(cq: CallbackQuery):
        if not is_admin(cq.from_user.id):
            return await cq.answer("⛔ Admin only.", show_alert=True)
        n = int(cq.data.split(":", 1)[1])
        ok, msg = await stop_slot(n)
        save_slot(settings_col, n, enabled=False)
        await show_hub(cq.message, edit=True)
        await cq.answer(msg, show_alert=not ok)

    @dp.callback_query(F.data.startswith("clone_del:"))
    async def cb_del(cq: CallbackQuery):
        if not is_admin(cq.from_user.id):
            return await cq.answer("⛔ Admin only.", show_alert=True)
        n = int(cq.data.split(":", 1)[1])
        await stop_slot(n)
        delete_slot(settings_col, n)
        await show_hub(cq.message, edit=True)
        await cq.answer(f"🗑 Clone #{n} delete ho gaya")

    @dp.callback_query(F.data.startswith("clone_owner:"))
    async def cb_owner(cq: CallbackQuery, state: FSMContext):
        if not is_admin(cq.from_user.id):
            return await cq.answer("⛔ Admin only.", show_alert=True)
        n = int(cq.data.split(":", 1)[1])
        await state.set_state(HubStates.owner)
        await state.update_data(slot=n)
        await cq.message.answer(
            f"<h2>👤 Clone #{n} — Owner</h2>"
            "<blockquote>Owner ka Telegram numeric ID bhejo. Wahi user us bot me "
            "admin (Owner Panel) hoga.</blockquote>",
            parse_mode="HTML",
            reply_markup=InlineKeyboardMarkup(inline_keyboard=[[
                premium_button(text="❌ Cancel", callback_data="clone_home"),
            ]]),
        )
        await cq.answer()

    @dp.message(StateFilter(HubStates.owner))
    async def on_owner(message: Message, state: FSMContext):
        if not is_admin(message.from_user.id):
            return
        data = await state.get_data()
        n = int(data.get("slot") or 0)
        await state.clear()
        raw = (message.text or "").strip()
        if not raw.isdigit():
            return await message.answer("❌ Numeric Telegram ID bhejo.")
        other = owner_slot(settings_col, int(raw))
        if other is not None and int(other) != n:
            return await message.answer(
                f"❌ Ye user ka clone already <b>Clone #{other}</b> hai — "
                "1 user sirf 1 clone bot bana sakta hai.",
                parse_mode="HTML",
            )
        save_slot(settings_col, n, owner_id=int(raw))
        restart = f" (restart: {'ok' if (await start_slot(n, db=db, settings_col=settings_col, admin_ids=admin_ids))[0] else 'skip'})" \
            if slot_config(settings_col, n).get("token") else ""
        await message.answer(f"✅ Clone #{n} ka owner <code>{int(raw)}</code> set ho gaya.{restart}",
                             parse_mode="HTML", reply_markup=hub_markup(settings_col))

    @dp.callback_query(F.data == "clone_setkey")
    async def cb_setkey(cq: CallbackQuery, state: FSMContext):
        if not is_admin(cq.from_user.id):
            return await cq.answer("⛔ Admin only.", show_alert=True)
        await state.set_state(HubStates.api_key)
        await cq.message.answer(
            "<h2>🔑 Master API Key</h2>"
            "<blockquote>Wo API key jo har clone stock kharidne ke liye use karega "
            "(main bot ke Developer API se banao: <b>API Docs → Create API Key</b>).<br>"
            f"Current: <code>{escape(mask_secret_key(master_api_key(settings_col)) or 'Not set')}</code>"
            "</blockquote>",
            parse_mode="HTML",
            reply_markup=InlineKeyboardMarkup(inline_keyboard=[[
                premium_button(text="❌ Cancel", callback_data="clone_home"),
            ]]),
        )
        await cq.answer()

    @dp.message(StateFilter(HubStates.api_key))
    async def on_api_key(message: Message, state: FSMContext):
        if not is_admin(message.from_user.id):
            return
        await state.clear()
        raw = (message.text or "").strip()
        try:
            await message.delete()
        except Exception:
            pass
        try:
            set_master_api_key(settings_col, raw, message.from_user.id)
        except ValueError as exc:
            return await message.answer(f"❌ {escape(str(exc))}", parse_mode="HTML")
        await message.answer(
            f"✅ Master API key save ho gayi: <code>{escape(mask_secret_key(raw))}</code>",
            parse_mode="HTML",
            reply_markup=hub_markup(settings_col),
        )

    @dp.callback_query(F.data == "clone_setbase")
    async def cb_setbase(cq: CallbackQuery, state: FSMContext):
        if not is_admin(cq.from_user.id):
            return await cq.answer("⛔ Admin only.", show_alert=True)
        await state.set_state(HubStates.api_base)
        await cq.message.answer(
            "<h2>🌐 API Endpoint</h2>"
            f"<blockquote>Current: <code>{escape(api_base(settings_col))}</code><br>"
            "Poora URL bhejo (jaise <code>https://host/api/v1</code>).</blockquote>",
            parse_mode="HTML",
            reply_markup=InlineKeyboardMarkup(inline_keyboard=[[
                premium_button(text="❌ Cancel", callback_data="clone_home"),
            ]]),
        )
        await cq.answer()

    @dp.message(StateFilter(HubStates.api_base))
    async def on_api_base(message: Message, state: FSMContext):
        if not is_admin(message.from_user.id):
            return
        await state.clear()
        try:
            set_api_base(settings_col, message.text or "", message.from_user.id)
        except ValueError as exc:
            return await message.answer(f"❌ {escape(str(exc))}", parse_mode="HTML")
        await message.answer("✅ API endpoint save ho gaya.", parse_mode="HTML",
                             reply_markup=hub_markup(settings_col))

    @dp.callback_query(F.data == "clone_setmarkup")
    async def cb_setmarkup(cq: CallbackQuery, state: FSMContext):
        if not is_admin(cq.from_user.id):
            return await cq.answer("⛔ Admin only.", show_alert=True)
        await state.set_state(HubStates.markup)
        await cq.message.answer(
            "<h2>🏷 Default Markup</h2>"
            f"<blockquote>Current: <code>{default_markup(settings_col):g}%</code><br>"
            "Har clone isi markup par price dikhata hai (owner apna badal sakta hai).</blockquote>",
            parse_mode="HTML",
            reply_markup=InlineKeyboardMarkup(inline_keyboard=[[
                premium_button(text="❌ Cancel", callback_data="clone_home"),
            ]]),
        )
        await cq.answer()

    @dp.message(StateFilter(HubStates.markup))
    async def on_markup(message: Message, state: FSMContext):
        if not is_admin(message.from_user.id):
            return
        await state.clear()
        raw = (message.text or "").replace("%", "").strip()
        try:
            value = float(raw)
            if value < 0:
                raise ValueError
        except ValueError:
            return await message.answer("❌ Number bhejo (jaise 15).")
        settings_col.update_one({"_id": SETTINGS_ID},
                                {"$set": {"markup": value, "updated_at": _now()}}, upsert=True)
        invalidate()
        await message.answer(f"✅ Default markup {value:g}% set ho gaya.",
                             parse_mode="HTML", reply_markup=hub_markup(settings_col))


# ===================== user side (any user can make 1 clone) =====================
def mybot_text(slot: dict | None, stats: dict, *, running_note: str = "") -> str:
    if slot is None:
        return (
            "<h2>🤖 My Own Bot</h2>"
            "<blockquote>"
            "Apna <b>TGA Store</b> bot banao — apna token, apna data, apna admin.<br>"
            "📌 <b>Rule:</b> 1 user sirf <b>1 clone bot</b> bana sakta hai."
            "</blockquote>"
            "<blockquote>"
            "🗝 <b>Chahiye:</b> @BotFather ka bot token<br>"
            "🔑 <b>API key:</b> apne clone bot ke <code>/admin</code> me set karoge"
            "</blockquote>"
            "<p>👇 <i>Token bhejkar bot ban jayega:</i></p>"
        )
    return (
        f"<h2>🤖 My Bot — Clone #{slot['slot']}</h2>"
        "<blockquote>"
        f"🤖 <b>Bot:</b> @{escape(slot['username'] or '—')}<br>"
        f"📌 <b>Status:</b> {slot_state_text(slot)}<br>"
        f"👥 <b>Users:</b> <code>{stats['users']:,}</code> · "
        f"🛒 <b>Orders:</b> <code>{stats['orders']:,}</code><br>"
        f"💰 <b>Sales:</b> <code>{money(stats['sales'])}</code>"
        f"{'<br>' + escape(running_note) if running_note else ''}"
        "</blockquote>"
        "<blockquote>"
        f"🔑 <b>API key + profit %</b> apne bot me <code>/admin</code> kholke set karo<br>"
        "🛠 Start / stop main bot ke admin se hota hai"
        "</blockquote>"
    )


def mybot_markup(slot: dict | None) -> InlineKeyboardMarkup:
    if slot is None:
        return InlineKeyboardMarkup(inline_keyboard=[
            [premium_button(text="➕ Create My Bot", callback_data="myclone_new")],
            [premium_button(text="⬅️ Back", callback_data="more_menu")],
        ])
    rows = []
    if slot["username"]:
        rows.append([premium_button(text="🚀 Open My Bot",
                                    url=f"https://t.me/{slot['username']}")])
    rows.append([premium_button(text="🔄 Refresh", callback_data="myclone")])
    rows.append([premium_button(text="⬅️ Back", callback_data="more_menu")])
    return InlineKeyboardMarkup(inline_keyboard=rows)


def register_user_handlers(dp, *, bot, settings_col, db, admin_ids=()) -> None:
    """*My Own Bot* in the main bot: one clone per user, created in two taps."""

    class MyBotStates(StatesGroup):
        token = State()

    async def show_mybot(target, user_id, edit=True):
        slot_n = owner_slot(settings_col, user_id)
        slot = slot_config(settings_col, slot_n) if slot_n else None
        stats = clone_stats(db, slot_n) if slot_n else {}
        text = mybot_text(slot, stats)
        if edit:
            await safe_edit_or_send(bot, target, text, reply_markup=mybot_markup(slot))
        else:
            await target.answer(text, parse_mode="HTML", reply_markup=mybot_markup(slot))

    @dp.message(Command("mybot"))
    async def cmd_mybot(message: Message):
        await show_mybot(message, message.from_user.id, edit=False)

    @dp.callback_query(F.data == "myclone")
    async def cb_mybot(cq: CallbackQuery):
        await show_mybot(cq.message, cq.from_user.id, edit=True)
        await cq.answer()

    @dp.callback_query(F.data == "myclone_new")
    async def cb_mybot_new(cq: CallbackQuery, state: FSMContext):
        if owner_slot(settings_col, cq.from_user.id) is not None:
            return await cq.answer("Aapka clone already bana hua hai (1 user = 1 bot).",
                                   show_alert=True)
        await state.set_state(MyBotStates.token)
        await cq.message.answer(
            "<h2>🗝 Bot Token</h2>"
            "<blockquote>@BotFather → <code>/newbot</code> → token copy karke yahan bhejo "
            "(jaise <code>123456789:AAH…</code>).<br>"
            "Token save hote hi bot start ho jayega aur <b>tum</b> us bot ke admin hoge.</blockquote>",
            parse_mode="HTML",
            reply_markup=InlineKeyboardMarkup(inline_keyboard=[[
                premium_button(text="❌ Cancel", callback_data="myclone"),
            ]]),
        )
        await cq.answer()

    @dp.message(StateFilter(MyBotStates.token))
    async def on_mybot_token(message: Message, state: FSMContext):
        raw = (message.text or "").strip()
        await state.clear()
        try:
            await message.delete()
        except Exception:
            pass
        if not raw:
            return await message.answer("❌ Token bhejo.", parse_mode="HTML")
        ok, info = await probe_token(raw)
        if not ok:
            return await message.answer(
                f"❌ {escape(info)}", parse_mode="HTML",
                reply_markup=InlineKeyboardMarkup(inline_keyboard=[[
                    premium_button(text="🔄 Try Again", callback_data="myclone_new"),
                ]]),
            )
        try:
            slot_n = create_clone(settings_col, message.from_user.id, raw, username=info)
        except ValueError as exc:
            return await message.answer(f"❌ {escape(str(exc))}", parse_mode="HTML")
        started, start_msg = await start_slot(slot_n, db=db, settings_col=settings_col,
                                              admin_ids=admin_ids)
        await message.answer(
            "<h2>✅ Aapka Bot Ready Hai</h2>"
            "<blockquote>"
            f"🤖 <b>Bot:</b> @{escape(info)}<br>"
            f"🧩 <b>Clone:</b> <code>#{slot_n}</code><br>"
            f"👤 <b>Admin:</b> <code>{message.from_user.id}</code><br>"
            f"📌 <b>Status:</b> {'🟢 running' if started else '⚠️ ' + escape(start_msg)}"
            "</blockquote>"
            "<blockquote>"
            "🔑 Ab apne bot me <code>/admin</code> kholo aur <b>API key</b> + "
            "<b>profit %</b> set karo — uske baad hi stock dikhega."
            "</blockquote>"
            "<p>👇 <i>Bot kholo aur <code>/start</code> dabao:</i></p>",
            parse_mode="HTML",
            reply_markup=InlineKeyboardMarkup(inline_keyboard=[
                [premium_button(text="🚀 Open My Bot", url=f"https://t.me/{info}")],
                [premium_button(text="🔄 Refresh", callback_data="myclone")],
            ]),
        )


__all__ = [
    "CloneApp", "REGISTRY", "api_base", "api_buy", "api_code", "api_countries",
    "api_request", "clone_collections", "clone_settings", "country_rows",
    "delete_slot", "get_config", "get_or_create_clone_user", "hub_markup", "hub_text",
    "main_menu_markup", "master_api_key", "price_inr", "probe_token",
    "register_hub_handlers", "register_user_handlers", "restore_all", "save_slot",
    "set_api_base", "stop_all", "assign_slot", "create_clone", "clone_stats",
    "owner_slot", "next_free_slot", "mybot_markup", "mybot_text", "RESTART_TEXT",
    "LAST_ERROR",
    "set_master_api_key", "slot_config", "slot_markup", "slot_numbers",
    "slot_text", "start_slot", "stop_slot", "update_clone_settings",
    "validate_token", "welcome_text",
]
