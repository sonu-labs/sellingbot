"""Clone recharge flow + owner admin panel (English, sectioned like the main bot).

Recharge (``💳 Recharge``) shows only the methods the owner finished setting up:

* **FamPay** — static UPI QR, buyer submits UTR/transaction id, verified by
  ``fampay.rulebreaker.cc`` exactly like the main bot;
* **UPI Gateway** — the bot creates an order, shows the QR and verifies it;
* **Binance Pay** — buyer submits the order id, verified from Binance;
* **OxaPay** — all-crypto invoice, verified automatically;
* **Manual UPI** — owner approves by hand.

The owner panel is split into Business · API & Stock · Payments · Pricing ·
Settings · Statistics, each a separate screen with its own buttons.
"""

from __future__ import annotations

import asyncio
import logging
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
AUTO_METHODS = {"fampay", "upi_gateway", "binance", "oxapay"}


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
                    await app.bot.send_message(
                        referrer,
                        "<h2>🎁 Referral Commission</h2>"
                        f"<blockquote>💰 <b>Earned:</b> <code>{money(bonus)}</code><br>"
                        f"👤 <b>From user:</b> <code>{user_id}</code></blockquote>",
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
        if provider not in PROVIDERS or not provider_ready(cfg, provider):
            return await cq.answer("This payment method is not available right now.",
                                   show_alert=True)
        account = account_of(cq.from_user)

        if provider == "fampay":
            qr_id = cfg.get("fampay_qr_file_id")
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
            qr_id = cfg.get("manual_upi_qr")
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
            "<h2>💵 Enter Amount</h2>"
            "<blockquote>Send the amount you want to add in ₹ "
            f"(minimum <code>{money(cfg.get('min_deposit') or DEFAULT_MIN_DEPOSIT)}</code>)"
            f".<br>💱 <b>Rate:</b> <code>1 USDT = ₹{i18n.USD_RATE:,.0f}</code></blockquote>",
            ui.ask_amount_markup("cl_recharge"),
        )
        await cq.answer()

    # ---------- amount entry (upi gateway / oxapay) ----------
    @dp.message(StateFilter(states.pay_amount))
    async def on_amount(message: Message, state: FSMContext):
        data = await state.get_data()
        provider = data.get("provider")
        raw = (message.text or "").replace("₹", "").replace(",", "").strip()
        try:
            amount = round(float(raw), 2)
        except ValueError:
            return await message.answer(
                "<h2>⚠️ Wrong Amount</h2><blockquote>Send a number, for example "
                "<code>500</code>.</blockquote>",
                parse_mode="HTML", reply_markup=ui.ask_amount_markup("cl_recharge"),
            )
        cfg = app.settings()
        minimum = float(cfg.get("min_deposit") or DEFAULT_MIN_DEPOSIT)
        if amount < minimum:
            return await message.answer(
                f"<h2>⚠️ Minimum Deposit</h2><blockquote>Minimum is "
                f"<code>{money(minimum)}</code>.</blockquote>",
                parse_mode="HTML", reply_markup=ui.ask_amount_markup("cl_recharge"),
            )
        if amount > 500000:
            return await message.answer(
                "❌ Amount too large — contact support.", parse_mode="HTML",
                reply_markup=ui.ask_amount_markup("cl_recharge"),
            )
        await state.clear()

        if provider == "upi_gateway":
            try:
                result = await asyncio.to_thread(pay.create_upi_order, cfg, amount)
            except Exception as exc:                      # network safety
                logger.error("clone %s upi create failed: %r", app.slot, exc)
                result = {"success": False, "error": "Gateway error"}
            if not result.get("success"):
                await app.alert_owner(f"UPI gateway: {result.get('error')}")
                return await message.answer(
                    "<h2>⚠️ Service Busy</h2><blockquote>The payment gateway could not "
                    "create an order. Please try again or use another method.</blockquote>",
                    parse_mode="HTML", reply_markup=ui.ask_amount_markup("cl_recharge"),
                )
            order_id = str(result.get("order_id"))
            record_deposit(app.deposits, user_id=message.from_user.id,
                           username=message.from_user.username or "", amount=amount,
                           method="upi_gateway", reference=order_id, status="pending",
                           extra={"order_id": order_id, "qr_url": result.get("qr_url")})
            await message.answer(
                ui.upi_gateway_text(amount, account_of(message.from_user))
                + f"<blockquote>🆔 <b>Order:</b> <code>{ui._esc(order_id)}</code></blockquote>",
                parse_mode="HTML",
                reply_markup=InlineKeyboardMarkup(inline_keyboard=[
                    [premium_button(text="✅ I Have Paid",
                                    callback_data=f"cl_upicheck:{order_id}")],
                    [premium_button(text="❌ Cancel", callback_data="cl_recharge")],
                ]),
            )
            asyncio.create_task(_auto_check(app, order_id, "upi_gateway", amount, None))
            return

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
                    "<h2>⚠️ Service Busy</h2><blockquote>The crypto invoice could not be "
                    "created. Please try again.</blockquote>",
                    parse_mode="HTML", reply_markup=ui.ask_amount_markup("cl_recharge"),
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
                rows.append([premium_button(text="💳 Pay Now", url=pay_url)])
            rows.append([premium_button(text="✅ I Have Paid",
                                        callback_data=f"cl_oxacheck:{track}")])
            rows.append([premium_button(text="❌ Cancel", callback_data="cl_recharge")])
            await message.answer(
                "<h2>🌐 Crypto Invoice</h2>"
                "<blockquote>"
                f"💵 <b>Amount:</b> <code>{money(amount)}</code><br>"
                f"🪙 <b>Credit:</b> <code>{amount / i18n.USD_RATE:,.2f} USDT</code><br>"
                "🌐 <b>Coins:</b> USDT, BTC, ETH, TRX, LTC and more<br>"
                "🕒 <b>Valid for:</b> <code>30 minutes</code>"
                "</blockquote>"
                "<p>👇 <i>Pay the invoice, then tap “I have paid” — the bot verifies it "
                "automatically.</i></p>",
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
        reference = (message.text or "").strip()
        await state.clear()
        if not reference or len(reference) > 128 or any(c.isspace() for c in reference):
            return await message.answer(
                "<h2>⚠️ Invalid Reference</h2><blockquote>Send only the UTR / order id / "
                "txid — no spaces.</blockquote>",
                parse_mode="HTML", reply_markup=ui.ask_amount_markup("cl_recharge"),
            )
        if reference_used(app.deposits, reference):
            return await message.answer(
                "<h2>⚠️ Already Used</h2><blockquote>This reference was already credited "
                "once. Contact support if you think this is a mistake.</blockquote>",
                parse_mode="HTML", reply_markup=ui.ask_amount_markup("cl_recharge"),
            )
        cfg = app.settings()
        user_id = message.from_user.id
        username = message.from_user.username or ""
        wait = await message.answer(
            "<h2>🔄 Verifying Payment…</h2><blockquote>Checking with the payment provider."
            "</blockquote>", parse_mode="HTML",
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
                "<h2>❌ Payment Not Found</h2>"
                "<blockquote>We could not verify this payment. Check the reference and "
                "try again — if money was deducted, contact support.</blockquote>",
                parse_mode="HTML", reply_markup=ui.ask_amount_markup("cl_recharge"),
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
                f"<h2>⚠️ Below Minimum</h2><blockquote>Verified "
                f"<code>{money(amount)}</code>, but the minimum is "
                f"<code>{money(minimum)}</code>. Contact support.</blockquote>",
                parse_mode="HTML", reply_markup=ui.ask_amount_markup("cl_recharge"),
            )

        new_balance, bonus = await _credit(app, user_id, amount, provider, reference,
                                           username=username)
        try:
            await wait.delete()
        except Exception:
            pass
        await message.answer(
            "<h2>✅ Payment Verified</h2>"
            "<blockquote>"
            f"💵 <b>Added:</b> <code>{money(amount)}</code><br>"
            f"💳 <b>Balance:</b> <code>{money(new_balance)}</code>"
            f"{'<br>🎁 <b>Referral bonus:</b> <code>' + money(bonus) + '</code>' if bonus else ''}"
            "</blockquote>",
            parse_mode="HTML",
            reply_markup=InlineKeyboardMarkup(inline_keyboard=[
                [premium_button(text="✈️ Buy Telegram Account", callback_data="cl_buy")],
                [premium_button(text="⬅️ Menu", callback_data="cl_home")],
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
                "<h2>⚠️ Wrong Format</h2><blockquote>Send <b>amount and UTR</b>, for "
                "example <code>500 123456789012</code>.</blockquote>",
                parse_mode="HTML", reply_markup=ui.ask_amount_markup("cl_recharge"),
            )
        if reference_used(app.deposits, reference):
            return await message.answer(
                "❌ This reference was already used.", parse_mode="HTML",
                reply_markup=ui.ask_amount_markup("cl_recharge"),
            )
        cfg = app.settings()
        minimum = float(cfg.get("min_deposit") or DEFAULT_MIN_DEPOSIT)
        if amount < minimum:
            return await message.answer(
                f"<h2>⚠️ Minimum Deposit</h2><blockquote>Minimum is "
                f"<code>{money(minimum)}</code>.</blockquote>",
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
            "<h2>⏳ Request Sent</h2>"
            "<blockquote>The owner verifies the payment and adds the balance. You will "
            "get a message the moment it is approved.</blockquote>",
            parse_mode="HTML",
            reply_markup=InlineKeyboardMarkup(inline_keyboard=[
                [premium_button(text="⬅️ Menu", callback_data="cl_home")],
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
                    "<h2>❌ Deposit Rejected</h2>"
                    "<blockquote>The payment could not be verified. Please contact "
                    "support.</blockquote>",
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
            await app.bot.send_message(
                dep["user_id"],
                "<h2>✅ Deposit Approved</h2>"
                "<blockquote>"
                f"💵 <b>Added:</b> <code>{money(amount)}</code><br>"
                f"💳 <b>Balance:</b> <code>{money(new_balance)}</code>"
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
    @dp.callback_query(F.data.startswith("cl_upicheck:"))
    async def cb_upi_check(cq: CallbackQuery):
        order_id = cq.data.split(":", 1)[1]
        dep = app.deposits.find_one({"method": "upi_gateway", "reference": order_id})
        if not dep:
            return await cq.answer("Payment record not found.", show_alert=True)
        if str(dep.get("status")) == "approved":
            return await cq.answer("Already credited ✅", show_alert=True)
        cfg = app.settings()
        paid = await asyncio.to_thread(pay.verify_upi_order, cfg, order_id)
        if not paid:
            return await cq.answer(
                "⏳ Payment not received yet. Pay the exact amount, then try again.",
                show_alert=True,
            )
        amount = float(dep.get("amount") or 0)
        new_balance, _bonus = await _credit(app, dep["user_id"], amount, "upi_gateway",
                                            order_id, username=str(dep.get("username") or ""))
        set_deposit_status(app.deposits, dep["_id"], "approved")
        await app.show(
            cq.message,
            "<h2>✅ Payment Verified</h2>"
            "<blockquote>"
            f"💵 <b>Added:</b> <code>{money(amount)}</code><br>"
            f"💳 <b>Balance:</b> <code>{money(new_balance)}</code>"
            "</blockquote>",
            InlineKeyboardMarkup(inline_keyboard=[
                [premium_button(text="✈️ Buy Telegram Account", callback_data="cl_buy")],
                [premium_button(text="⬅️ Menu", callback_data="cl_home")],
            ]),
        )
        await cq.answer("Credited")

    @dp.callback_query(F.data.startswith("cl_oxacheck:"))
    async def cb_oxa_check(cq: CallbackQuery):
        track = cq.data.split(":", 1)[1]
        dep = app.deposits.find_one({"method": "oxapay", "reference": track})
        if not dep:
            return await cq.answer("Invoice not found.", show_alert=True)
        if str(dep.get("status")) == "approved":
            return await cq.answer("Already credited ✅", show_alert=True)
        cfg = app.settings()
        result = await asyncio.to_thread(pay.check_oxapay, cfg, track)
        if not result.get("paid"):
            return await cq.answer("⏳ Invoice not paid yet. Please try again shortly.",
                                   show_alert=True)
        amount = float(dep.get("amount") or 0)
        new_balance, _bonus = await _credit(app, dep["user_id"], amount, "oxapay", track,
                                            username=str(dep.get("username") or ""))
        set_deposit_status(app.deposits, dep["_id"], "approved")
        await app.show(
            cq.message,
            "<h2>✅ Crypto Payment Verified</h2>"
            "<blockquote>"
            f"💵 <b>Added:</b> <code>{money(amount)}</code><br>"
            f"💳 <b>Balance:</b> <code>{money(new_balance)}</code>"
            "</blockquote>",
            InlineKeyboardMarkup(inline_keyboard=[
                [premium_button(text="✈️ Buy Telegram Account", callback_data="cl_buy")],
                [premium_button(text="⬅️ Menu", callback_data="cl_home")],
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
            if method == "oxapay":
                paid = (await asyncio.to_thread(pay.check_oxapay, cfg, reference)).get("paid")
            elif method == "upi_gateway":
                paid = await asyncio.to_thread(pay.verify_upi_order, cfg, reference)
            else:
                return
            if not paid:
                continue
            new_balance = credit_balance(app.users, dep["user_id"], amount)
            record_deposit(app.deposits, user_id=dep["user_id"],
                           username=str(dep.get("username") or ""), amount=amount,
                           method=method, reference=reference, status="approved")
            set_deposit_status(app.deposits, dep["_id"], "approved")
            await app.bot.send_message(
                dep["user_id"],
                "<h2>✅ Payment Verified</h2>"
                f"<blockquote>💵 <b>Added:</b> <code>{money(amount)}</code><br>"
                f"💳 <b>Balance:</b> <code>{money(new_balance)}</code></blockquote>",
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

    @dp.callback_query(F.data == "cl_admin")
    async def cb_admin(cq: CallbackQuery, state: FSMContext):
        if not app.is_owner(cq.from_user.id):
            return await cq.answer("Only the owner can use this.", show_alert=True)
        await state.clear()
        await show_panel(cq.message, edit=True)
        await cq.answer()

    @dp.callback_query(F.data.startswith("cl_adm:"))
    async def cb_section(cq: CallbackQuery):
        if not app.is_owner(cq.from_user.id):
            return await cq.answer("Only the owner can use this.", show_alert=True)
        parts = cq.data.split(":")
        section = parts[1] if len(parts) > 1 else ""
        cfg = app.settings()

        if section == "test":
            card = sales_log.public_card(
                country="India", application="Telegram", number="+919876543210",
                code="123456", password="None", server="s2", price=money(99),
            )
            ok = await app.log_sales(card)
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
        "markup": "pricing", "min_deposit": "pricing", "referral_percent": "pricing",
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
            await app.bot.send_message(
                int(user_id),
                "<h2>✂️ Balance Adjusted</h2>"
                "<blockquote>"
                f"➖ <b>Cut:</b> <code>{money(cut)}</code><br>"
                f"💰 <b>New balance:</b> <code>{money(remaining)}</code>"
                "</blockquote>"
                "<p>❓ <i>Think this is a mistake? Contact support.</i></p>",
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
        label, hint = PROMPTS[field]
        await state.set_state(states.setting_value)
        await state.update_data(field=field)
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
            if qr_field not in {"fampay_qr_file_id", "manual_upi_qr"}:
                return await message.answer("❌ Send text for this field.",
                                            parse_mode="HTML")
            set_payment_field(app.settings_doc, qr_field, message.photo[-1].file_id)
            cfg = app.settings()
            await message.answer(
                "✅ QR image saved.", parse_mode="HTML",
                reply_markup=InlineKeyboardMarkup(inline_keyboard=[
                    [premium_button(text="⬅️ Back",
                                    callback_data=f"cl_adm:pay:{provider or 'manual_upi'}")],
                ]),
            )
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
        try:
            if field == "api_key":
                set_clone_api_key(app.settings_doc, raw)
            elif field == "updates_channel":
                if not raw or raw == "-":
                    update_clone_settings(app.settings_doc, updates_channel=None)
                else:
                    update_clone_settings(app.settings_doc,
                                          updates_channel="@" + raw.lstrip("@"))
            elif field in {"markup", "min_deposit", "referral_percent"}:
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
            return await message.answer(
                f"❌ {ui._esc(str(exc) or 'Invalid value.')}", parse_mode="HTML",
                reply_markup=InlineKeyboardMarkup(inline_keyboard=[
                    [premium_button(text="⬅️ Back",
                                    callback_data=f"cl_adm:{FIELD_SECTION.get(field, 'business')}")],
                ]),
            )
        await message.answer(
            f"✅ <b>{ui._esc(PROMPTS[field][0])}</b> saved.",
            parse_mode="HTML",
            reply_markup=ui.admin_home_markup(app.settings()),
        )

    # A single FSM state carries both plain and payment fields; this handler
    # dispatches correctly even when only ``field`` was stored.
    app._admin_prompts = PROMPTS
