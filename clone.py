"""Clone bots — a buyer can run their *own* store bot on their own token.

A clone is a complete, independent store bot:

* **its own token** — stored per slot (`CLONE_BOT_TOKEN1`, `CLONE_BOT_TOKEN2`,
  `CLONE_BOT_TOKEN3` … env fallback, or set from the panel and stored in
  MongoDB), started as a second polling task inside the same worker;
* **its own data** — collections are namespaced `clone<n>_users`,
  `clone<n>_orders`, `clone<n>_deposits`, `clone<n>_settings`; a clone never
  touches the main bot's users, orders or wallet;
* **the owner is the admin** — whoever's token is registered owns that bot and
  can open `/admin` inside it (channels, support, manual UPI/Cwallet details,
  markup, maintenance);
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
import html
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
    UPI_EMOJI_ID,
    premium_button,
    safe_edit_or_send,
    tg_icon,
)

logger = logging.getLogger("clone")

# ===================== configuration =====================
SETTINGS_ID = "clone_bots"
DEFAULT_SLOTS = 3
MAX_SLOTS = 5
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


def slots_count() -> int:
    """How many clone slots this deployment offers (default 3)."""
    try:
        wanted = int(os.getenv("CLONE_SLOTS", str(DEFAULT_SLOTS)))
    except (TypeError, ValueError):
        wanted = DEFAULT_SLOTS
    return max(1, min(wanted, MAX_SLOTS))


def slot_numbers() -> list[int]:
    return list(range(1, slots_count() + 1))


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
    return [slot_config(settings_col, n) for n in slot_numbers()]


def save_slot(settings_col, n: int, *, token=None, owner_id=None, username=None,
              enabled=None, markup=None) -> dict:
    n = int(n)
    if n not in slot_numbers():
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
        self.cols = clone_collections(db, self.slot)
        self.bot = Bot(token=token, default=DefaultBotProperties(parse_mode="HTML"))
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
            "sales_channel": ("📢 Sales Log Channel", "Channel ka ID ya @username bhejo."),
            "admin_channel": ("🛠 Admin Log Channel", "Channel ka ID ya @username bhejo."),
            "support": ("👨‍💻 Support Username", "Support username bhejo (bina @)."),
            "upi_id": ("🏦 UPI ID", "UPI ID bhejo (jaise name@bank)."),
            "upi_name": ("👤 UPI Payee Name", "Payee ka naam bhejo."),
            "cwallet_id": ("🪙 Cwallet ID", "Cwallet manual ID bhejo."),
            "markup": ("🏷 Markup %", "Percentage bhejo (jaise 15)."),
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
            base, key = api_base(self.settings_col), master_api_key(self.settings_col)
            try:
                rows = await asyncio.to_thread(api_countries, base, key, self.markup())
            except ApiError as exc:
                return await safe_edit_or_send(
                    self.bot, target,
                    "<h2>⚠️ Service Busy</h2>"
                    f"<blockquote>{escape(reason_short(str(exc)))}</blockquote>",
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
            base, key = api_base(self.settings_col), master_api_key(self.settings_col)
            try:
                rows = await asyncio.to_thread(api_countries, base, key, self.markup())
            except ApiError as exc:
                return await cq.answer(reason_short(str(exc)), show_alert=True)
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
            base, key = api_base(self.settings_col), master_api_key(self.settings_col)
            await cq.answer("⏳ Number le rahe hain…")
            try:
                rows = await asyncio.to_thread(api_countries, base, key, self.markup())
            except ApiError as exc:
                return await cq.answer(reason_short(str(exc)), show_alert=True)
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
                return await cq.answer(
                    f"❌ Purchase failed — contact support. ({reason_short(str(exc))})",
                    show_alert=True,
                )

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
            base, key = api_base(self.settings_col), master_api_key(self.settings_col)
            await cq.answer("🔄 Code check kar rahe hain…")
            try:
                payload = await asyncio.to_thread(
                    api_code, base, key, f"+{str(order['number']).lstrip('+')}"
                )
            except ApiError as exc:
                return await cq.answer(f"⏳ Code abhi nahi aaya. Thodi der baad try karo.",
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
            key = master_api_key(self.settings_col)
            try:
                buys = len(list(orders.find({})))
                users_count = len(list(users.find({})))
            except Exception:
                buys = users_count = 0
            return (
                "<h2>🛠 Owner Panel</h2>"
                "<blockquote>"
                f"🤖 <b>Clone:</b> #{self.slot} · <code>{escape(self.title)}</code><br>"
                f"👥 <b>Users:</b> <code>{users_count}</code> · "
                f"📦 <b>Orders:</b> <code>{buys}</code><br>"
                f"🏷 <b>Markup:</b> <code>{float(cfg.get('markup') if cfg.get('markup') is not None else self.markup()):g}%</code>"
                "</blockquote>"
                "<blockquote>"
                f"🔑 <b>API Key:</b> <code>{escape(mask_secret_key(key))}</code><br>"
                f"🌐 <b>Endpoint:</b> <code>{escape(api_base(self.settings_col))}</code><br>"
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
            try:
                value: Any = raw
                if field in {"markup", "min_deposit"}:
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
        REGISTRY[self.slot] = self
        logger.info("clone %s started (owner %s)", self.slot, self.owner_id)
        try:
            await self.dp.start_polling(
                self.bot, allowed_updates=self.dp.resolve_used_update_types()
            )
        except asyncio.CancelledError:
            raise
        except Exception as exc:            # a dead clone must never kill the main bot
            logger.error("clone %s polling stopped: %r", self.slot, exc)
        finally:
            REGISTRY.pop(self.slot, None)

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
    app = CloneApp(slot, token, db=db, settings_col=settings_col, owner_id=owner_id,
                   title=f"TGA Store {slot}")
    app.spawn()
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
def hub_text(settings_col) -> str:
    cfg = get_config(settings_col)
    key = str(cfg.get("api_key") or "")
    lines = []
    for slot in all_slots(settings_col):
        state = "🟢 running" if slot["running"] else ("⚪ ready" if slot["token"] else "🔴 empty")
        owner = f"<code>{slot['owner_id']}</code>" if slot["owner_id"] else "—"
        token = mask_token(slot["token"]) if slot["token"] else "Not set"
        which = f" ({slot['token_source']})" if slot["token_source"] else ""
        lines.append(
            f"• <b>#{slot['slot']}</b> {state} · <code>{escape(str(slot['username'] or '—'))}</code><br>"
            f"  🗝 <code>{escape(token)}</code>{which} · 👤 {owner}"
        )
    return (
        "<h2>🤖 Clone Bots</h2>"
        "<blockquote>"
        "Har clone apne token, apne data aur apne admin ke saath chalta hai.<br>"
        "Stock main API se aata hai — sirf ek API key chahiye."
        "</blockquote>"
        "<blockquote>"
        f"🔑 <b>Master API Key:</b> <code>{escape(mask_secret_key(key) if key else 'Not set')}</code><br>"
        f"🌐 <b>API Endpoint:</b> <code>{escape(api_base(settings_col))}</code><br>"
        f"🏷 <b>Default Markup:</b> <code>{default_markup(settings_col):g}%</code><br>"
        f"🧩 <b>Slots:</b> <code>{len(slot_numbers())}</code>"
        "</blockquote>"
        "<blockquote>" + "<br>".join(lines) + "</blockquote>"
        "<p>👇 <i>Slot chuno, ya API key set karo:</i></p>"
    )


def hub_markup(settings_col) -> InlineKeyboardMarkup:
    rows = [[premium_button(text=f"🧩 Clone {slot['slot']}", callback_data=f"clone_slot:{slot['slot']}")]
            for slot in all_slots(settings_col)]
    rows.append([premium_button(text="🔑 Master API Key", callback_data="clone_setkey",
                                icon_custom_emoji_id=API_DOCS_EMOJI_ID)])
    rows.append([premium_button(text="🌐 API Endpoint", callback_data="clone_setbase")])
    rows.append([premium_button(text="🏷 Default Markup", callback_data="clone_setmarkup")])
    rows.append([premium_button(text="🔄 Refresh", callback_data="clone_home"),
                 premium_button(text="⬅️ Admin Panel", callback_data="admin_refresh")])
    return InlineKeyboardMarkup(inline_keyboard=rows)


def slot_text(settings_col, slot: dict) -> str:
    key = master_api_key(settings_col)
    return (
        f"<h2>🧩 Clone #{slot['slot']}</h2>"
        "<blockquote>"
        f"📌 <b>Status:</b> {'🟢 running' if slot['running'] else ('⚪ ready' if slot['token'] else '🔴 empty')}<br>"
        f"🗝 <b>Token:</b> <code>{escape(mask_token(slot['token']) if slot['token'] else 'Not set')}</code>"
        f"{' · ' + escape(str(slot['token_source'])) if slot['token_source'] else ''}<br>"
        f"👤 <b>Owner:</b> <code>{slot['owner_id'] if slot['owner_id'] else '—'}</code><br>"
        f"🤖 <b>Bot:</b> @{escape(slot['username'] or '—')}"
        "</blockquote>"
        "<blockquote>"
        f"🔑 <b>API Key:</b> <code>{escape(mask_secret_key(key) if key else 'Not set')}</code><br>"
        f"🌐 <b>Endpoint:</b> <code>{escape(api_base(settings_col))}</code>"
        "</blockquote>"
        "<p>👇 <i>Token set karo → owner ban jayega → start karo:</i></p>"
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
            await safe_edit_or_send(bot, target, hub_text(settings_col),
                                    reply_markup=hub_markup(settings_col))
        else:
            await target.answer(hub_text(settings_col), parse_mode="HTML",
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
                                slot_text(settings_col, slot), reply_markup=slot_markup(slot))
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
        try:
            save_slot(settings_col, n, token=raw, username=info,
                      owner_id=slot_config(settings_col, n).get("owner_id") or message.from_user.id,
                      enabled=True)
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


__all__ = [
    "CloneApp", "REGISTRY", "api_base", "api_buy", "api_code", "api_countries",
    "api_request", "clone_collections", "clone_settings", "country_rows",
    "delete_slot", "get_config", "get_or_create_clone_user", "hub_markup", "hub_text",
    "main_menu_markup", "master_api_key", "price_inr", "probe_token",
    "register_hub_handlers", "restore_all", "save_slot", "set_api_base", "stop_all",
    "set_master_api_key", "slot_config", "slot_markup", "slot_numbers",
    "slot_text", "start_slot", "stop_slot", "update_clone_settings",
    "validate_token", "welcome_text",
]
