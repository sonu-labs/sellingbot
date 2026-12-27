"""Clone recharge flow + owner admin panel (English, sectioned like the main bot).

Recharge (``💳 Recharge``) shows only the methods the owner finished setting up:

* **FamPay** — static UPI QR, buyer submits UTR/transaction id, verified by
  ``fampay.rulebreaker.cc`` exactly like the main bot;
* **Binance Pay** — buyer submits the order id, verified from Binance;
* **OxaPay** — all-crypto invoice, verified automatically;
* **Manual UPI** — owner approves by hand.

The owner panel is split into Business · API & Stock · Payments · Pricing ·
Settings · Statistics, each a separate screen with its own buttons.
"""

from __future__ import annotations

import asyncio
import logging
import math
import re
import time
import uuid

from aiogram import F
from aiogram.filters import Command, StateFilter
from aiogram.fsm.context import FSMContext
from aiogram.types import (
    CallbackQuery,
    InlineKeyboardMarkup,
    Message,
)

import i18n
import sales_log
from clone_core import (
    DEFAULT_MIN_DEPOSIT,
    ApiError, api_countries, api_request, validate_api_key,
    DEFAULT_REFERRAL_PERCENT,
    apply_referral,
    credit_balance,
    cut_balance,
    money,
    reason_short,
    set_clone_api_key,
    update_clone_settings,
    usdt_to_inr,
)
from clone_pay import (
    FIELD_META,
    PROVIDERS,
    available_methods,
    provider_ready,
    record_deposit,
    reference_used,
    set_deposit_status,
    set_payment_field,
)
import clone_pay as pay
import clone_ui as ui
from rich_messages import premium_button

logger = logging.getLogger("clone")

AUTO_CHECK_DELAY = 20          # seconds before the first automatic re-check
AUTO_CHECK_TRIES = 6           # how many times the bot re-checks a crypto invoice

MANUAL_METHODS = {"manual_upi"}
AUTO_METHODS = {"fampay", "binance", "oxapay"}

QR_FIELDS = ("fampay_qr_file_id", "manual_upi_qr")
FIELD_PROVIDER = {
    field: key
    for key, spec in PROVIDERS.items()
    for field in spec["fields"]
}


_TAG_RE = re.compile(r"<[^>]+>")


def _plain(text: str) -> str:
    """Strip HTML for ``callback.answer`` toasts (they carry no custom emoji)."""
    from html import unescape

    return unescape(_TAG_RE.sub("", str(text or ""))).strip()


def dep_user(app, user_id) -> dict:
    """The user document for a *third party* — used to reply in his language."""
    try:
        return app.users.find_one({"_id": int(user_id)}) or {"_id": user_id}
    except Exception:                                  # pragma: no cover
        return {"_id": user_id}


# ==========================================================================
#  RECHARGE
# ==========================================================================
def register_recharge_handlers(app, dp, show_home) -> None:
    states = app.States

    def account_of(from_user):
        return app.user_doc(from_user)

    async def credit(app, user_id, amount, method, reference, *, username=""):
        """Credit a verified deposit exactly once."""
        new_balance = credit_balance(app.users, user_id, amount)
        record_deposit(app.deposits, user_id=user_id, username=username,
                       amount=amount, method=method, reference=reference,
                       status="approved")
        percent = float(app.settings().get("referral_percent")
                        or DEFAULT_REFERRAL_PERCENT)
        user = app.users.find_one({"_id": user_id}) or {}
        bonus = apply_referral(app.users, user_id, user.get("referred_by"),
                               percent, amount)
        if bonus:
            try:
                from clone_core import _as_user_id
                referrer = _as_user_id(user.get("referred_by"))
                if referrer:
                    referrer_user = dep_user(app, referrer)
                    await app.bot.send_message(
                        referrer,
                        f"<h2>{ui._t(referrer_user, 'refer_title')}</h2>"
                        f"<blockquote>{ui._t(referrer_user, 'lbl_earned')} "
                        f"<code>{money(bonus)}</code><br>"
                        f"{ui._t(referrer_user, 'lbl_user_id')} "
                        f"<code>{user_id}</code></blockquote>",
                    )
            except Exception:
                pass
        return new_balance, bonus

    # ---------- menu ----------
    @dp.callback_query(F.data == "cl_recharge")
    async def cb_recharge(cq: CallbackQuery, state: FSMContext):
        await state.clear()
        cfg = app.settings()
        methods = available_methods(cfg)
        account = account_of(cq.from_user)
        await app.show(cq.message, ui.recharge_text(cfg, methods, account),
                       ui.recharge_markup(methods))
        await cq.answer()

    @dp.callback_query(F.data == "recharge")
    async def cb_recharge_alias(cq: CallbackQuery, state: FSMContext):
        """Shared screens (SMM low-balance card) use ``recharge``.

        The clone's own menu uses ``cl_recharge``, so the plain callback is
        forwarded to exactly the same screen instead of being a dead button.
        """
        await cb_recharge(cq, state)

    @dp.message(Command("recharge"))
    async def cmd_recharge(message: Message, state: FSMContext):
        await state.clear()
        cfg = app.settings()
        methods = available_methods(cfg)
        account = account_of(message.from_user)
        await app.show(message, ui.recharge_text(cfg, methods, account),
                      ui.recharge_markup(methods), edit=False)

    # ---------- provider entry ----------
    @dp.callback_query(F.data.startswith("cl_pay:"))
    async def cb_pay(cq: CallbackQuery, state: FSMContext):
        provider = cq.data.split(":", 1)[1]
        cfg = app.settings()
        account = account_of(cq.from_user)
        if provider not in PROVIDERS or not provider_ready(cfg, provider):
            return await cq.answer(ui._t(account, "alert_pay_unavailable"),
                                   show_alert=True)

        if provider == "fampay":
            qr_id = pay.raw_field(cfg, "fampay_qr_file_id")
            if qr_id:
                try:
                    await app.bot.send_photo(cq.from_user.id, qr_id)
                except Exception:
                    pass
            await state.set_state(states.pay_reference)
            await state.update_data(provider="fampay")
            await app.show(cq.message, ui.fampay_pay_text(cfg, account),
                           ui.ask_amount_markup("cl_recharge"))
            return await cq.answer()

        if provider == "manual_upi":
            qr_id = pay.raw_field(cfg, "manual_upi_qr")
            if qr_id:
                try:
                    await app.bot.send_photo(cq.from_user.id, qr_id)
                except Exception:
                    pass
            await state.set_state(states.manual_payment)
            await state.update_data(provider="manual_upi")
            await app.show(cq.message, ui.manual_pay_text(cfg, account),
                           ui.ask_amount_markup("cl_recharge"))
            return await cq.answer()

        if provider == "binance":
            await state.set_state(states.pay_reference)
            await state.update_data(provider="binance")
            await app.show(cq.message, ui.binance_pay_text(cfg, account),
                           ui.ask_amount_markup("cl_recharge"))
            return await cq.answer()

        # amount-based automatic gateways
        await state.set_state(states.pay_amount)
        await state.update_data(provider=provider)
        await app.show(
            cq.message,
            ui.pay_amount_text(cfg, account),
            ui.ask_amount_markup("cl_recharge", account),
        )
        await cq.answer()

    # ---------- amount entry (upi gateway / oxapay) ----------
    @dp.message(StateFilter(states.pay_amount))
    async def on_amount(message: Message, state: FSMContext):
        data = await state.get_data()
        provider = data.get("provider")
        account = account_of(message.from_user)
        raw = (message.text or "").replace("₹", "").replace(",", "").strip()
        try:
            amount = round(float(raw), 2)
        except ValueError:
            return await message.answer(
                f"<h2>{ui._t(account, 'wrong_format_title')}</h2>"
                f"<blockquote>{ui._t(account, 'alert_bad_amount')}</blockquote>",
                parse_mode="HTML",
                reply_markup=ui.ask_amount_markup("cl_recharge", account),
            )
        cfg = app.settings()
        minimum = float(cfg.get("min_deposit") or DEFAULT_MIN_DEPOSIT)
        if amount < minimum:
            return await message.answer(
                f"<h2>{ui._t(account, 'recharge_title')}</h2>"
                f"<blockquote>{ui._t(account, 'alert_min_amount', minimum=money(minimum))}"
                "</blockquote>",
                parse_mode="HTML",
                reply_markup=ui.ask_amount_markup("cl_recharge", account),
            )
        if amount > 500000:
            return await message.answer(
                f"<h2>{ui._t(account, 'wrong_format_title')}</h2>"
                f"<blockquote>{ui._t(account, 'alert_big_amount')}</blockquote>",
                parse_mode="HTML",
                reply_markup=ui.ask_amount_markup("cl_recharge", account),
            )
        await state.clear()

        if provider == "oxapay":
            order_id = f"clone{app.slot}_{message.from_user.id}_{int(time.time())}"
            try:
                result = await asyncio.to_thread(pay.create_oxapay, cfg, amount, order_id)
            except Exception as exc:
                logger.error("clone %s oxapay create failed: %r", app.slot, exc)
                result = {"success": False, "error": "OxaPay error"}
            if not result.get("success"):
                await app.alert_owner(f"OxaPay: {result.get('error')}")
                return await message.answer(
                    f"<h2>{ui._t(account, 'invoice_title')}</h2>"
                    f"<blockquote>{ui._t(account, 'alert_busy')}</blockquote>",
                    parse_mode="HTML",
                    reply_markup=ui.ask_amount_markup("cl_recharge", account),
                )
            info = result.get("data") or {}
            track = str(info.get("track_id") or info.get("trackId") or order_id)
            pay_url = info.get("payment_url") or info.get("payLink") or ""
            record_deposit(app.deposits, user_id=message.from_user.id,
                           username=message.from_user.username or "", amount=amount,
                           method="oxapay", reference=track, status="pending",
                           extra={"order_id": order_id, "pay_url": pay_url})
            rows = []
            if pay_url:
                rows.append([premium_button(text=ui._t(account, "btn_pay_now"),
                                            url=pay_url)])
            rows.append([premium_button(text=ui._t(account, "btn_i_paid"),
                                        callback_data=f"cl_oxacheck:{track}")])
            rows.append([premium_button(text=ui._t(account, "btn_cancel"),
                                        callback_data="cl_recharge")])
            await message.answer(
                ui.invoice_text(amount, account),
                parse_mode="HTML",
                reply_markup=InlineKeyboardMarkup(inline_keyboard=rows),
            )
            asyncio.create_task(_auto_check(app, track, "oxapay", amount, None))
            return

    # ---------- reference entry (fampay / binance) ----------
    @dp.message(StateFilter(states.pay_reference))
    async def on_reference(message: Message, state: FSMContext):
        data = await state.get_data()
        provider = data.get("provider")
        account = account_of(message.from_user)
        reference = (message.text or "").strip()
        await state.clear()
        if not reference or len(reference) > 128 or any(c.isspace() for c in reference):
            return await message.answer(
                f"<h2>{ui._t(account, 'wrong_format_title')}</h2>"
                f"<blockquote>{ui._t(account, 'alert_invalid_ref')}</blockquote>",
                parse_mode="HTML",
                reply_markup=ui.ask_amount_markup("cl_recharge", account),
            )
        if reference_used(app.deposits, reference):
            return await message.answer(
                f"<h2>{ui._t(account, 'wrong_format_title')}</h2>"
                f"<blockquote>{ui._t(account, 'alert_ref_used')}</blockquote>",
                parse_mode="HTML",
                reply_markup=ui.ask_amount_markup("cl_recharge", account),
            )
        cfg = app.settings()
        user_id = message.from_user.id
        username = message.from_user.username or ""
        wait = await message.answer(
            f"<h2>{ui._t(account, 'pay_verifying')}</h2>",
            parse_mode="HTML",
        )

        amount = 0.0
        ok = False
        detail = ""
        if provider == "fampay":
            result = await asyncio.to_thread(pay.verify_fampay, cfg, reference)
            ok = bool(result.get("success"))
            try:
                amount = float(result.get("amount") or 0)
            except (TypeError, ValueError):
                amount = 0.0
            detail = str(result.get("message") or "")
        else:                       # binance
            result = await asyncio.to_thread(pay.verify_binance, cfg, reference)
            ok = bool(result.get("success"))
            try:
                amount = usdt_to_inr(float(result.get("amount") or 0))
            except (TypeError, ValueError):
                amount = 0.0
            detail = "Binance order not found"

        if not ok or amount <= 0:
            await app.notify_owner(
                "<h2>⚠️ Payment Not Verified</h2>"
                "<blockquote>"
                f"👤 <code>{user_id}</code><br>"
                f"💳 <b>Method:</b> {ui._esc(provider)}<br>"
                f"🔖 <b>Reference:</b> <code>{ui._esc(reference)}</code><br>"
                f"💬 {ui._esc(reason_short(detail or 'not found'))}"
                "</blockquote>"
            )
            try:
                await wait.delete()
            except Exception:
                pass
            return await message.answer(
                f"<h2>{ui._t(account, 'pay_not_found_title')}</h2>"
                f"<blockquote>{ui._t(account, 'pay_not_found_body')}</blockquote>",
                parse_mode="HTML",
                reply_markup=ui.ask_amount_markup("cl_recharge", account),
            )

        minimum = float(cfg.get("min_deposit") or DEFAULT_MIN_DEPOSIT)
        if amount < minimum:
            await app.notify_owner(
                "<h2>⚠️ Deposit Below Minimum</h2>"
                "<blockquote>"
                f"👤 <code>{user_id}</code> · 💵 <code>{money(amount)}</code><br>"
                f"🔖 <code>{ui._esc(reference)}</code><br>"
                "Verified, but below the minimum — it was not credited."
                "</blockquote>"
            )
            return await message.answer(
                f"<h2>{ui._t(account, 'wrong_format_title')}</h2>"
                f"<blockquote>{ui._t(account, 'alert_min_amount', minimum=money(minimum))}"
                "</blockquote>",
                parse_mode="HTML",
                reply_markup=ui.ask_amount_markup("cl_recharge", account),
            )

        new_balance, bonus = await _credit(app, user_id, amount, provider, reference,
                                           username=username)
        try:
            await wait.delete()
        except Exception:
            pass
        fresh = account_of(message.from_user)
        fresh["balance"] = new_balance
        bonus_line = (f"<br>{ui._t(fresh, 'ref_bonus')} <code>{money(bonus)}</code>"
                      if bonus else "")
        await message.answer(
            f"<h2>{ui._t(fresh, 'pay_verified_title')}</h2>"
            "<blockquote>"
            f"{ui._t(fresh, 'lbl_added')} <code>{money(amount)}</code><br>"
            f"{ui._t(fresh, 'lbl_balance')} <code>{money(new_balance)}</code>"
            f"{bonus_line}"
            "</blockquote>",
            parse_mode="HTML",
            reply_markup=InlineKeyboardMarkup(inline_keyboard=[
                [premium_button(text=f"✈️ {ui.label(fresh, 'buy_tg')}",
                                callback_data="cl_buy")],
                [premium_button(text=f"⬅️ {ui.label(fresh, 'back')}",
                                callback_data="cl_home")],
            ]),
        )
        await app.notify_owner(
            "<h2>💰 Deposit Credited</h2>"
            "<blockquote>"
            f"👤 @{ui._esc(username or 'N/A')} · <code>{user_id}</code><br>"
            f"💵 <b>Amount:</b> <code>{money(amount)}</code><br>"
            f"💳 <b>Method:</b> {ui._esc(provider)}<br>"
            f"🔖 <b>Reference:</b> <code>{ui._esc(reference)}</code>"
            "</blockquote>"
        )

    async def _credit(app, user_id, amount, method, reference, *, username=""):
        return await credit(app, user_id, amount, method, reference, username=username)

    # ---------- manual UPI (owner approves) ----------
    @dp.message(StateFilter(states.manual_payment))
    async def on_manual_payment(message: Message, state: FSMContext):
        raw = (message.text or "").strip()
        account = account_of(message.from_user)
        await state.clear()
        parts = [p for p in re.split(r"[\s,|]+", raw) if p]
        amount = None
        if parts:
            try:
                amount = float(parts[0].replace("₹", "").replace(",", ""))
            except ValueError:
                amount = None
        reference = " ".join(parts[1:])[:80]
        if not amount or amount <= 0 or not reference:
            return await message.answer(
                f"<h2>{ui._t(account, 'wrong_format_title')}</h2>"
                f"<blockquote>{ui._t(account, 'pay_manual_bad')}</blockquote>",
                parse_mode="HTML",
                reply_markup=ui.ask_amount_markup("cl_recharge", account),
            )
        if reference_used(app.deposits, reference):
            return await message.answer(
                f"<h2>{ui._t(account, 'wrong_format_title')}</h2>"
                f"<blockquote>{ui._t(account, 'alert_ref_used')}</blockquote>",
                parse_mode="HTML",
                reply_markup=ui.ask_amount_markup("cl_recharge", account),
            )
        cfg = app.settings()
        minimum = float(cfg.get("min_deposit") or DEFAULT_MIN_DEPOSIT)
        if amount < minimum:
            return await message.answer(
                f"<h2>{ui._t(account, 'recharge_title')}</h2>"
                f"<blockquote>{ui._t(account, 'alert_min_amount', minimum=money(minimum))}"
                "</blockquote>",
                parse_mode="HTML",
            )
        deposit = record_deposit(
            app.deposits, user_id=message.from_user.id,
            username=message.from_user.username or "", amount=amount,
            method="manual_upi", reference=reference, status="pending",
        )
        await app.notify_owner_markup(
            "<h2>💰 New Deposit Request</h2>"
            "<blockquote>"
            f"👤 <b>User:</b> @{ui._esc(deposit['username'] or 'N/A')} · "
            f"<code>{deposit['user_id']}</code><br>"
            f"💵 <b>Amount:</b> <code>{money(deposit['amount'])}</code><br>"
            f"🔖 <b>Reference:</b> <code>{ui._esc(reference)}</code><br>"
            "📥 <b>Method:</b> UPI (manual)"
            "</blockquote>"
            "<p>👇 <i>Verify the payment in your UPI app, then approve:</i></p>",
            InlineKeyboardMarkup(inline_keyboard=[[
                premium_button(text="✅ Approve", callback_data=f"cl_dep_ok:{deposit['_id']}"),
                premium_button(text="❌ Reject", callback_data=f"cl_dep_no:{deposit['_id']}"),
            ]]),
        )
        await message.answer(
            f"<h2>{ui._t(account, 'pending_request_title')}</h2>"
            f"<blockquote>{ui._t(account, 'pending_request_body')}</blockquote>",
            parse_mode="HTML",
            reply_markup=InlineKeyboardMarkup(inline_keyboard=[
                [premium_button(text=f"⬅️ {ui.label(account, 'back')}",
                                callback_data="cl_home")],
            ]),
        )

    # manual approval card buttons (owner only)
    @dp.callback_query(F.data.startswith("cl_dep_ok:") | F.data.startswith("cl_dep_no:"))
    async def cb_deposit_decision(cq: CallbackQuery):
        if not app.is_owner(cq.from_user.id):
            return await cq.answer("Only the owner can approve deposits.", show_alert=True)
        approve = cq.data.startswith("cl_dep_ok:")
        dep_id = cq.data.split(":", 1)[1]
        dep = app.deposits.find_one({"_id": dep_id})
        if not dep:
            return await cq.answer("Deposit request not found.", show_alert=True)
        if str(dep.get("status")) != "pending":
            return await cq.answer("This request was already handled.", show_alert=True)
        if not approve:
            set_deposit_status(app.deposits, dep_id, "rejected")
            try:
                await app.bot.send_message(
                    dep["user_id"],
                    f"<h2>{ui._t(dep_user(app, dep['user_id']), 'pay_failed_title')}</h2>"
                    f"<blockquote>{ui._t(dep_user(app, dep['user_id']), 'deposit_rejected')}"
                    "</blockquote>",
                )
            except Exception:
                pass
            await app.show(cq.message,
                           f"<h2>❌ Rejected</h2><blockquote>{ui._esc(dep_id)}</blockquote>")
            return await cq.answer("Rejected")

        amount = float(dep.get("amount") or 0)
        new_balance, bonus = await _credit(app, dep["user_id"], amount, "manual_upi",
                                           str(dep.get("reference") or ""),
                                           username=str(dep.get("username") or ""))
        set_deposit_status(app.deposits, dep_id, "approved")
        try:
            target_user = dep_user(app, dep["user_id"])
            target_user["balance"] = new_balance
            await app.bot.send_message(
                dep["user_id"],
                f"<h2>{ui._t(target_user, 'pay_verified_title')}</h2>"
                "<blockquote>"
                f"{ui._t(target_user, 'lbl_added')} <code>{money(amount)}</code><br>"
                f"{ui._t(target_user, 'lbl_balance')} <code>{money(new_balance)}</code>"
                "</blockquote>",
            )
        except Exception:
            pass
        await app.show(
            cq.message,
            "<h2>✅ Approved</h2>"
            f"<blockquote>{ui._esc(dep_id)}<br>"
            f"💰 <b>New balance:</b> <code>{money(new_balance)}</code></blockquote>",
        )
        await cq.answer("Credited")

    # ---------- manual re-check buttons ----------
    @dp.callback_query(F.data.startswith("cl_oxacheck:"))
    async def cb_oxa_check(cq: CallbackQuery):
        track = cq.data.split(":", 1)[1]
        viewer = dep_user(app, cq.from_user.id)
        dep = app.deposits.find_one({"method": "oxapay", "reference": track})
        if not dep:
            return await cq.answer(ui._t(viewer, "invoice_missing"), show_alert=True)
        if str(dep.get("status")) == "approved":
            return await cq.answer(ui._t(viewer, "already_credited"), show_alert=True)
        cfg = app.settings()
        result = await asyncio.to_thread(pay.check_oxapay, cfg, track)
        if not result.get("paid"):
            return await cq.answer(ui._t(viewer, "invoice_unpaid"), show_alert=True)
        amount = float(dep.get("amount") or 0)
        new_balance, _bonus = await _credit(app, dep["user_id"], amount, "oxapay", track,
                                            username=str(dep.get("username") or ""))
        set_deposit_status(app.deposits, dep["_id"], "approved")
        viewer = dep_user(app, cq.from_user.id)
        await app.show(
            cq.message,
            f"<h2>{ui._t(viewer, 'pay_verified_title')}</h2>"
            "<blockquote>"
            f"{ui._t(viewer, 'lbl_added')} <code>{money(amount)}</code><br>"
            f"{ui._t(viewer, 'lbl_balance')} <code>{money(new_balance)}</code>"
            "</blockquote>",
            InlineKeyboardMarkup(inline_keyboard=[
                [premium_button(text=f"✈️ {ui.label(viewer, 'buy_tg')}",
                                callback_data="cl_buy")],
                [premium_button(text=f"⬅️ {ui.label(viewer, 'back')}",
                                callback_data="cl_home")],
            ]),
        )
        await cq.answer("Credited")


async def _auto_check(app, reference: str, method: str, amount: float, _unused) -> None:
    """Re-check an automatic crypto/UPI invoice a few times in the background."""
    for attempt in range(AUTO_CHECK_TRIES):
        await asyncio.sleep(AUTO_CHECK_DELAY if attempt else 45)
        try:
            dep = app.deposits.find_one({"method": method, "reference": reference})
            if not dep or str(dep.get("status")) != "pending":
                return
            cfg = app.settings()
            if method != "oxapay":
                return
            paid = (await asyncio.to_thread(pay.check_oxapay, cfg, reference)).get("paid")
            if not paid:
                continue
            new_balance = credit_balance(app.users, dep["user_id"], amount)
            record_deposit(app.deposits, user_id=dep["user_id"],
                           username=str(dep.get("username") or ""), amount=amount,
                           method=method, reference=reference, status="approved")
            set_deposit_status(app.deposits, dep["_id"], "approved")
            target_user = dep_user(app, dep["user_id"])
            target_user["balance"] = new_balance
            await app.bot.send_message(
                dep["user_id"],
                f"<h2>{ui._t(target_user, 'pay_verified_title')}</h2>"
                f"<blockquote>{ui._t(target_user, 'lbl_added')} "
                f"<code>{money(amount)}</code><br>"
                f"{ui._t(target_user, 'lbl_balance')} "
                f"<code>{money(new_balance)}</code></blockquote>",
            )
            await app.notify_owner(
                "<h2>💰 Deposit Credited</h2>"
                f"<blockquote>👤 <code>{dep['user_id']}</code> · "
                f"<code>{money(amount)}</code> · {ui._esc(method)}</blockquote>"
            )
            return
        except Exception as exc:                          # never break the loop
            logger.warning("clone %s auto-check failed: %r", app.slot, exc)


# ==========================================================================
#  OWNER ADMIN PANEL
# ==========================================================================
def register_admin_handlers(app, dp, show_home) -> None:
    states = app.States

    # ---------- stock API probe (shared by the API & Stock screen) ----------
    async def probe_stock_api(*, fetch_stock: bool = False) -> tuple[bool, str, dict]:
        """Call the store with the owner's key and remember the answer.

        Returns ``(ok, message, changes)``. Everything is written to the clone
        settings so the panel can show the last result without calling again.
        """
        key = str(app.settings().get("api_key") or "").strip()
        if not key:
            return False, "Set your stock API key first.", {}
        try:
            payload = await asyncio.to_thread(api_request, app.endpoint(), key,
                                              "get_balance")
        except ApiError as exc:
            reason = reason_short(str(exc))
            changes = {"api_key_status": reason, "api_key_checked_at": time.time()}
            await asyncio.to_thread(update_clone_settings, app.settings_doc, **changes)
            return False, reason, changes
        balance = payload.get("balance")
        if balance is None:
            balance = payload.get("Balance")
        try:
            balance = float(balance)
        except (TypeError, ValueError):
            balance = None
        changes: dict = {"api_key_status": "ok", "api_key_checked_at": time.time()}
        if balance is not None:
            changes["api_key_balance"] = balance
        message = ("✅ The key works." if balance is None
                   else f"✅ The key works — store balance <code>{money(balance)}</code>.")
        if fetch_stock:
            try:
                rows = await asyncio.to_thread(api_countries, app.endpoint(), key, 0.0)
            except ApiError as exc:
                changes["api_key_stock"] = {"countries": 0, "numbers": 0,
                                            "at": time.time(),
                                            "error": reason_short(str(exc))}
                await asyncio.to_thread(update_clone_settings, app.settings_doc,
                                        **changes)
                return (True, message + " Stock could not be read: "
                        + reason_short(str(exc)), changes)
            numbers = 0
            for row in rows:
                try:
                    numbers += int(row.get("qty") or 0)
                except (TypeError, ValueError):
                    continue
            changes["api_key_stock"] = {"countries": len(rows), "numbers": numbers,
                                        "at": time.time()}
            message += (f"\n📦 <b>Stock:</b> <code>{len(rows):,}</code> countries · "
                        f"<code>{numbers:,}</code> numbers.")
        await asyncio.to_thread(update_clone_settings, app.settings_doc, **changes)
        return True, message, changes

    async def show_api_section(target) -> None:
        cfg = app.settings()
        await app.show(target, ui.admin_section_text("api", cfg, app.stats()),
                       ui.admin_section_markup("api", cfg))

    @dp.message(Command("admin", "panel", "owner"))
    async def cmd_admin(message: Message, state: FSMContext):
        if not app.is_owner(message.from_user.id):
            return await message.answer(
                "<h2>⛔ Owner Only</h2><blockquote>This panel belongs to the store "
                "owner.</blockquote>", parse_mode="HTML")
        await state.clear()
        await show_panel(message, edit=False)

    async def show_panel(target, *, edit: bool = True):
        cfg = app.settings()
        stats = app.stats()
        await app.show(target, ui.admin_home_text(cfg, stats, bot_username=app.username),
                       ui.admin_home_markup(cfg), edit=edit)

    async def answer_result(cq: CallbackQuery, message: str, *, alert: bool) -> None:
        """One short toast per tap — Telegram only keeps the first answer."""
        toast = " ".join(_plain(message).split())[:190] or "Done."
        try:
            await cq.answer(toast, show_alert=alert)
        except Exception:                     # already answered / too old
            pass

    @dp.callback_query(F.data == "cl_apitest")
    async def cb_api_test(cq: CallbackQuery):
        if not app.is_owner(cq.from_user.id):
            return await cq.answer("Only the owner can use this.", show_alert=True)
        await cq.answer("Testing the connection…")
        ok, message, _changes = await probe_stock_api()
        await show_api_section(cq.message)
        await answer_result(cq, message, alert=True)

    @dp.callback_query(F.data == "cl_stock")
    async def cb_stock(cq: CallbackQuery):
        if not app.is_owner(cq.from_user.id):
            return await cq.answer("Only the owner can use this.", show_alert=True)
        await cq.answer("Reading your stock…")
        ok, message, _changes = await probe_stock_api(fetch_stock=True)
        await show_api_section(cq.message)
        await answer_result(cq, message, alert=not ok)

    @dp.callback_query(F.data == "cl_apiclear")
    async def cb_api_clear(cq: CallbackQuery):
        if not app.is_owner(cq.from_user.id):
            return await cq.answer("Only the owner can use this.", show_alert=True)
        await asyncio.to_thread(
            update_clone_settings, app.settings_doc,
            api_key=None, api_key_status=None, api_key_checked_at=None,
            api_key_balance=None, api_key_stock=None,
        )
        await cq.answer("🗑 API key removed. The shop now shows “Service busy”.")
        await show_api_section(cq.message)

    @dp.callback_query(F.data == "cl_admin")
    async def cb_admin(cq: CallbackQuery, state: FSMContext):
        if not app.is_owner(cq.from_user.id):
            return await cq.answer("Only the owner can use this.", show_alert=True)
        await state.clear()
        await show_panel(cq.message, edit=True)
        await cq.answer()

    @dp.callback_query(F.data.startswith("cl_adm:"))
    async def cb_section(cq: CallbackQuery, state: FSMContext):
        if not app.is_owner(cq.from_user.id):
            return await cq.answer("Only the owner can use this.", show_alert=True)
        await state.clear()
        parts = cq.data.split(":")
        section = parts[1] if len(parts) > 1 else ""
        cfg = app.settings()

        if section == "test":
            card = sales_log.public_card(
                country="India", application="Telegram", number="+919876543210",
                code="123456", password="None", server="s2", price=money(99),
            )
            ok = await app.log_sales(card, markup=app.sales_markup())
            return await cq.answer("✅ Test log sent" if ok else "⚠️ Set a sales channel first",
                                   show_alert=not ok)

        if section == "pay" and len(parts) > 2:
            provider = parts[2]
            if provider not in PROVIDERS:
                return await cq.answer("Unknown payment method.", show_alert=True)
            await app.show(cq.message, ui.provider_text(provider, cfg),
                           ui.provider_markup(provider, cfg))
            return await cq.answer()

        if section not in ui.ADMIN_SECTIONS:
            return await cq.answer("Unknown section.", show_alert=True)
        stats = app.stats()
        await app.show(cq.message,
                       ui.admin_section_text(section, cfg, stats,
                                             bot_username=app.username),
                       ui.admin_section_markup(section, cfg))
        await cq.answer()

    # ---------- owner: full SMM order history (like the main bot's) ----------
    SMM_PAGE = 8
    SMM_DOTS = {"completed": "🟢", "partial": "🔵", "processing": "🟡",
                "pending": "🟡", "in progress": "🟡", "canceled": "🔴",
                "cancelled": "🔴", "refunded": "🔴"}

    def _smm_stamp(doc: dict) -> float:
        """Sort key that survives datetime *and* legacy numeric timestamps."""
        when = doc.get("created_at")
        try:
            return float(when.timestamp())
        except AttributeError:
            try:
                return float(when or 0)
            except (TypeError, ValueError):
                return 0.0

    @dp.callback_query(F.data.startswith("cl_smm_all"))
    async def cb_smm_all(cq: CallbackQuery, state: FSMContext):
        if not app.is_owner(cq.from_user.id):
            return await cq.answer("Only the owner can use this.", show_alert=True)
        await state.clear()
        try:
            page = max(0, int(cq.data.split(":", 1)[1]))
        except (IndexError, ValueError):
            page = 0
        docs = list(app.smm_orders.find({}))
        docs.sort(key=_smm_stamp, reverse=True)
        total = len(docs)
        revenue = 0.0
        done = 0
        for doc in docs:
            try:
                revenue += float(doc.get("price") or 0)
            except (TypeError, ValueError):
                pass
            if str(doc.get("status") or "").strip().casefold() == "completed":
                done += 1
        pages = max(1, math.ceil(total / SMM_PAGE))
        page = min(page, pages - 1)
        chunk = docs[page * SMM_PAGE:(page + 1) * SMM_PAGE]
        blocks = []
        for doc in chunk:
            status = str(doc.get("status") or "pending")
            dot = SMM_DOTS.get(status.strip().casefold(), "⚪")
            when = doc.get("created_at")
            stamp = when.strftime("%d %b %Y, %H:%M") if hasattr(when, "strftime") else "—"
            platform = str(doc.get("platform_emoji") or "📱")
            service = str(doc.get("service_name") or "SMM order")[:40]
            quantity = doc.get("quantity")
            try:
                quantity_txt = f"{int(quantity):,}"
            except (TypeError, ValueError):
                quantity_txt = "—"
            blocks.append(
                "<blockquote>"
                f"{dot} <b>{platform} {ui._esc(service)}</b><br>"
                f"🆔 <code>{ui._esc(doc.get('_id'))}</code><br>"
                f"🔢 <b>Qty:</b> <code>{quantity_txt}</code> · "
                f"💰 <b>Price:</b> <code>{money(doc.get('price'))}</code><br>"
                f"📊 <b>Status:</b> <code>{ui._esc(status)}</code><br>"
                f"👤 <b>Buyer:</b> <code>{ui._esc(doc.get('user_id'))}</code> · "
                f"🕒 <i>{ui._esc(stamp)} UTC</i>"
                "</blockquote>"
            )
        if not blocks:
            blocks = ["<blockquote>💤 <i>No SMM order has been placed in this bot yet.</i></blockquote>"]
        text = (
            "<h2>🚀 SMM Order History</h2>"
            "<blockquote>"
            f"📦 <b>Orders:</b> <code>{total:,}</code> · "
            f"✅ <b>Completed:</b> <code>{done:,}</code><br>"
            f"💰 <b>Revenue:</b> <code>{money(revenue)}</code>"
            "</blockquote>"
            + "".join(blocks)
            + f"<p>📄 <i>Page {page + 1}/{pages}</i></p>"
        )
        rows = []
        nav = []
        if page > 0:
            nav.append(premium_button(text="⬅️ Newer", callback_data=f"cl_smm_all:{page - 1}"))
        if page + 1 < pages:
            nav.append(premium_button(text="Older ➡️", callback_data=f"cl_smm_all:{page + 1}"))
        if nav:
            rows.append(nav)
        rows.append([premium_button(text="🔄 Refresh", callback_data=f"cl_smm_all:{page}")])
        rows.append([premium_button(text="⬅️ Statistics", callback_data="cl_adm:stats")])
        await app.show(cq.message, text, InlineKeyboardMarkup(inline_keyboard=rows))
        await cq.answer()

    @dp.callback_query(F.data.startswith("cl_toggle:"))
    async def cb_toggle(cq: CallbackQuery):
        if not app.is_owner(cq.from_user.id):
            return await cq.answer("Only the owner can use this.", show_alert=True)
        what = cq.data.split(":", 1)[1]
        cfg = app.settings()
        if what == "maint":
            new_state = not bool(cfg.get("maintenance"))
            update_clone_settings(app.settings_doc, maintenance=new_state)
            await cq.answer("Maintenance ON" if new_state else "Maintenance OFF")
            cfg = app.settings()
            await app.show(cq.message,
                           ui.admin_section_text("settings", cfg, app.stats()),
                           ui.admin_section_markup("settings", cfg))
            return
        await cq.answer()

    # ---------- field prompts ----------
    PROMPTS = {
        "bot_name": ("🏪 Bot Name",
                     "Send the name of your store. It is shown on the dashboard and every "
                     "card (for example <code>Sonu Store</code>)."),
        "support": ("👨‍💻 Support Username",
                    "Send your support username without @ (for example "
                    "<code>sonu_support</code>)."),
        "sales_channel": ("📢 Sales Log Channel",
                          "Send the channel ID (<code>-100…</code>) or @username."),
        "admin_channel": ("🛠 Admin Log Channel",
                          "Send the channel ID (<code>-100…</code>) or @username."),
        "updates_channel": ("✈️ Updates Channel",
                            "Send your public @handle (for example "
                            "<code>@mysonustore</code>) — it is printed on every card. "
                            "Send <code>-</code> to remove it and show your bot name."),
        "api_key": ("🔑 Stock API Key",
                    "Send the main store API key (<code>TGAS…</code>). It is stored masked "
                    "and your message is deleted right after saving."),
        "markup": ("📈 Profit %",
                   "Send your profit percentage (for example <code>15</code>). It is added "
                   "on top of the store price."),
        "profit_s1": ("📈 Server 1 Profit %",
                      "Send your profit percentage for <b>Server 1 (Main Server)</b>, for "
                      "example <code>20</code>. A store price of <code>₹100</code> is then "
                      "sold to your buyers for <code>₹120</code>."),
        "profit_s2": ("📈 Server 2 Profit %",
                      "Send your profit percentage for <b>Server 2 (Good Quality)</b>, for "
                      "example <code>15</code>."),
        "profit_smm": ("SMM Profit %", "Send a percentage from 0 to 1000. It is added to the main catalog price."),
        "min_deposit": ("💰 Minimum Deposit",
                        "Send the minimum recharge amount in ₹ (for example "
                        "<code>100</code>)."),
        "referral_percent": ("🎁 Referral %",
                             "Send the commission your users earn from referred deposits "
                             "(for example <code>2</code>)."),
    }
    FIELD_SECTION = {
        "bot_name": "business", "support": "business", "sales_channel": "business",
        "admin_channel": "business", "updates_channel": "business", "api_key": "api",
        "markup": "pricing", "profit_s1": "pricing", "profit_s2": "pricing", "profit_smm": "pricing",
        "min_deposit": "pricing", "referral_percent": "pricing",
    }

    # ---------- cut balance (owner) ----------
    @dp.callback_query(F.data == "cl_cutbal")
    async def cb_cut_balance(cq: CallbackQuery, state: FSMContext):
        if not app.is_owner(cq.from_user.id):
            return await cq.answer("Only the owner can use this.", show_alert=True)
        await state.set_state(states.cut_user)
        stats = app.stats()
        await app.show(
            cq.message,
            "<h2>✂️ Cut Balance — Step 1/2</h2>"
            "<blockquote>"
            f"👥 <b>Users:</b> <code>{stats.get('users', 0):,}</code> · "
            f"💰 <b>Wallet money held:</b> <code>{money(stats.get('balances'))}</code>"
            "</blockquote>"
            "<blockquote>Send the <b>Telegram ID</b> of the user whose balance you "
            "want to cut (the user gets a notification).</blockquote>",
            InlineKeyboardMarkup(inline_keyboard=[
                [premium_button(text="❌ Cancel", callback_data="cl_adm:users")],
            ]),
        )
        await cq.answer()

    @dp.message(StateFilter(states.cut_user))
    async def on_cut_user(message: Message, state: FSMContext):
        if not app.is_owner(message.from_user.id):
            return
        raw = re.sub(r"[^0-9]", "", message.text or "")
        account = app.users.find_one({"_id": int(raw)}) if raw else None
        if not account:
            return await message.answer(
                "❌ No user with that ID has started this bot. Try again or tap Cancel.",
                parse_mode="HTML",
                reply_markup=InlineKeyboardMarkup(inline_keyboard=[
                    [premium_button(text="❌ Cancel", callback_data="cl_adm:users")],
                ]),
            )
        await state.update_data(cut_user=int(raw))
        await state.set_state(states.cut_amount)
        await message.answer(
            "<h2>✂️ Cut Balance — Step 2/2</h2>"
            "<blockquote>"
            f"🆔 <b>User:</b> <code>{int(raw)}</code><br>"
            f"👤 <b>Username:</b> <code>@{ui._esc(account.get('username') or 'N/A')}</code><br>"
            f"💰 <b>Balance now:</b> "
            f"<code>{ui.display_money(account, account.get('balance'))}</code>"
            "</blockquote>"
            "<blockquote>Send how much to cut from <b>this wallet</b> — the amount is "
            "never more than the balance, so it can not go negative.</blockquote>",
            parse_mode="HTML",
            reply_markup=InlineKeyboardMarkup(inline_keyboard=[
                [premium_button(text="❌ Cancel", callback_data="cl_adm:users")],
            ]),
        )

    @dp.message(StateFilter(states.cut_amount))
    async def on_cut_amount(message: Message, state: FSMContext):
        if not app.is_owner(message.from_user.id):
            return
        data = await state.get_data()
        user_id = data.get("cut_user")
        await state.clear()
        raw = re.sub(r"[^0-9.]", "", message.text or "")
        try:
            amount = round(float(raw), 2)
        except ValueError:
            return await message.answer("❌ Send a number, for example <code>50</code>.",
                                        parse_mode="HTML")
        try:
            cut, remaining = cut_balance(app.users, user_id, amount)
        except ValueError as exc:
            return await message.answer(f"❌ {ui._esc(str(exc))}", parse_mode="HTML")
        try:
            user = dep_user(app, user_id)
            user["balance"] = remaining
            await app.bot.send_message(
                int(user_id),
                f"<h2>{ui._t(user, 'cut_notice_title')}</h2>"
                "<blockquote>"
                f"{ui._t(user, 'lbl_cut')} <code>{money(cut)}</code><br>"
                f"{ui._t(user, 'lbl_new_balance')} "
                f"<code>{ui.display_money(user, remaining)}</code>"
                "</blockquote>"
                f"<p>❓ <i>{ui._t(user, 'support_title')}</i></p>",
            )
        except Exception:
            pass
        await message.answer(
            "<h2>✅ Balance Cut</h2>"
            "<blockquote>"
            f"🆔 <b>User:</b> <code>{user_id}</code><br>"
            f"➖ <b>Cut:</b> <code>{money(cut)}</code><br>"
            f"💰 <b>New balance:</b> <code>{money(remaining)}</code>"
            "</blockquote>",
            parse_mode="HTML",
            reply_markup=InlineKeyboardMarkup(inline_keyboard=[
                [premium_button(text="✂️ Cut Again", callback_data="cl_cutbal")],
                [premium_button(text="⬅️ Users", callback_data="cl_adm:users")],
            ]),
        )
        await app.log_sales(
            "<h2>✂️ Balance Cut — Owner</h2>"
            "<blockquote>"
            f"🆔 <b>User:</b> <code>{user_id}</code><br>"
            f"➖ <b>Cut:</b> <code>{money(cut)}</code><br>"
            f"💰 <b>Left:</b> <code>{money(remaining)}</code>"
            "</blockquote>",
            channels=("admin_channel",),
        )

    # ---------- add balance (owner) ----------
    @dp.callback_query(F.data == "cl_addbal")
    async def cb_add_balance(cq: CallbackQuery, state: FSMContext):
        if not app.is_owner(cq.from_user.id):
            return await cq.answer("Only the owner can use this.", show_alert=True)
        await state.set_state(states.add_user)
        stats = app.stats()
        await app.show(
            cq.message,
            "<h2>➕ Add Balance — Step 1/2</h2>"
            "<blockquote>"
            f"👥 <b>Users:</b> <code>{stats.get('users', 0):,}</code> · "
            f"💰 <b>Wallet money held:</b> <code>{money(stats.get('balances'))}</code>"
            "</blockquote>"
            "<blockquote>Send the <b>Telegram ID</b> of the user who gets the money "
            "(the user is notified instantly).</blockquote>",
            InlineKeyboardMarkup(inline_keyboard=[
                [premium_button(text="❌ Cancel", callback_data="cl_adm:users")],
            ]),
        )
        await cq.answer()

    @dp.message(StateFilter(states.add_user))
    async def on_add_user(message: Message, state: FSMContext):
        if not app.is_owner(message.from_user.id):
            return
        raw = re.sub(r"[^0-9]", "", message.text or "")
        account = app.users.find_one({"_id": int(raw)}) if raw else None
        if not account:
            return await message.answer(
                "❌ No user with that ID has started this bot. Try again or tap Cancel.",
                parse_mode="HTML",
                reply_markup=InlineKeyboardMarkup(inline_keyboard=[
                    [premium_button(text="❌ Cancel", callback_data="cl_adm:users")],
                ]),
            )
        await state.update_data(add_user=int(raw))
        await state.set_state(states.add_amount)
        await message.answer(
            "<h2>➕ Add Balance — Step 2/2</h2>"
            "<blockquote>"
            f"🆔 <b>User:</b> <code>{int(raw)}</code><br>"
            f"👤 <b>Username:</b> <code>@{ui._esc(account.get('username') or 'N/A')}</code><br>"
            f"💰 <b>Balance now:</b> "
            f"<code>{ui.display_money(account, account.get('balance'))}</code>"
            "</blockquote>"
            "<blockquote>Send how much to add to <b>this wallet</b>.</blockquote>",
            parse_mode="HTML",
            reply_markup=InlineKeyboardMarkup(inline_keyboard=[
                [premium_button(text="❌ Cancel", callback_data="cl_adm:users")],
            ]),
        )

    @dp.message(StateFilter(states.add_amount))
    async def on_add_amount(message: Message, state: FSMContext):
        if not app.is_owner(message.from_user.id):
            return
        data = await state.get_data()
        user_id = data.get("add_user")
        await state.clear()
        raw = re.sub(r"[^0-9.]", "", message.text or "")
        try:
            amount = round(float(raw), 2)
        except ValueError:
            return await message.answer("❌ Send a number, for example <code>50</code>.",
                                        parse_mode="HTML")
        if amount <= 0:
            return await message.answer("❌ Amount must be greater than zero.",
                                        parse_mode="HTML")
        new_balance = credit_balance(app.users, int(user_id), amount)
        user = dep_user(app, user_id)
        user["balance"] = new_balance
        try:
            await app.bot.send_message(
                int(user_id),
                f"<h2>{ui._t(user, 'balance_received_title')}</h2>"
                "<blockquote>"
                f"{ui._t(user, 'lbl_added')} <code>{money(amount)}</code><br>"
                f"{ui._t(user, 'lbl_balance')} "
                f"<code>{ui.display_money(user, new_balance)}</code>"
                "</blockquote>",
            )
        except Exception:
            pass
        await message.answer(
            "<h2>✅ Balance Added</h2>"
            "<blockquote>"
            f"🆔 <b>User:</b> <code>{user_id}</code><br>"
            f"➕ <b>Added:</b> <code>{money(amount)}</code><br>"
            f"💰 <b>New balance:</b> <code>{money(new_balance)}</code>"
            "</blockquote>",
            parse_mode="HTML",
            reply_markup=InlineKeyboardMarkup(inline_keyboard=[
                [premium_button(text="➕ Add Again", callback_data="cl_addbal")],
                [premium_button(text="⬅️ Users", callback_data="cl_adm:users")],
            ]),
        )
        await app.log_sales(
            "<h2>➕ Balance Added — Owner</h2>"
            "<blockquote>"
            f"🆔 <b>User:</b> <code>{user_id}</code><br>"
            f"➕ <b>Added:</b> <code>{money(amount)}</code><br>"
            f"💰 <b>Balance:</b> <code>{money(new_balance)}</code>"
            "</blockquote>",
            channels=("admin_channel",),
        )

    # ---------- gift codes (Redeem) ----------
    @dp.callback_query(F.data == "cl_gift")
    async def cb_gift(cq: CallbackQuery, state: FSMContext):
        if not app.is_owner(cq.from_user.id):
            return await cq.answer("Only the owner can use this.", show_alert=True)
        await state.set_state(states.gift_amount)
        await app.show(
            cq.message,
            "<h2>🎟 Create Gift Code</h2>"
            "<blockquote>Send the amount in ₹ and the bot generates a single-use code "
            "your users can redeem in <b>More → 🎟 Redeem</b>.</blockquote>",
            InlineKeyboardMarkup(inline_keyboard=[
                [premium_button(text="❌ Cancel", callback_data="cl_adm:settings")],
            ]),
        )
        await cq.answer()

    @dp.message(StateFilter(states.gift_amount))
    async def on_gift_amount(message: Message, state: FSMContext):
        if not app.is_owner(message.from_user.id):
            return
        await state.clear()
        raw = re.sub(r"[^0-9.]", "", message.text or "")
        try:
            amount = round(float(raw), 2)
        except ValueError:
            return await message.answer("❌ Send a number, for example <code>50</code>.",
                                        parse_mode="HTML")
        if amount <= 0 or amount > 100000:
            return await message.answer("❌ Amount must be between ₹1 and ₹100,000.",
                                        parse_mode="HTML")
        code = "GIFT" + uuid.uuid4().hex[:8].upper()
        app.settings_doc.update_one(
            {"_id": f"gift:{code}"},
            {"$set": {"amount": amount, "used_by": None, "created_at": time.time()}},
            upsert=True,
        )
        await message.answer(
            "<h2>🎟 Gift Code Created</h2>"
            f"<blockquote>💵 <b>Amount:</b> <code>{money(amount)}</code><br>"
            f"🔖 <b>Code:</b> <code>{code}</code></blockquote>"
            "<p>Share it with the buyer — it works once.</p>",
            parse_mode="HTML",
            reply_markup=InlineKeyboardMarkup(inline_keyboard=[
                [premium_button(text="⬅️ Settings", callback_data="cl_adm:settings")],
            ]),
        )

    @dp.callback_query(F.data.startswith("cl_set:"))
    async def cb_set_field(cq: CallbackQuery, state: FSMContext):
        if not app.is_owner(cq.from_user.id):
            return await cq.answer("Only the owner can use this.", show_alert=True)
        field = cq.data.split(":", 1)[1]
        if field not in PROMPTS:
            return await cq.answer("Unknown field.", show_alert=True)
        if field == "api_key" and cq.message.chat.type != "private":
            return await cq.answer("Set the API key in private chat.", show_alert=True)
        label, hint = PROMPTS[field]
        await state.set_data({"field": field})
        await state.set_state(states.setting_value)
        await app.show(
            cq.message,
            f"<h2>{label}</h2><blockquote>{hint}</blockquote>",
            InlineKeyboardMarkup(inline_keyboard=[
                [premium_button(
                    text="❌ Cancel",
                    callback_data=f"cl_adm:{FIELD_SECTION.get(field, 'business')}")],
            ]),
        )
        await cq.answer()

    @dp.callback_query(F.data.startswith("cl_payf:"))
    async def cb_payment_field(cq: CallbackQuery, state: FSMContext):
        """Every field button of a provider screen — QR images included."""
        if not app.is_owner(cq.from_user.id):
            return await cq.answer("Only the owner can use this.", show_alert=True)
        field = cq.data.split(":", 1)[1]
        if field not in FIELD_META:
            return await cq.answer("Unknown field.", show_alert=True)
        provider = FIELD_PROVIDER.get(field)
        if not provider:
            return await cq.answer("Unknown payment method.", show_alert=True)
        await state.set_data({"payment_field": field, "provider": provider})
        await state.set_state(states.setting_value)
        title, hint, _secret = FIELD_META[field]
        if field in QR_FIELDS:
            body = ("Send the <b>QR image as a photo</b> — buyers see it on the payment "
                    "screen and scan it with any UPI app.<br>"
                    "A screenshot from your UPI app works perfectly.")
            if pay.raw_field(app.settings(), field):
                body += ("<br><br>✅ A QR image is already saved — a new photo replaces "
                         "it.")
        else:
            body = hint
        await app.show(
            cq.message,
            f"<h2>{title}</h2><blockquote>{body}</blockquote>",
            InlineKeyboardMarkup(inline_keyboard=[
                [premium_button(text="❌ Cancel",
                                callback_data=f"cl_adm:pay:{provider}")],
            ]),
        )
        await cq.answer()

    @dp.message(StateFilter(states.setting_value))
    async def on_admin_value(message: Message, state: FSMContext):
        """One state serves both plain settings and payment fields."""
        if not app.is_owner(message.from_user.id):
            return
        data = await state.get_data()
        payment_field = data.get("payment_field")
        provider = data.get("provider")
        field = data.get("field")
        await state.clear()

        # QR uploads arrive as photos
        if getattr(message, "photo", None):
            qr_field = payment_field or field
            if qr_field not in QR_FIELDS:
                return await message.answer(
                    "❌ This field needs text, not a photo.", parse_mode="HTML",
                    reply_markup=InlineKeyboardMarkup(inline_keyboard=[
                        [premium_button(text="⬅️ Back",
                                        callback_data=f"cl_adm:pay:{provider or 'fampay'}")],
                    ]),
                )
            provider = provider or FIELD_PROVIDER.get(qr_field) or "manual_upi"
            set_payment_field(app.settings_doc, qr_field, message.photo[-1].file_id)
            cfg = app.settings()
            await message.answer("✅ QR image saved.", parse_mode="HTML")
            return await app.show(message, ui.provider_text(provider, cfg),
                                  ui.provider_markup(provider, cfg), edit=False)

        raw = (message.text or "").strip()

        if payment_field:
            if payment_field not in FIELD_META:
                return await message.answer("❌ Unknown field.", parse_mode="HTML")
            if FIELD_META[payment_field][2]:
                try:
                    await message.delete()
                except Exception:
                    pass
            try:
                set_payment_field(app.settings_doc, payment_field, raw)
            except ValueError as exc:
                return await message.answer(
                    f"❌ {ui._esc(str(exc))}", parse_mode="HTML",
                    reply_markup=InlineKeyboardMarkup(inline_keyboard=[
                        [premium_button(text="⬅️ Back",
                                        callback_data=f"cl_adm:pay:{provider}")],
                    ]),
                )
            cfg = app.settings()
            await message.answer(
                "✅ Field saved.", parse_mode="HTML",
                reply_markup=InlineKeyboardMarkup(inline_keyboard=[
                    [premium_button(text="⬅️ Back", callback_data=f"cl_adm:pay:{provider}")],
                ]),
            )
            return await app.show(message, ui.provider_text(provider, cfg),
                                  ui.provider_markup(provider, cfg), edit=False)

        if field not in PROMPTS:
            return
        if field == "api_key":
            try:
                await message.delete()
            except Exception:
                pass
        api_note = ""
        try:
            if field == "api_key":
                if message.chat.type != "private":
                    return await message.answer("Set the API key in private chat.")
                key = validate_api_key(raw)
                # The key is saved straight away: a slow / blocked store call
                # must never stop the owner from storing his key.  The check
                # below only *reports* the result on the panel.
                await asyncio.to_thread(set_clone_api_key, app.settings_doc, key)
                ok, probe_message, _changes = await probe_stock_api()
                api_note = ("\n<blockquote>" + ("📡 " + _plain(probe_message)) + "</blockquote>"
                            if ok else
                            "\n<blockquote>⚠️ Saved, but the store could not be reached "
                            "right now: " + ui._esc(_plain(probe_message)) +
                            "<br>Your key is stored and will be used on the next "
                            "purchase — tap <b>Check Stock &amp; Balance</b> to retry."
                            "</blockquote>")
            elif field == "profit_smm":
                value = float(raw.rstrip("%"))
                if not math.isfinite(value) or not 0 <= value <= 1000:
                    raise ValueError("Send a percentage from 0 to 1000.")
                await asyncio.to_thread(update_clone_settings, app.settings_doc, profit_smm=value)
            elif field == "updates_channel":
                if not raw or raw == "-":
                    update_clone_settings(app.settings_doc, updates_channel=None)
                else:
                    update_clone_settings(app.settings_doc,
                                          updates_channel="@" + raw.lstrip("@"))
            elif field in {"markup", "profit_s1", "profit_s2", "min_deposit",
                           "referral_percent"}:
                value = float(re.sub(r"[^0-9.]", "", raw) or 0)
                if value < 0:
                    raise ValueError("Value cannot be negative.")
                update_clone_settings(app.settings_doc, **{field: value})
            elif field in {"sales_channel", "admin_channel"}:
                if not raw:
                    raise ValueError("Send a channel ID or @username.")
                value = int(raw) if raw.lstrip("-").isdigit() else "@" + raw.lstrip("@")
                update_clone_settings(app.settings_doc, **{field: value})
            elif field == "support":
                if not raw:
                    raise ValueError("Send the support username.")
                update_clone_settings(app.settings_doc, support=raw.lstrip("@"))
            else:
                if not raw:
                    raise ValueError("Value cannot be empty.")
                update_clone_settings(app.settings_doc, **{field: raw})
        except ValueError as exc:
            await state.set_data({"field": field})
            await state.set_state(states.setting_value)
            return await message.answer(
                f"❌ {ui._esc(str(exc) or 'Invalid value.')}", parse_mode="HTML",
                reply_markup=InlineKeyboardMarkup(inline_keyboard=[
                    [premium_button(text="⬅️ Back",
                                    callback_data=f"cl_adm:{FIELD_SECTION.get(field, 'business')}")],
                ]),
            )
        await message.answer(
            f"✅ <b>{ui._esc(PROMPTS[field][0])}</b> saved.{api_note}",
            parse_mode="HTML",
            reply_markup=(ui.admin_section_markup("api", app.settings())
                          if field == "api_key" else ui.admin_home_markup(app.settings())),
        )

    # A single FSM state carries both plain and payment fields; this handler
    # dispatches correctly even when only ``field`` was stored.
    app._admin_prompts = PROMPTS
