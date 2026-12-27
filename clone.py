"""Clone bots — a buyer can run their *own* store bot on their own token.

Module map (small pieces, each easy to read):

* :mod:`clone_core` — slots, per-clone settings, wallet maths, API client.
* :mod:`clone_pay`  — the owner's own payment gateways + English setup guides.
* :mod:`clone_ui`   — every screen and keyboard (English, main-bot styling).
* :mod:`clone_app`  — :class:`CloneApp`: one live clone bot per slot.
* this module       — admin hub inside the main bot, the user “My Own Bot”
  flow, and the start / stop lifecycle.

Rules

* **one user = one clone bot**, and one bot token can never run twice;
* the owner sets his **own** stock API key and profit % inside his clone:
  ``/admin`` → 🔑 API & Stock · 🏷 Pricing;
* the owner sets his **own** payment accounts (FamPay, UPI gateway, Binance
  Pay, OxaPay, manual UPI) with a built-in guide;
* 🚀 **Social Media Services** sits directly under ✈️ Buy Telegram and really
  sells: the buyer pays from the clone wallet, the clone's own bot polls the
  order, and the store's own log gets a copy that ends with
  **“Purchased via Clone Bot”**;
* the main bot's admin panel lists every clone with live users / orders / sales
  and can start, restart, stop or delete it;
* a worker restart messages every clone owner ``✅ Bot Restarted Successfully``
  (never on the very first start).
"""

from __future__ import annotations

import asyncio
import logging
import os
from datetime import datetime, timedelta, timezone
from typing import Callable

from aiogram import F
from aiogram.filters import Command, StateFilter
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.types import (
    CallbackQuery,
    InlineKeyboardMarkup,
    Message,
)

import clone_i18n
import clone_pay  # noqa: F401  (re-exported: payment helpers)
import i18n
import clone_ui as ui
from clone_app import CloneApp
from clone_core import (  # noqa: F401  (re-exported for bot.py / tests / harness)
    DEFAULT_MIN_DEPOSIT,
    DEFAULT_REFERRAL_PERCENT,
    DEFAULT_SLOTS,
    LAST_ERROR,
    MAX_SLOTS,
    REGISTRY,
    RESTART_TEXT,
    SETTINGS_ID,
    TASKS,
    ApiError,
    all_slots,
    api_base,
    api_buy,
    api_code,
    api_countries,
    api_price_inr,
    api_request,
    assign_slot,
    clone_collections,
    clone_settings,
    clone_stats,
    country_rows,
    create_clone,
    credit_balance,
    default_markup,
    delete_slot,
    disconnect_slot,
    effective_profit,
    main_store_balance,
    main_store_credit,
    main_store_debit,
    migrate_slot_data,
    owner_collections,
    get_config,
    get_or_create_clone_user,
    invalidate,
    mask_secret_key,
    mask_token,
    money,
    next_free_slot,
    owner_slot,
    price_inr,
    reason_short,
    save_slot,
    set_api_base,
    set_clone_api_key,
    set_default_markup,
    slot_config,
    slot_numbers,
    token_in_use,
    update_clone_settings,
    validate_token,
)
from clone_pay import PROVIDER_ORDER, PROVIDERS, available_methods, provider_ready

logger = logging.getLogger("clone")

# ==========================================================================
#  launch schedule — clone creation opens on 20 November (UTC)
#  Already created clones are never touched: they keep running exactly as
#  they are, before, on and after that date.
# ==========================================================================
CLONE_LAUNCH_DEFAULT = datetime(2026, 11, 20, 0, 0, tzinfo=timezone.utc)


def clone_launch_at() -> datetime:
    """The moment new clones can be created (``CLONE_LAUNCH_AT`` overrides)."""
    raw = str(os.getenv("CLONE_LAUNCH_AT") or "").strip()
    if not raw:
        return CLONE_LAUNCH_DEFAULT
    for fmt in ("%Y-%m-%d", "%Y-%m-%dT%H:%M", "%Y-%m-%d %H:%M"):
        try:
            parsed = datetime.strptime(raw, fmt)
            return parsed.replace(tzinfo=timezone.utc)
        except ValueError:
            continue
    return CLONE_LAUNCH_DEFAULT


def clone_creation_open(now: datetime | None = None) -> bool:
    """``True`` once the launch date has arrived (UTC)."""
    now = now or datetime.now(timezone.utc)
    return now >= clone_launch_at()


def clone_launch_label(user: dict | None = None) -> str:
    """“20 November 2026” in the user's language (month names localised)."""
    moment = clone_launch_at()
    lang = clone_i18n.language_of(user or {})
    months = {
        "en": ("January February March April May June July August September October "
               "November December").split(),
        "ru": ("января февраля марта апреля мая июня июля августа сентября октября "
               "ноября декабря").split(),
        "ar": ("يناير فبراير مارس أبريل مايو يونيو يوليو أغسطس سبتمبر أكتوبر نوفمبر "
               "ديسمبر").split(),
        "zh": [f"{i}月" for i in range(1, 13)],
        "id": ("Januari Februari Maret April Mei Juni Juli Agustus September Oktober "
               "November Desember").split(),
    }.get(lang, None) or ("January February March April May June July August September "
                          "October November December").split()
    if lang == "zh":
        return f"{moment.year}年{months[moment.month - 1]}{moment.day}日"
    return f"{moment.day} {months[moment.month - 1]} {moment.year}"


def main_menu_markup(user: dict | None = None):
    """Main menu: Buy · Recharge/Account · Refer/More · Support."""
    return ui.main_menu_markup(user)


def more_markup(user: dict | None = None):
    """More menu: Balance/Transfer · Redeem/History · Settings."""
    return ui.more_markup(user)


def countries_markup(rows: list[dict], page: int, user: dict | None = None):
    return ui.countries_markup(rows, page, user)


# ==========================================================================
#  lifecycle
# ==========================================================================
async def probe_token(token: str) -> tuple[bool, str]:
    """Check a token with ``getMe``. Returns ``(ok, username_or_error)``."""
    from aiogram import Bot

    try:
        token = validate_token(token)
    except ValueError as exc:
        return False, str(exc)
    temp = Bot(token=token)
    try:
        me = await temp.get_me()
        return True, str(getattr(me, "username", "") or "")
    except Exception as exc:
        return False, f"This token does not work: {exc}"
    finally:
        try:
            await temp.session.close()
        except Exception:
            pass


async def start_slot(slot: int, *, db, settings_col, admin_ids=()) -> tuple[bool, str]:
    """Start (or restart) one clone from its saved/env token. Never raises."""
    slot = int(slot)
    if slot in REGISTRY:
        await stop_slot(slot)
    cfg = slot_config(settings_col, slot)
    token = cfg.get("token")
    if not token:
        return False, "No token is saved in this slot."
    owner_id = cfg.get("owner_id")
    if owner_id is None and admin_ids:
        owner_id = int(list(admin_ids)[0])
    # legacy per-slot data (older builds) moves to the owner's own collections
    migrate_slot_data(db, settings_col, slot)
    try:
        app = CloneApp(slot, token, db=db, settings_col=settings_col,
                       owner_id=owner_id, title=f"Store {slot}")
        app.spawn()
    except Exception as exc:
        LAST_ERROR[slot] = f"{type(exc).__name__}: {exc}"[:160]
        logger.error("clone %s failed to build: %r", slot, exc)
        return False, f"Clone #{slot} could not start: {exc}"
    await asyncio.sleep(0)
    return True, f"Clone #{slot} started."


async def stop_slot(slot: int) -> tuple[bool, str]:
    slot = int(slot)
    app = REGISTRY.pop(slot, None)
    task = TASKS.pop(slot, None)
    if app is None and task is None:
        return False, "This clone is not running."
    if app is not None:
        await app.stop()
    if task is not None and not task.done():
        task.cancel()
        try:
            await task
        except BaseException:
            pass
    return True, f"Clone #{slot} stopped."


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


# ==========================================================================
#  admin hub inside the main bot
# ==========================================================================
def slot_state_text(slot: dict) -> str:
    if slot["running"]:
        return "🟢 running"
    return "⏸ stopped" if slot["token"] else "🔴 empty"


def _esc(value) -> str:
    from html import escape
    return escape(str(value if value is not None else ""))


def hub_text(settings_col, db=None) -> str:
    slots = all_slots(settings_col)
    used = [sl for sl in slots if sl["token"]]
    running = [sl for sl in used if sl["running"]]
    totals = {"users": 0, "orders": 0, "sales": 0.0}
    lines = []
    for slot in used:
        stats = clone_stats(db, slot["slot"], slot["owner_id"])
        totals["users"] += stats["users"]
        totals["orders"] += stats["orders"]
        totals["sales"] += stats["sales"]
        owner = str(slot["owner_id"]) if slot["owner_id"] else "—"
        error = LAST_ERROR.get(slot["slot"])
        lines.append(
            f"• <b>#{slot['slot']}</b> {slot_state_text(slot)} · "
            f"@{_esc(slot['username'] or '—')}<br>"
            f"  👤 <code>{owner}</code> · 👥 <code>{stats['users']:,}</code> users · "
            f"💰 <code>{money(stats['sales'])}</code> · 🛒 <code>{stats['orders']:,}</code>"
            + (f"<br>  ⚠️ {_esc(error)}" if error and not slot["running"] else "")
        )
    if not lines:
        lines = ["• No clone yet — a user creates one from <b>More → 🤖 Create My Own Bot</b>."]
    return (
        "<h2>🤖 Clone Bots</h2>"
        "<blockquote>"
        "Every clone runs on its own token, its own data and its own owner.<br>"
        "The owner sets his own API key, profit % and gateways inside his bot "
        "(<code>/admin</code>)."
        "</blockquote>"
        "<blockquote>"
        f"🧩 <b>Clones:</b> <code>{len(used)}</code> · "
        f"🟢 <b>Running:</b> <code>{len(running)}</code><br>"
        f"👥 <b>Total users:</b> <code>{totals['users']:,}</code> · "
        f"💰 <b>Total sales:</b> <code>{money(totals['sales'])}</code><br>"
        f"🏷 <b>Default profit:</b> <code>{default_markup(settings_col):g}%</code> · "
        f"🧩 <b>Slots:</b> <code>{len(slots)}</code>"
        "</blockquote>"
        "<blockquote>" + "<br>".join(lines) + "</blockquote>"
        "<p>👇 <i>Pick a clone — start / restart / stop / disconnect from here:</i></p>"
    )


def hub_markup(settings_col) -> InlineKeyboardMarkup:
    rows = []
    empty_left = 3
    for slot in all_slots(settings_col):
        if not slot["token"]:
            if empty_left <= 0:
                continue
            empty_left -= 1
        dot = "🟢" if slot["running"] else ("⚪" if slot["token"] else "➕")
        label = (f"{dot} {slot['slot']} @{slot['username']}" if slot["token"]
                 else f"➕ Clone {slot['slot']}")
        rows.append([ui.premium_button(text=label[:28],
                                       callback_data=f"clone_slot:{slot['slot']}")])
    rows.append([ui.premium_button(text="📖 How It Works", callback_data="clone_guide",
                                   icon_custom_emoji_id=ui.API_DOCS_EMOJI_ID)])
    rows.append([ui.premium_button(text="🌐 API Endpoint", callback_data="clone_setbase")])
    rows.append([ui.premium_button(text="🏷 Default Profit %", callback_data="clone_setmarkup")])
    rows.append([ui.premium_button(text="🔄 Refresh", callback_data="clone_home"),
                 ui.premium_button(text="⬅️ Admin Panel", callback_data="admin_refresh")])
    return InlineKeyboardMarkup(inline_keyboard=rows)


def slot_text(settings_col, slot: dict, db=None) -> str:
    stats = clone_stats(db, slot["slot"], slot["owner_id"])
    error = LAST_ERROR.get(slot["slot"])
    return (
        f"<h2>🧩 Clone #{slot['slot']}</h2>"
        "<blockquote>"
        f"📌 <b>Status:</b> {slot_state_text(slot)}<br>"
        f"🤖 <b>Bot:</b> @{_esc(slot['username'] or '—')}<br>"
        f"👤 <b>Owner:</b> <code>{slot['owner_id'] if slot['owner_id'] else '—'}</code><br>"
        f"🗝 <b>Token:</b> "
        f"<code>{_esc(mask_token(slot['token']) if slot['token'] else 'Not set')}</code>"
        f"{' · ' + _esc(str(slot['token_source'])) if slot['token_source'] else ''}"
        "</blockquote>"
        "<blockquote>"
        f"👥 <b>Users:</b> <code>{stats['users']:,}</code> · "
        f"🛒 <b>Orders:</b> <code>{stats['orders']:,}</code><br>"
        f"💰 <b>Sales:</b> <code>{money(stats['sales'])}</code> · "
        f"💳 <b>Recharges:</b> <code>{money(stats['deposits'])}</code>"
        "</blockquote>"
        "<blockquote>"
        "⏸ <b>Stop</b> only pauses the bot — the token stays.<br>"
        "🚪 <b>Disconnect</b> removes the token and frees the slot for a new bot."
        "</blockquote>"
        + (f"<blockquote>⚠️ <b>Last error:</b> "
           f"<code>{_esc(error)}</code></blockquote>" if error and not slot["running"] else "")
        + "<p>👇 <i>Actions:</i></p>"
    )


def slot_markup(slot: dict) -> InlineKeyboardMarkup:
    n = slot["slot"]
    rows = [[ui.premium_button(text="🗝 Set / Replace Token", callback_data=f"clone_new:{n}")]]
    rows.append([ui.premium_button(text="👤 Set Owner", callback_data=f"clone_owner:{n}")])
    actions = []
    if slot["token"]:
        actions.append(ui.premium_button(
            text="🔄 Restart" if slot["running"] else "▶️ Start",
            callback_data=f"clone_start:{n}",
        ))
    if slot["running"]:
        actions.append(ui.premium_button(text="⏸ Stop", callback_data=f"clone_stop:{n}"))
    if actions:
        rows.append(actions)
    if slot["token"]:
        rows.append([ui.premium_button(text="🚪 Disconnect", callback_data=f"clone_del:{n}")])
    rows.append([ui.premium_button(text="⬅️ Clone Bots", callback_data="clone_home")])
    return InlineKeyboardMarkup(inline_keyboard=rows)


def guide_text() -> str:
    """Admin-facing guide: how a user gets his own store bot."""
    return (
        "<h2>📖 Clone Bots — How It Works</h2>"
        "<blockquote>"
        "<b>What a clone is</b><br>"
        "A second store bot on the buyer's own token. He names it, prices it, keeps "
        "his own balance and his own payment accounts — data never mixes with this "
        "bot."
        "</blockquote>"
        "<blockquote>"
        "<b>How a user creates one</b><br>"
        "1️⃣ He opens this bot → <b>➕ More → 🤖 My Own Bot</b><br>"
        "2️⃣ He goes to <b>@BotFather</b> → <code>/newbot</code> → name + username<br>"
        "3️⃣ BotFather gives a token (<code>123456789:AAH…</code>) — he sends it here<br>"
        "4️⃣ The bot starts instantly and <b>he</b> becomes its admin"
        "</blockquote>"
        "<blockquote>"
        "<b>What he does inside his bot</b><br>"
        "• <code>/admin → 🔑 API &amp; Stock</code> — paste the API key he bought "
        "from you (without it his shop shows “Service Busy”)<br>"
        "• <code>🏷 Pricing</code> — his profit % over your price<br>"
        "• <code>💳 Payments</code> — his own FamPay / UPI / Binance / OxaPay accounts<br>"
        "• <code>💼 Business</code> — store name, support, log channels"
        "</blockquote>"
        "<blockquote>"
        "<b>Controls</b><br>"
        "▶️ <b>Start</b> — turn the bot on<br>"
        "⏸ <b>Stop</b> — pause it, the token stays saved<br>"
        "🚪 <b>Disconnect</b> — free the slot so a new bot can take it<br>"
        "🗝 <b>Set Token</b> — replace a dead token, same slot and owner"
        "</blockquote>"
        "<p>👇 <i>Everything is per owner: one person can run only one bot.</i></p>"
    )


def guide_markup() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=[
        [ui.premium_button(text="⬅️ Clone Bots", callback_data="clone_home")],
    ])


def register_hub_handlers(dp, *, bot, settings_col, db, admin_ids,
                          is_admin: Callable[[int], bool]):
    """Admin-only hub inside the main bot (``/clone`` + 🤖 Clone Bots)."""

    class HubStates(StatesGroup):
        token = State()
        owner = State()
        api_base = State()
        markup = State()

    async def show_hub(target, edit: bool = True):
        if edit:
            await ui.safe_edit_or_send(bot, target, hub_text(settings_col, db),
                                       reply_markup=hub_markup(settings_col))
        else:
            await target.answer(hub_text(settings_col, db), parse_mode="HTML",
                                reply_markup=hub_markup(settings_col))

    @dp.message(Command("clone"))
    async def cmd_clone(message: Message, state: FSMContext):
        if not is_admin(message.from_user.id):
            return await message.answer("⛔ This feature is for admins only.")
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
        await ui.safe_edit_or_send(bot, cq.message, slot_text(settings_col, slot, db),
                                   reply_markup=slot_markup(slot))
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
            "<blockquote>Send the full token from @BotFather "
            "(<code>123456789:AAH…</code>).<br>"
            "The owner keeps his own admin panel inside that bot.</blockquote>",
            parse_mode="HTML",
            reply_markup=InlineKeyboardMarkup(inline_keyboard=[[
                ui.premium_button(text="❌ Cancel", callback_data="clone_home"),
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
            return await message.answer(
                f"❌ {_esc(info)}", parse_mode="HTML",
                reply_markup=InlineKeyboardMarkup(inline_keyboard=[[
                    ui.premium_button(text="🔄 Try Again",
                                      callback_data=f"clone_new:{n}"),
                ]]),
            )
        owner_id = slot_config(settings_col, n).get("owner_id") or message.from_user.id
        try:
            assign_slot(settings_col, n, token=raw, owner_id=owner_id, username=info)
        except ValueError as exc:
            return await message.answer(f"❌ {_esc(str(exc))}", parse_mode="HTML")
        started, msg = await start_slot(n, db=db, settings_col=settings_col,
                                        admin_ids=admin_ids)
        await message.answer(
            f"<h2>{'✅ Clone Ready' if started else '⚠️ Clone Saved'}</h2>"
            "<blockquote>"
            f"🤖 <b>Bot:</b> @{_esc(info)}<br>"
            f"🗝 <b>Token:</b> <code>{_esc(mask_token(raw))}</code><br>"
            f"👤 <b>Owner:</b> <code>{owner_id}</code><br>"
            f"📌 <b>Status:</b> {'🟢 running' if started else _esc(msg)}"
            "</blockquote>"
            "<p>👇 <i>The owner now opens <code>/admin</code> in that bot to add his API "
            "key, profit % and payment methods.</i></p>",
            parse_mode="HTML",
            reply_markup=hub_markup(settings_col),
        )

    @dp.callback_query(F.data.startswith("clone_start:"))
    async def cb_start(cq: CallbackQuery):
        if not is_admin(cq.from_user.id):
            return await cq.answer("⛔ Admin only.", show_alert=True)
        n = int(cq.data.split(":", 1)[1])
        save_slot(settings_col, n, enabled=True)
        ok, msg = await start_slot(n, db=db, settings_col=settings_col,
                                   admin_ids=admin_ids)
        await show_hub(cq.message, edit=True)
        await cq.answer(msg, show_alert=not ok)

    @dp.callback_query(F.data.startswith("clone_stop:"))
    async def cb_stop(cq: CallbackQuery):
        if not is_admin(cq.from_user.id):
            return await cq.answer("⛔ Admin only.", show_alert=True)
        n = int(cq.data.split(":", 1)[1])
        ok, msg = await stop_slot(n)
        save_slot(settings_col, n, enabled=False)
        await show_hub(cq.message, edit=True)
        await cq.answer(msg, show_alert=not ok)

    @dp.callback_query(F.data == "clone_guide")
    async def cb_guide(cq: CallbackQuery):
        if not is_admin(cq.from_user.id):
            return await cq.answer("⛔ Admin only.", show_alert=True)
        await ui.safe_edit_or_send(bot, cq.message, guide_text(),
                                   reply_markup=guide_markup())
        await cq.answer()

    @dp.callback_query(F.data.startswith("clone_del:"))
    async def cb_del(cq: CallbackQuery):
        """Disconnect: stop the bot and free the slot (data stays with the owner)."""
        if not is_admin(cq.from_user.id):
            return await cq.answer("⛔ Admin only.", show_alert=True)
        n = int(cq.data.split(":", 1)[1])
        slot = slot_config(settings_col, n)
        await ui.safe_edit_or_send(
            bot, cq.message,
            f"<h2>🚪 Disconnect #{n}?</h2>"
            "<blockquote>"
            f"🤖 <b>Bot:</b> @{_esc(slot['username'] or '—')}<br>"
            f"👤 <b>Owner:</b> <code>{slot['owner_id'] or '—'}</code>"
            "</blockquote>"
            "<blockquote>The bot stops and its token is removed, so this slot can "
            "take a new bot.<br>⏸ Use <b>Stop</b> instead if you only want to pause "
            "it.</blockquote>",
            reply_markup=InlineKeyboardMarkup(inline_keyboard=[
                [ui.premium_button(text="🚪 Yes, Disconnect",
                                   callback_data=f"clone_del_yes:{n}")],
                [ui.premium_button(text="⬅️ Back", callback_data=f"clone_slot:{n}")],
            ]),
        )
        await cq.answer()

    @dp.callback_query(F.data.startswith("clone_del_yes:"))
    async def cb_del_yes(cq: CallbackQuery):
        if not is_admin(cq.from_user.id):
            return await cq.answer("⛔ Admin only.", show_alert=True)
        n = int(cq.data.split(":", 1)[1])
        await stop_slot(n)
        disconnect_slot(settings_col, n)
        LAST_ERROR.pop(n, None)
        await show_hub(cq.message, edit=True)
        await cq.answer(f"🚪 Clone #{n} disconnected")

    @dp.callback_query(F.data.startswith("clone_owner:"))
    async def cb_owner(cq: CallbackQuery, state: FSMContext):
        if not is_admin(cq.from_user.id):
            return await cq.answer("⛔ Admin only.", show_alert=True)
        n = int(cq.data.split(":", 1)[1])
        await state.set_state(HubStates.owner)
        await state.update_data(slot=n)
        await cq.message.answer(
            f"<h2>👤 Clone #{n} — Owner</h2>"
            "<blockquote>Send the numeric Telegram ID of the owner. That user gets the "
            "admin panel inside this clone.</blockquote>",
            parse_mode="HTML",
            reply_markup=InlineKeyboardMarkup(inline_keyboard=[[
                ui.premium_button(text="❌ Cancel", callback_data="clone_home"),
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
            return await message.answer("❌ Send a numeric Telegram ID.")
        other = owner_slot(settings_col, int(raw))
        if other is not None and int(other) != n:
            return await message.answer(
                f"❌ That user already owns <b>Clone #{other}</b> — one user can create "
                "only one clone bot.", parse_mode="HTML")
        save_slot(settings_col, n, owner_id=int(raw))
        restarted = ""
        if slot_config(settings_col, n).get("token"):
            ok, _msg = await start_slot(n, db=db, settings_col=settings_col,
                                        admin_ids=admin_ids)
            restarted = " · restarted" if ok else ""
        await message.answer(
            f"✅ Clone #{n} owner set to <code>{int(raw)}</code>{restarted}.",
            parse_mode="HTML", reply_markup=hub_markup(settings_col))

    # ---------- shared settings ----------
    @dp.callback_query(F.data == "clone_setbase")
    async def cb_setbase(cq: CallbackQuery, state: FSMContext):
        if not is_admin(cq.from_user.id):
            return await cq.answer("⛔ Admin only.", show_alert=True)
        await state.set_state(HubStates.api_base)
        await cq.message.answer(
            "<h2>🌐 API Endpoint</h2>"
            f"<blockquote>Current: <code>{_esc(api_base(settings_col))}</code><br>"
            "Send the full store API URL (for example "
            "<code>https://host/api/v1</code>).<br>"
            "⚠️ Clones never see or change this — it stays inside the main bot."
            "</blockquote>",
            parse_mode="HTML",
            reply_markup=InlineKeyboardMarkup(inline_keyboard=[[
                ui.premium_button(text="❌ Cancel", callback_data="clone_home"),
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
            return await message.answer(f"❌ {_esc(str(exc))}", parse_mode="HTML")
        await message.answer("✅ API endpoint saved.", parse_mode="HTML",
                             reply_markup=hub_markup(settings_col))

    @dp.callback_query(F.data == "clone_setmarkup")
    async def cb_setmarkup(cq: CallbackQuery, state: FSMContext):
        if not is_admin(cq.from_user.id):
            return await cq.answer("⛔ Admin only.", show_alert=True)
        await state.set_state(HubStates.markup)
        await cq.message.answer(
            "<h2>🏷 Default Profit %</h2>"
            f"<blockquote>Current: <code>{default_markup(settings_col):g}%</code><br>"
            "A clone uses this only until its owner sets his own profit.</blockquote>",
            parse_mode="HTML",
            reply_markup=InlineKeyboardMarkup(inline_keyboard=[[
                ui.premium_button(text="❌ Cancel", callback_data="clone_home"),
            ]]),
        )
        await cq.answer()

    @dp.message(StateFilter(HubStates.markup))
    async def on_markup(message: Message, state: FSMContext):
        if not is_admin(message.from_user.id):
            return
        await state.clear()
        try:
            value = set_default_markup(settings_col, message.text or "")
        except ValueError as exc:
            return await message.answer(f"❌ {_esc(str(exc))}", parse_mode="HTML")
        await message.answer(f"✅ Default profit {value:g}% saved.",
                             parse_mode="HTML", reply_markup=hub_markup(settings_col))


# ==========================================================================
#  user side: “My Own Bot” (1 user = 1 clone)
# ==========================================================================
def soon_text(user: dict | None = None) -> str:
    """Professional “Bot Clone — Available Soon” card (localised)."""
    return (
        f"<h2>{clone_i18n.t(user, 'soon_title')}</h2>"
        f"<blockquote>{clone_i18n.t(user, 'soon_intro')}</blockquote>"
        "<blockquote>"
        f"{clone_i18n.t(user, 'soon_date', date=clone_launch_label(user))}<br>"
        f"{clone_i18n.t(user, 'soon_features')}"
        "</blockquote>"
        f"<blockquote>{clone_i18n.t(user, 'soon_footer')}</blockquote>"
    )


def soon_markup(user: dict | None = None) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=[
        [ui.premium_button(text=clone_i18n.t(user, "soon_btn"),
                           callback_data="myclone_notify")],
        [ui.premium_button(text=f"⬅️ {_back_label(user)}", callback_data="more_menu")],
    ])


def _back_label(user: dict | None = None) -> str:
    """Localised “Back” for the main-bot side (main i18n catalogue)."""
    try:
        return i18n.tr(user or {}, "back")
    except Exception:                                  # pragma: no cover
        return "Back"


def mybot_menu_label(user: dict | None = None, *, has_bot: bool = False) -> str:
    """More-menu label: “Create My Own Bot” before, “My Clone Bot” after."""
    key = "menu_my_bot" if has_bot else "menu_create_bot"
    return f"🤖 {clone_i18n.t(user, key)}"


def mybot_text(slot: dict | None, stats: dict, *, bot_name: str = "",
               user: dict | None = None) -> str:
    """Create screen (no bot yet) or the live card of the user's own clone."""
    if slot is None:
        return (
            f"<h2>🤖 {clone_i18n.t(user, 'menu_create_bot')}</h2>"
            f"<blockquote>{clone_i18n.t(user, 'mybot_intro')}</blockquote>"
            f"<blockquote>{clone_i18n.t(user, 'mybot_howto')}</blockquote>"
            f"<blockquote>{clone_i18n.t(user, 'mybot_after')}</blockquote>"
            f"<p>👇 <i>{clone_i18n.t(user, 'mybot_ready')}</i></p>"
        )
    name = bot_name or f"Clone #{slot['slot']}"
    running = bool(slot["running"])
    status = clone_i18n.t(user, "stat_running" if running else "stat_stopped")
    hint = clone_i18n.t(user, "mybot_live_hint" if running else "mybot_off_hint")
    return (
        f"<h2>🤖 {clone_i18n.t(user, 'menu_my_bot')} — {_esc(name)}</h2>"
        "<blockquote>"
        f"{clone_i18n.t(user, 'lbl_bot')} @{_esc(slot['username'] or '—')}<br>"
        f"{clone_i18n.t(user, 'lbl_status')} {status}<br>"
        f"{clone_i18n.t(user, 'lbl_users')} <code>{stats.get('users', 0):,}</code> · "
        f"{clone_i18n.t(user, 'lbl_orders')} <code>{stats.get('orders', 0):,}</code><br>"
        f"{clone_i18n.t(user, 'lbl_sales')} <code>{money(stats.get('sales'))}</code>"
        "</blockquote>"
        "<blockquote>"
        f"{hint}<br>"
        f"{clone_i18n.t(user, 'mybot_admin_hint')}"
        "</blockquote>"
        "<blockquote>"
        f"{clone_i18n.t(user, 'mybot_stop_hint')}<br>"
        f"{clone_i18n.t(user, 'mybot_disconnect_hint')}"
        "</blockquote>"
    )


def mybot_markup(slot: dict | None, user: dict | None = None) -> InlineKeyboardMarkup:
    if slot is None:
        return InlineKeyboardMarkup(inline_keyboard=[
            [ui.premium_button(text=clone_i18n.t(user, "btn_create_bot"),
                               callback_data="myclone_new")],
            [ui.premium_button(text=f"⬅️ {_back_label(user)}", callback_data="more_menu")],
        ])
    rows = []
    if slot["username"]:
        rows.append([ui.premium_button(text=clone_i18n.t(user, "btn_open_bot"),
                                       url=f"https://t.me/{slot['username']}")])
    if slot["running"]:
        rows.append([ui.premium_button(text=clone_i18n.t(user, "btn_stop_bot"),
                                       callback_data="myclone_stop"),
                     ui.premium_button(text=clone_i18n.t(user, "btn_refresh_bot"),
                                       callback_data="myclone")])
    else:
        rows.append([ui.premium_button(text=clone_i18n.t(user, "btn_start_bot"),
                                       callback_data="myclone_start"),
                     ui.premium_button(text=clone_i18n.t(user, "btn_refresh_bot"),
                                       callback_data="myclone")])
    rows.append([ui.premium_button(text=clone_i18n.t(user, "btn_disconnect_bot"),
                                   callback_data="myclone_disconnect")])
    rows.append([ui.premium_button(text=f"⬅️ {_back_label(user)}",
                                   callback_data="more_menu")])
    return InlineKeyboardMarkup(inline_keyboard=rows)


def register_user_handlers(dp, *, bot, settings_col, db, admin_ids=()) -> None:
    """*Create My Own Bot* in the main bot: one clone per user, two taps.

    Creation unlocks on **20 November** (``CLONE_LAUNCH_AT``). Clones that were
    created earlier keep running exactly as they are — before the date, while
    the shop shows “Bot Clone Available Soon”, and after it.
    """

    class MyBotStates(StatesGroup):
        token = State()

    def user_doc(user_id) -> dict:
        try:
            return db["users"].find_one({"_id": int(user_id)}) or {}
        except Exception:                                  # pragma: no cover
            return {}

    async def show_mybot(target, user_id, edit=True):
        slot_n = owner_slot(settings_col, user_id)
        slot = slot_config(settings_col, slot_n) if slot_n else None
        account = user_doc(user_id)
        if slot is None and not clone_creation_open():
            text, markup = soon_text(account), soon_markup(account)
        else:
            stats = clone_stats(db, slot_n, user_id) if slot_n else {}
            name = ""
            if slot_n:
                name = str(clone_settings(
                    clone_collections(db, slot_n, user_id)["settings"])
                    .get("bot_name") or slot["username"] or "")
            text = mybot_text(slot, stats, bot_name=name, user=account)
            markup = mybot_markup(slot, account)
        if edit:
            await ui.safe_edit_or_send(bot, target, text, reply_markup=markup)
        else:
            await target.answer(text, parse_mode="HTML", reply_markup=markup)

    @dp.message(Command("mybot"))
    async def cmd_mybot(message: Message):
        await show_mybot(message, message.from_user.id, edit=False)

    @dp.callback_query(F.data == "myclone")
    async def cb_mybot(cq: CallbackQuery):
        await show_mybot(cq.message, cq.from_user.id, edit=True)
        await cq.answer()

    @dp.callback_query(F.data == "myclone_notify")
    async def cb_mybot_notify(cq: CallbackQuery):
        """“Notify me” on the Available Soon card — the user is put on the list."""
        try:
            settings_col.update_one(
                {"_id": f"clone_notify:{int(cq.from_user.id)}"},
                {"$set": {"user_id": int(cq.from_user.id),
                          "username": cq.from_user.username or "",
                          "notified_at": None,
                          "created_at": str(clone_launch_at())}},
                upsert=True,
            )
        except Exception as exc:                          # pragma: no cover
            logger.warning("clone notify save failed: %r", exc)
        await cq.answer(clone_i18n.t(user_doc(cq.from_user.id), "soon_notified"),
                        show_alert=True)

    @dp.callback_query(F.data == "myclone_start")
    async def cb_mybot_start(cq: CallbackQuery):
        slot_n = owner_slot(settings_col, cq.from_user.id)
        if slot_n is None:
            return await cq.answer("You have no bot yet — create one first.",
                                   show_alert=True)
        if not slot_config(settings_col, slot_n)["token"]:
            return await cq.answer("This bot has no token saved.", show_alert=True)
        save_slot(settings_col, slot_n, enabled=True)
        ok, msg = await start_slot(slot_n, db=db, settings_col=settings_col,
                                   admin_ids=admin_ids)
        await show_mybot(cq.message, cq.from_user.id, edit=True)
        await cq.answer("▶️ Bot started" if ok else f"⚠️ {msg}", show_alert=not ok)

    @dp.callback_query(F.data == "myclone_stop")
    async def cb_mybot_stop(cq: CallbackQuery):
        slot_n = owner_slot(settings_col, cq.from_user.id)
        if slot_n is None:
            return await cq.answer("You have no bot yet.", show_alert=True)
        await stop_slot(slot_n)
        save_slot(settings_col, slot_n, enabled=False)
        await show_mybot(cq.message, cq.from_user.id, edit=True)
        await cq.answer("⏸ Bot stopped")

    @dp.callback_query(F.data == "myclone_disconnect")
    async def cb_mybot_disconnect(cq: CallbackQuery):
        slot_n = owner_slot(settings_col, cq.from_user.id)
        if slot_n is None:
            return await show_mybot(cq.message, cq.from_user.id, edit=True)
        slot = slot_config(settings_col, slot_n)
        await ui.safe_edit_or_send(
            bot, cq.message,
            "<h2>🚪 Disconnect My Clone Bot?</h2>"
            "<blockquote>"
            f"🤖 <b>Bot:</b> @{_esc(slot['username'] or '—')}<br>"
            "📌 <b>After this:</b> the bot stops working and is removed from your "
            "account."
            "</blockquote>"
            "<blockquote>You can create a new bot any time with another token.<br>"
            "👉 Only want a pause? Use <b>⏸ Stop</b> instead — the token stays saved."
            "</blockquote>",
            reply_markup=InlineKeyboardMarkup(inline_keyboard=[
                [ui.premium_button(text="🚪 Yes, Disconnect",
                                   callback_data="myclone_disconnect_yes")],
                [ui.premium_button(text="⬅️ Back", callback_data="myclone")],
            ]),
        )
        await cq.answer()

    @dp.callback_query(F.data == "myclone_disconnect_yes")
    async def cb_mybot_disconnect_yes(cq: CallbackQuery):
        slot_n = owner_slot(settings_col, cq.from_user.id)
        if slot_n is None:
            return await show_mybot(cq.message, cq.from_user.id, edit=True)
        await stop_slot(slot_n)
        disconnect_slot(settings_col, slot_n)
        LAST_ERROR.pop(slot_n, None)
        await show_mybot(cq.message, cq.from_user.id, edit=True)
        await cq.answer("🚪 Bot disconnected")

    @dp.callback_query(F.data == "myclone_new")
    async def cb_mybot_new(cq: CallbackQuery, state: FSMContext):
        if owner_slot(settings_col, cq.from_user.id) is not None:
            return await cq.answer("You already created your clone (one per user).",
                                   show_alert=True)
        if not clone_creation_open():
            account = user_doc(cq.from_user.id)
            await show_mybot(cq.message, cq.from_user.id, edit=True)
            return await cq.answer(
                clone_i18n.t(account, "alert_soon", date=clone_launch_label(account)),
                show_alert=True,
            )
        await state.set_state(MyBotStates.token)
        account = user_doc(cq.from_user.id)
        await cq.message.answer(
            f"<h2>🗝 {clone_i18n.t(account, 'mybot_ready')}</h2>"
            f"<blockquote>{clone_i18n.t(account, 'mybot_howto')}</blockquote>"
            "<blockquote>🔒 The message is deleted right after we read it.</blockquote>",
            parse_mode="HTML",
            reply_markup=InlineKeyboardMarkup(inline_keyboard=[[
                ui.premium_button(text=clone_i18n.t(account, "btn_cancel"),
                                  callback_data="myclone"),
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
            return await message.answer("❌ Please send the token.", parse_mode="HTML")
        ok, info = await probe_token(raw)
        if not ok:
            return await message.answer(
                f"❌ {_esc(info)}", parse_mode="HTML",
                reply_markup=InlineKeyboardMarkup(inline_keyboard=[[
                    ui.premium_button(text="🔄 Try Again", callback_data="myclone_new"),
                ]]),
            )
        try:
            slot_n = create_clone(settings_col, message.from_user.id, raw, username=info)
        except ValueError as exc:
            return await message.answer(f"❌ {_esc(str(exc))}", parse_mode="HTML")
        started, start_msg = await start_slot(slot_n, db=db, settings_col=settings_col,
                                              admin_ids=admin_ids)
        account = user_doc(message.from_user.id)
        await message.answer(
            f"<h2>✅ {clone_i18n.t(account, 'menu_my_bot')}</h2>"
            "<blockquote>"
            f"{clone_i18n.t(account, 'lbl_bot')} @{_esc(info)}<br>"
            f"{clone_i18n.t(account, 'lbl_user_id')} <code>{message.from_user.id}</code><br>"
            f"{clone_i18n.t(account, 'lbl_status')} "
            f"{clone_i18n.t(account, 'stat_running') if started else '⚠️ ' + _esc(start_msg)}"
            "</blockquote>"
            f"<blockquote>{clone_i18n.t(account, 'mybot_after')}</blockquote>"
            "<blockquote>"
            f"{clone_i18n.t(account, 'mybot_stop_hint')}<br>"
            f"{clone_i18n.t(account, 'mybot_disconnect_hint')}"
            "</blockquote>"
            f"<p>👇 <i>{clone_i18n.t(account, 'btn_open_bot')}</i></p>",
            parse_mode="HTML",
            reply_markup=InlineKeyboardMarkup(inline_keyboard=[
                [ui.premium_button(text=clone_i18n.t(account, "btn_open_bot"),
                                   url=f"https://t.me/{info}")],
                [ui.premium_button(text=clone_i18n.t(account, "btn_refresh_bot"),
                                   callback_data="myclone")],
            ]),
        )


__all__ = [
    "CloneApp", "REGISTRY", "TASKS", "LAST_ERROR", "RESTART_TEXT",
    "ApiError", "api_base", "api_buy", "api_code", "api_countries", "api_price_inr",
    "api_request",
    "all_slots", "assign_slot", "clone_collections", "clone_settings", "clone_stats",
    "owner_collections", "migrate_slot_data", "disconnect_slot", "guide_text", "guide_markup",
    "country_rows", "create_clone", "credit_balance", "default_markup", "delete_slot",
    "get_config", "get_or_create_clone_user", "hub_markup", "hub_text", "invalidate",
    "main_menu_markup", "mask_secret_key", "mask_token", "money",
    "mybot_markup", "mybot_text", "next_free_slot", "owner_slot", "price_inr",
    "probe_token", "register_hub_handlers", "register_user_handlers", "restore_all",
    "save_slot", "set_api_base", "set_default_markup",
    "slot_config", "slot_markup", "slot_numbers", "slot_text", "start_slot",
    "stop_all", "stop_slot", "token_in_use", "update_clone_settings",
    "validate_token", "more_markup", "countries_markup", "available_methods",
    "set_clone_api_key",
    "effective_profit", "main_store_balance", "main_store_credit", "main_store_debit",
    "clone_launch_at", "clone_creation_open", "clone_launch_label", "mybot_menu_label",
    "soon_text", "soon_markup",
    "provider_ready",
    "PROVIDERS", "PROVIDER_ORDER", "clone_pay",
]
