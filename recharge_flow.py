import asyncio
import base64
import datetime
import hashlib
import logging
import math
import os
import secrets

from aiogram import F
from aiogram.filters import Command, StateFilter
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.types import BufferedInputFile, CallbackQuery, CopyTextButton, Message
from aiogram.utils.keyboard import InlineKeyboardBuilder
from html import escape

# OxaPay remains the existing all-coins automatic payment method.
from oxapay import check_invoice, create_invoice

# INR gateways and crypto verification helpers.
from auto_pay import (
    create_upi_invoice,
    verify_cwallet_payment,
    verify_binance_order,
    verify_fampay_invoice,
    verify_upi_invoice,
)
from payment_settings import (
    SUPPORTED_USDT_NETWORKS,
    get_settings,
    get_usdt_networks,
    remove_usdt_network,
    set_cwallet_manual_id,
    set_inr_gateway,
    set_usdt_network,
    toggle_binance,
    toggle_cwallet_manual,
    toggle_crypto,
    toggle_usdt,
)
from config import BINANCE_PAY_ID, BINANCE_QR_URL, FAMPAY_UPI
import fampay_settings
import gateway_settings
import prime_pay
from rich_messages import UPI_EMOJI_ID, upi_icon

logger = logging.getLogger(__name__)


# CONFIG
# $1 = ₹100 everywhere in the bot (prices, balances, crypto deposits).
USDT_TO_INR = 100
MIN_USDT = 0.1
MIN_INR_DEPOSIT = 10
UPI_INVOICE_EXPIRY_MIN = 60
AUTO_SWEEP_INTERVAL_SEC = 60
# Static-crypto background check: how often, and how many addresses per pass.
PRIME_POLL_INTERVAL_SEC = 240
PRIME_POLL_BATCH = 20
HISTORY_LIMIT = 10

# Fixed QR supplied by the owner. This PNG snapshot is embedded so Telegram
# can display it (Telegram does not render the source SVG as a photo). It is
# reused for every FamPay payment; no per-payment QR or link button is generated.
FAMPAY_QR_PNG_BASE64 = (
    "iVBORw0KGgoAAAANSUhEUgAAAWgAAAFoCAAAAABfjj4JAAAEDklEQVR42u3aQXbDIAwFQN//0u0JUqMv4aRhtEufi2HIIh90/ahH"
    "6kIAGrQCDRq0Ag1agQYNWoEGrUCDBq1Ag1agQYNWoEEr0KBBK9CgFWjQoNXboa+wXv3/3bjpfF49t/p5ar2gQYMGDRo0aNCgQf81"
    "oerzd+NUwe42MN3QqfWCBg0aNGjQoEGDBt1ZaBe6GjC6MFPrBQ0aNGjQoEGDBg16IjBMwaQbOzVf0KBBgwYNGjRo0KDfCZ2CrAaO"
    "9DnQoEGDBg0aNGjQoD+hgSZdUPfvq/ApHGjQoEGDBg0aNGjQKwNVazrAPP05XS9o0KBBgwYNGjRo0BM1DbF6ID8VSMYcQIMGDRo0"
    "aNCgQR8FvdqIMgWwC7DaUJPOAzRo0KBBgwYNGjTozgKqE51qMO8e8KcbDxo0aNCgQYMGDRp0JVjEP+DDcdLgUQ0m3fWBBg0aNGjQ"
    "oEGDBl0JFNUFVw/g0+d2BTHQoEGDBg0aNGjQoJMXdoNIN+BUgbvzid8DGjRo0KBBgwYN+kjo6gVAeoGQjps2zOz6YoAGDRo0aNCg"
    "QYM+G7r64qlAkh7gVy8MuoELNGjQoEGDBg0aNOhKIOhOLG2g2X3wnzqABg0aNGjQoEGDBp2ApAf86XvTA/5qUErHBQ0aNGjQoEGD"
    "Bg16MiBUJz7VUJNeMExdAIAGDRo0aNCgQYM+C3rqgDw9ON918L86XvcLBRo0aNCgQYMGDfps6Kkf8N2AUIWeunAADRo0aNCgQYMG"
    "DTo5+E8bWtIAMfV8Ok63MQc0aNCgQYMGDRr02dB3oNUNmG4krwab7kbFFxigQYMGDRo0aNCgj4SuTqDbgDK1MVMN7+mBP2jQoEGD"
    "Bg0aNGjQHYBdAaV7gD+9btCgQYMGDRo0aNCgdy6g2iiTzutug7sXAWOBBTRo0KBBgwYNGvRXQ1cntgqWXjh0LyaqGxLPGzRo0KBB"
    "gwYNGvRR0FNw1Y2YarTpflHSiwLQoEGDBg0aNGjQoCfA04VNgaUbNQUPGjRo0KBBgwYN+izo7oKnLgzShVfH39bIDho0aNCgQYMG"
    "Dfoo6KlAsxoMdgeQ7kbHFxSgQYMGDRo0aNCgj4K+wlqFvHtuKnisXlykkKBBgwYNGjRo0KBBVw7O0+enGmmqwebjAwto0KBBgwYN"
    "GjTor4SeDihTUN2AkgawbYEFNGjQoEGDBg0a9NHQqwFld2BanXf3ogA0aNCgQYMGDRo06Cehu4011cCRBp9/H1hAgwYNGjRo0KBB"
    "vwW6+3y6gHSjqoFjumEHNGjQoEGDBg0a9NnQ6QTig/IwCG0PHmnjD2jQoEGDBg0aNOijoNVMgQYNWoEGDRoBaNAKNGjQCjRoBRo0"
    "aAUatAINGrQCDVqBBg1agQatQIMGrbbXL5RXg9MjxivYAAAAAElFTkSuQmCC"
)


class RechargeState(StatesGroup):
    choose_method = State()
    upi_amount = State()
    crypto_amount = State()
    binance_orderid = State()
    fampay_reference = State()

    # Cwallet automatic USDT flow
    cwallet_usdt_txid = State()

    # Cwallet manual flow
    cwallet_manual_amount = State()
    cwallet_manual_proof = State()

    # Manual UPI: user amount/proof and admin configuration
    manual_upi_amount = State()
    manual_upi_proof = State()
    admin_manual_upi_id = State()
    admin_manual_upi_name = State()
    admin_manual_upi_qr = State()

    # Admin payment settings flows
    admin_usdt_network_name = State()
    admin_usdt_address = State()
    admin_cwallet_id = State()
    admin_fampay_key = State()
    admin_upi_key = State()
    admin_upi_url = State()
    admin_cwallet_key = State()
    admin_cwallet_url = State()
    admin_binance_key = State()
    admin_binance_secret = State()
    admin_prime_pay_key = State()
    admin_prime_pay_secret = State()


GATEWAY_PROMPTS = {
    "prime_pay_api_key": ("Prime Pay API Key", "Send the Static Crypto key starting with <code>pws_</code>."),
    "prime_pay_webhook_secret": ("Prime Pay Webhook Secret", "Send the signing secret from your Static Crypto account. Register <code>{hook}</code> in Prime Wallet."),
    "upi_api_key": (
        "🔑 <b>UPI API Key</b>",
        "Send the UPI payment-link gateway API key (the <code>api_key</code> value).",
    ),
    "upi_api_url": (
        "🌐 <b>UPI API URL</b>",
        "Send the full gateway endpoint URL, starting with http:// or https://.",
    ),
    "cwallet_api_key": (
        "🔑 <b>USDT Cwallet API Key</b>",
        "Send the Cwallet merchant API key that is used as a Bearer token.",
    ),
    "cwallet_api_url": (
        "🌐 <b>USDT Cwallet API URL</b>",
        "Send the Cwallet base URL, starting with http:// or https://.",
    ),
    "binance_api_key": (
        "🔑 <b>Binance API Key</b>",
        "Send the Binance Pay / Spot API key (the <code>X-MBX-APIKEY</code> value).",
    ),
    "binance_secret": (
        "🔐 <b>Binance Secret Key</b>",
        "Send the HMAC secret that signs the Binance Pay request.",
    ),
}

GATEWAY_STATES = {
    "prime_pay_api_key": RechargeState.admin_prime_pay_key,
    "prime_pay_webhook_secret": RechargeState.admin_prime_pay_secret,
    "upi_api_key": RechargeState.admin_upi_key,
    "upi_api_url": RechargeState.admin_upi_url,
    "cwallet_api_key": RechargeState.admin_cwallet_key,
    "cwallet_api_url": RechargeState.admin_cwallet_url,
    "binance_api_key": RechargeState.admin_binance_key,
    "binance_secret": RechargeState.admin_binance_secret,
}


def register_recharge_handlers(dp, bot, users_col, txns_col, crypto_col, settings_col, ADMIN_IDS, *, prime_addresses=None):
    # The FamPay API key lives in this same settings collection (admin panel).
    fampay_settings.bind(settings_col)
    gateway_settings.bind(settings_col)
    """Register recharge handlers and return the automatic sweeper starter.

    ``txns_col`` contains INR gateway, manual UPI, and Cwallet transactions.
    ``crypto_col`` is kept for the pre-existing OxaPay flow so
    old invoices and history continue to work exactly as before.
    """

    def is_admin(uid: int) -> bool:
        return uid in ADMIN_IDS

    # Avoid crediting the same FamPay transaction/UTR twice in this bot.
    # The API's already_verified flag is also checked before any credit.
    for index_name, index_field in (
        ("uniq_fampay_transaction", "claimed_txn_normalized"),
        ("uniq_fampay_utr", "claimed_utr_normalized"),
    ):
        try:
            txns_col.create_index(index_field, unique=True, sparse=True, name=index_name)
        except Exception as exc:
            print(f"[fampay] Could not create {index_name} index: {exc}")

    def get_balance(user_id: int) -> float:
        user = users_col.find_one({"_id": user_id})
        return user.get("balance", 0) if user else 0

    async def _credit_deposit_and_referral_commission(user_id: int, amount_inr: float, method_label: str = "Deposit") -> float:
        """Credit a deposit, then pay Referral Commission to the referrer only.

        There is no "deposit commission" for the depositor.  If ``user_id``
        was referred by someone, that referrer earns the admin-set
        ``refer_commission_percent`` % of this deposit; the depositor only
        receives their own deposited amount.
        """
        users_col.update_one(
            {"_id": user_id}, {"$inc": {"balance": amount_inr}}, upsert=True
        )
        new_balance = get_balance(user_id)
        try:
            user_doc = users_col.find_one({"_id": user_id}) or {}
            referrer_id = user_doc.get("referred_by")
            if referrer_id and referrer_id != user_id and amount_inr > 0:
                feat = settings_col.find_one({"_id": "bot_features"}) or {}
                comm_pct = float(feat.get("refer_commission_percent", 2.0))
                if comm_pct > 0:
                    comm_inr = round(float(amount_inr) * (comm_pct / 100.0), 2)
                    if comm_inr > 0:
                        users_col.update_one(
                            {"_id": referrer_id},
                            {"$inc": {"balance": comm_inr, "referral_earnings": comm_inr}},
                        )
                        ref_doc = users_col.find_one({"_id": referrer_id}) or {}
                        ref_bal = float(ref_doc.get("balance", 0.0))
                        await bot.send_message(
                            referrer_id,
                            f"<h2>🎁 Referral Commission Earned!</h2>"
                            f"<blockquote>"
                            f"💰 <b>Referral Commission:</b> <code>+₹{comm_inr:.2f}</code> ({comm_pct:g}%)<br>"
                            f"👤 <b>Your Referral's User ID:</b> <code>{user_id}</code><br>"
                            f"💳 <b>Your Referral's Deposit:</b> <code>₹{float(amount_inr):.2f}</code> ({escape(method_label)})<br>"
                            f"🏦 <b>Your New Balance:</b> <code>₹{ref_bal:.2f}</code>"
                            f"</blockquote>",
                            parse_mode="HTML",
                        )
        except Exception as exc:
            print(f"[referral_commission] error: {exc}")
        return new_balance

    def _fmt_amount(value, decimals: int = 8) -> str:
        """Format a number without noisy trailing zeroes for Telegram text."""
        try:
            number = float(value)
        except (TypeError, ValueError, OverflowError):
            return "0"
        if not math.isfinite(number):
            return "0"
        formatted = f"{number:.{decimals}f}".rstrip("0").rstrip(".")
        return formatted or "0"

    def _fmt_dt(value) -> str:
        """Format a datetime for Telegram text (IST-safe, just readable)."""
        if not value:
            return "N/A"
        if isinstance(value, datetime.datetime):
            return value.strftime("%d %b %Y, %I:%M %p")
        return str(value)

    def _parse_positive_amount(value):
        try:
            amount = float(str(value).strip())
        except (TypeError, ValueError):
            return None
        if not math.isfinite(amount) or amount <= 0:
            return None
        return amount

    def _back_kb(callback_data: str = "recharge", text: str = "⬅️ Back"):
        kb = InlineKeyboardBuilder()
        kb.button(text=text, callback_data=callback_data)
        kb.adjust(1)
        return kb

    def _cancel_kb(callback_data: str = "recharge"):
        """Small, consistent back keyboard used by every user prompt."""
        return _back_kb(callback_data, text="⬅️ Back to Deposit Menu")

    async def _delete_message(message):
        try:
            await message.delete()
        except Exception:
            pass

    async def _delete_saved_prompt(user_id: int, data: dict):
        prompt_id = data.get("last_msg")
        if prompt_id:
            try:
                await bot.delete_message(user_id, prompt_id)
            except Exception:
                pass

    def _network_token(network: str) -> str:
        """Short stable callback token; network labels need not be URL-safe."""
        return hashlib.sha256(str(network).encode("utf-8")).hexdigest()[:12]

    def _known_networks(settings_col):
        configured = get_usdt_networks(settings_col)
        names = []
        for network in SUPPORTED_USDT_NETWORKS:
            if network not in names:
                names.append(network)
        for network in configured:
            if network not in names:
                names.append(network)
        return names

    def _resolve_network(settings_col, token: str, include_unconfigured: bool = False):
        names = _known_networks(settings_col) if include_unconfigured else list(get_usdt_networks(settings_col))
        for network in names:
            if _network_token(network) == token:
                return network
        return None

    async def _send_admin_message(text: str):
        for admin_id in ADMIN_IDS:
            try:
                await bot.send_message(admin_id, text, parse_mode="HTML")
            except Exception as exc:
                print(f"Error sending admin notification to {admin_id}: {exc}")

    def _remember_user_profile(user_id: int, from_user=None):
        """Cache the user's name/username on their doc so later admin logs
        (auto-sweep, manual review, etc.) can show full details even when no
        live Telegram user object is available."""
        if from_user is None:
            return
        first = getattr(from_user, "first_name", "") or ""
        last = getattr(from_user, "last_name", "") or ""
        name = f"{first} {last}".strip() or None
        username = getattr(from_user, "username", None) or None
        if not name and not username:
            return
        try:
            update = {"$set": {}}
            if name:
                update["$set"]["name"] = name
                update["$set"]["full_name"] = name
            if username:
                update["$set"]["username"] = str(username).lstrip("@")
            users_col.update_one({"_id": user_id}, update)
        except Exception:
            pass

    def _user_details_text(user_id: int, from_user=None) -> str:
        """Full user details block (name / username / id) for admin logs.

        Prefers the live Telegram profile when available, otherwise reads the
        stored user doc so every admin notification can show them."""
        name = None
        username = None
        doc = users_col.find_one({"_id": user_id}) or {}
        if doc:
            name = (
                doc.get("name")
                or doc.get("full_name")
                or (
                    f"{doc.get('first_name', '') or ''} {doc.get('last_name', '') or ''}".strip()
                    or None
                )
            )
            username = doc.get("username") or None
            if username:
                username = str(username).lstrip("@")
        if from_user is not None:
            first = getattr(from_user, "first_name", "") or ""
            last = getattr(from_user, "last_name", "") or ""
            live_name = f"{first} {last}".strip() or None
            live_username = getattr(from_user, "username", None) or None
            if live_name:
                name = live_name
            if live_username:
                username = str(live_username).lstrip("@")
        lines = [f"👤 <b>Name:</b> {escape(name or 'N/A')}"]
        lines.append(
            f"🔗 <b>Username:</b> @{escape(username)}"
            if username
            else "🔗 <b>Username:</b> <i>None</i>"
        )
        lines.append(f"🆔 <b>User ID:</b> <code>{user_id}</code>")
        # <br> (not a bare newline) so Name / Username / User ID always render
        # on separate lines in both Rich and classic messages/captions.
        return "<br>".join(lines)

    # ==============================
    # TERMS & CONDITIONS MENU
    # ==============================
    async def show_recharge_terms(target, edit=False):
        text = (
            "<h2>⚠️ Wallet Deposit Terms &amp; Conditions</h2>"
            "<blockquote>📋 <b>Mandatory Deposit Policy</b><br>"
            "• 🔒 <b>Non-Refundable:</b> All wallet recharges are 100% final and non-refundable.<br>"
            "• 🏦 <b>No Bank/Crypto Withdrawal:</b> Added wallet balance is strictly for purchasing bot services and cannot be withdrawn back.<br>"
            "• 🌐 <b>Network Accuracy:</b> Always send crypto on the exact selected network. Cross-chain mistakes cannot be recovered.<br>"
            "• 📦 <b>Stock Policy:</b> If a specific country/service is temporarily out of stock, your balance stays safe in your wallet for any other service or restock.</blockquote>"
            "<p>🎧 <i>By tapping <b>✅ I Accept &amp; Continue</b> below, you agree to these terms. Contact Support anytime if you need help with a transaction.</i></p>"
        )
        kb = InlineKeyboardBuilder()
        kb.button(text="✅ I Accept & Continue", callback_data="recharge_accept_terms")
        kb.button(text="❌ Cancel", callback_data="back_main")
        kb.adjust(1)

        if edit:
            try:
                await target.edit_text(text, parse_mode="HTML", reply_markup=kb.as_markup())
            except Exception:
                await _delete_message(target)
                await target.answer(text, parse_mode="HTML", reply_markup=kb.as_markup())
        else:
            await target.answer(text, parse_mode="HTML", reply_markup=kb.as_markup())

    # ==============================
    # MAIN RECHARGE MENU
    # ==============================
    async def show_recharge_menu(target, state: FSMContext, edit=False):
        await state.clear()
        settings = get_settings(settings_col)
        chat_id = getattr(getattr(target, "chat", None), "id", None)
        current_bal = get_balance(chat_id) if isinstance(chat_id, int) else 0.0

        kb = InlineKeyboardBuilder()
        available = 0

        if settings.get("active_inr_gateway"):
            kb.button(
                text="💳 Instant UPI (Auto)",
                callback_data="recharge_upi_auto",
                icon_custom_emoji_id=UPI_EMOJI_ID,
            )
            available += 1
        if settings.get("manual_upi_enabled", False):
            kb.button(
                text="🏦 UPI Transfer (Manual Approval)",
                callback_data="recharge_upi_manual",
                icon_custom_emoji_id=UPI_EMOJI_ID,
            )
            available += 1
        if settings.get("binance_enabled", True):
            kb.button(text="🅱️ Binance Pay (Auto)", callback_data="recharge_binance")
            available += 1
        if settings.get("crypto_enabled", True):
            kb.button(text="🪙 Crypto & USDT (Auto)", callback_data="recharge_crypto")
            available += 1
        if settings.get("cwallet_manual_enabled", True):
            kb.button(text="🧾 Cwallet ID (Manual Approval)", callback_data="recharge_cwallet_manual")
            available += 1
        kb.button(text="📜 Deposit History", callback_data="recharge_history")
        kb.button(text="⬅️ Back to Main Menu", callback_data="back_main")
        kb.adjust(1)

        if available == 0:
            text = (
                "<h2>💳 Add Wallet Balance</h2>"
                f"<blockquote>💰 <b>Current Balance:</b> <code>₹{_fmt_amount(current_bal, 2)}</code></blockquote>"
                "<blockquote>⚠️ <b>Gateways Offline</b><br>"
                "All deposit methods are temporarily undergoing maintenance. Please contact <b>Support</b> for assistance.</blockquote>"
            )
        else:
            text = (
                "<h2>💳 Deposit &amp; Wallet Top-Up</h2>"
                f"<blockquote>💰 <b>Available Balance:</b> <code>₹{_fmt_amount(current_bal, 2)}</code><br>"
                f"💱 <b>Crypto Rate:</b> <code>1 USDT = ₹{USDT_TO_INR}</code> · <b>Min INR:</b> <code>₹{MIN_INR_DEPOSIT}</code></blockquote>"
                "<p>👇 <i>Select your preferred payment method below:</i></p>"
            )

        if edit:
            try:
                await target.edit_text(text, parse_mode="HTML", reply_markup=kb.as_markup())
            except Exception:
                await _delete_message(target)
                await target.answer(text, parse_mode="HTML", reply_markup=kb.as_markup())
        else:
            await target.answer(text, parse_mode="HTML", reply_markup=kb.as_markup())
        await state.set_state(RechargeState.choose_method)

    # ==============================
    # TRIGGERS / TERMS
    # ==============================
    @dp.callback_query(F.data == "recharge")
    async def recharge_btn(cq: CallbackQuery, state: FSMContext):
        user_id = cq.from_user.id
        _remember_user_profile(user_id, cq.from_user)
        user = users_col.find_one({"_id": user_id}) or {}
        if user.get("recharge_terms_accepted"):
            await show_recharge_menu(cq.message, state, edit=True)
        else:
            await show_recharge_terms(cq.message, edit=True)
        await cq.answer()

    @dp.message(Command("recharge"))
    async def recharge_cmd(message: Message, state: FSMContext):
        user_id = message.from_user.id
        _remember_user_profile(user_id, message.from_user)
        user = users_col.find_one({"_id": user_id}) or {}
        if user.get("recharge_terms_accepted"):
            await show_recharge_menu(message, state, edit=False)
        else:
            await show_recharge_terms(message, edit=False)

    @dp.callback_query(F.data == "recharge_accept_terms")
    async def recharge_accept_terms(cq: CallbackQuery, state: FSMContext):
        users_col.update_one(
            {"_id": cq.from_user.id},
            {"$set": {"recharge_terms_accepted": True}},
            upsert=True,
        )
        await show_recharge_menu(cq.message, state, edit=True)
        await cq.answer("Terms accepted")

    # ==============================
    # CRYPTO METHOD SUBMENU
    # ==============================
    async def show_crypto_menu(target, state: FSMContext, edit=False):
        await state.clear()
        settings = get_settings(settings_col)
        kb = InlineKeyboardBuilder()
        available = 0

        if settings.get("usdt_enabled", True):
            kb.button(text="💵 USDT — Direct Network (Auto)", callback_data="recharge_usdt")
            available += 1
        if settings.get("crypto_enabled", True):
            kb.button(text="🌐 All Crypto Coins — (Auto)", callback_data="recharge_oxapay")
            available += 1
        kb.button(text="⬅️ Back to Deposit Menu", callback_data="recharge")
        kb.adjust(1)

        if available:
            text = (
                "<h2>🪙 Crypto &amp; Stablecoin Deposits</h2>"
                f"<blockquote>💱 <b>Exchange Rate:</b> <code>1 USDT = ₹{USDT_TO_INR}</code><br>"
                f"💵 <b>Minimum Deposit:</b> <code>{MIN_USDT} USDT</code><br>"
                "⚡ <b>Settlement:</b> Instant automatic credit upon confirmation</blockquote>"
                "<p>👇 <i>Select a crypto payment route below:</i></p>"
            )
        else:
            text = (
                "<h2>🪙 Crypto Deposits</h2>"
                "<blockquote>⚠️ Crypto deposits are temporarily unavailable. Please contact <b>Support</b>.</blockquote>"
            )

        if edit:
            try:
                await target.edit_text(text, parse_mode="HTML", reply_markup=kb.as_markup())
            except Exception:
                await _delete_message(target)
                await target.answer(text, parse_mode="HTML", reply_markup=kb.as_markup())
        else:
            await target.answer(text, parse_mode="HTML", reply_markup=kb.as_markup())
        await state.set_state(RechargeState.choose_method)

    @dp.callback_query(F.data == "recharge_crypto")
    async def recharge_crypto(cq: CallbackQuery, state: FSMContext):
        settings = get_settings(settings_col)
        if not settings.get("crypto_enabled", True):
            await cq.answer("⚠️ Crypto payment is currently unavailable.", show_alert=True)
            return
        await show_crypto_menu(cq.message, state, edit=True)
        await cq.answer()

    # ==============================
    # UPI invoice flow + static FamPay QR / reference verification
    # ==============================
    @dp.callback_query(F.data == "recharge_upi_auto")
    async def recharge_upi_auto(cq: CallbackQuery, state: FSMContext):
        settings = get_settings(settings_col)
        gateway = settings.get("active_inr_gateway")

        if gateway == "fampay":
            await _delete_message(cq.message)
            await state.clear()

            payment_id = f"fampay_{cq.from_user.id}_{secrets.token_hex(8)}"
            now = datetime.datetime.utcnow()
            txns_col.insert_one({
                "_id": payment_id,
                "user_id": cq.from_user.id,
                "method": "fampay",
                "amount": None,
                "status": "pending",
                "created_at": now,
            })

            kb = InlineKeyboardBuilder()
            kb.button(text="📋 Copy UPI ID", copy_text=CopyTextButton(text=FAMPAY_UPI))
            kb.button(
                text="✅ I Paid — Verify UTR / Transaction ID",
                callback_data=f"verify_fampay:{payment_id}",
            )
            kb.button(text="⬅️ Back to Deposit Menu", callback_data="recharge")
            kb.adjust(1)
            caption = (
                "<h2>📲 FamPay / UPI Instant Deposit</h2>"
                "<blockquote>👤 <b>Payee Name:</b> Swati Kumari<br>"
                f"🆔 <b>UPI ID:</b> <code>{FAMPAY_UPI}</code><br>"
                f"💵 <b>Minimum Deposit:</b> <code>₹{MIN_INR_DEPOSIT}</code></blockquote>"
                "<blockquote>⚡ <b>How to Complete Payment</b><br>"
                "1. Scan the QR code above or pay directly to the UPI ID.<br>"
                "2. Tap <b>✅ I Paid — Verify UTR / Transaction ID</b> below.<br>"
                "3. Send your 12-digit UTR or FamPay Transaction ID for instant credit!</blockquote>"
            )
            qr_photo = BufferedInputFile(
                base64.b64decode(FAMPAY_QR_PNG_BASE64),
                filename="fampay-static-qr.png",
            )
            await cq.message.answer_photo(
                qr_photo, caption=caption, parse_mode="HTML", reply_markup=kb.as_markup()
            )

        elif gateway == "upi":
            await _delete_message(cq.message)
            msg = await cq.message.answer(
                "<h2>📲 Instant UPI QR Deposit</h2>"
                f"<blockquote>💵 <b>Minimum Deposit:</b> <code>₹{MIN_INR_DEPOSIT}</code><br>"
                "⚡ <b>Verification:</b> Automatic every 60s + instant manual check</blockquote>"
                "<p>✍️ <i>Send the INR amount (₹) you want to deposit:</i></p>",
                parse_mode="HTML",
                reply_markup=_cancel_kb().as_markup(),
            )
            await state.update_data(last_msg=msg.message_id)
            await state.set_state(RechargeState.upi_amount)
        else:
            await cq.answer("⚠️ UPI payment is currently unavailable.", show_alert=True)
            return
        await cq.answer()

    @dp.callback_query(F.data == "recharge_upi_manual")
    async def recharge_upi_manual(cq: CallbackQuery, state: FSMContext):
        settings = get_settings(settings_col)
        if not settings.get("manual_upi_enabled", False):
            await cq.answer("⚠️ Manual UPI is currently unavailable.", show_alert=True)
            return
        if not all((
            settings.get("manual_upi_id"),
            settings.get("manual_upi_name"),
            settings.get("manual_upi_qr_file_id"),
        )):
            await cq.answer("⚠️ Manual UPI is not fully configured yet. Contact Support.", show_alert=True)
            return

        await _delete_message(cq.message)
        await state.clear()
        prompt = await cq.message.answer(
            "<h2>🏦 Manual UPI Deposit — Enter Amount</h2>"
            f"<blockquote>💵 <b>Minimum Deposit:</b> <code>₹{MIN_INR_DEPOSIT}</code><br>"
            "📸 <b>Verification:</b> Upload payment screenshot after transfer for admin approval.</blockquote>"
            "<p>✍️ <i>Send the INR amount (₹) you want to deposit:</i></p>",
            parse_mode="HTML",
            reply_markup=_cancel_kb().as_markup(),
        )
        await state.update_data(last_msg=prompt.message_id)
        await state.set_state(RechargeState.manual_upi_amount)
        await cq.answer()

    @dp.message(StateFilter(RechargeState.manual_upi_amount))
    async def manual_upi_amount_entered(message: Message, state: FSMContext):
        data = await state.get_data()
        amount = _parse_positive_amount(message.text)
        await _delete_message(message)
        await _delete_saved_prompt(message.chat.id, data)

        if amount is None or amount < MIN_INR_DEPOSIT:
            prompt = await message.answer(
                f"❌ <b>Invalid amount.</b> Enter ₹{MIN_INR_DEPOSIT} or more.",
                parse_mode="HTML",
                reply_markup=_cancel_kb().as_markup(),
            )
            await state.update_data(last_msg=prompt.message_id)
            return

        settings = get_settings(settings_col)
        upi_id = str(settings.get("manual_upi_id") or "").strip()
        payee_name = str(settings.get("manual_upi_name") or "").strip()
        qr_file_id = settings.get("manual_upi_qr_file_id")
        if (
            not settings.get("manual_upi_enabled", False)
            or not upi_id or not payee_name or not qr_file_id
        ):
            await state.clear()
            await message.answer(
                "⚠️ Manual UPI is not available right now. Please contact Support.",
                reply_markup=_cancel_kb().as_markup(),
            )
            return

        now = datetime.datetime.utcnow()
        request_id = (
            f"upm_{message.from_user.id}_{int(now.timestamp())}_{secrets.token_hex(3)}"
        )
        txns_col.insert_one({
            "_id": request_id,
            "user_id": message.from_user.id,
            "method": "upi_manual",
            "upi_id": upi_id,
            "payee_name": payee_name,
            "amount": amount,
            "amount_inr": amount,
            "currency": "INR",
            "status": "pending",
            "created_at": now,
        })

        kb = InlineKeyboardBuilder()
        kb.button(text="📋 Copy UPI ID", copy_text=CopyTextButton(text=upi_id))
        kb.button(text="✅ I Have Paid — Send Screenshot", callback_data=f"manual_upi_paid:{request_id}")
        kb.button(text="⬅️ Back to Deposit Menu", callback_data="recharge")
        kb.adjust(1)
        caption = (
            "<h2>🏦 Manual UPI Transfer</h2>"
            f"<blockquote>👤 <b>Payee Name:</b> {escape(payee_name)}<br>"
            f"🆔 <b>UPI ID:</b> <code>{escape(upi_id)}</code><br>"
            f"💰 <b>Exact Amount to Pay:</b> <code>₹{_fmt_amount(amount, 2)}</code></blockquote>"
            "<blockquote>📸 <b>Next Step</b><br>"
            "Pay the exact amount using the QR code or UPI ID above, then tap "
            "<b>✅ I Have Paid — Send Screenshot</b> to upload your payment receipt for admin approval.</blockquote>"
        )
        try:
            await message.answer_photo(
                qr_file_id, caption=caption, parse_mode="HTML", reply_markup=kb.as_markup()
            )
        except Exception as exc:
            print(f"[manual_upi] Could not send configured QR: {exc}")
            await message.answer(caption, parse_mode="HTML", reply_markup=kb.as_markup())
        await state.clear()

    @dp.callback_query(F.data.startswith("manual_upi_paid:"))
    async def manual_upi_paid(cq: CallbackQuery, state: FSMContext):
        request_id = cq.data.split(":", 1)[1]
        tx = txns_col.find_one({
            "_id": request_id,
            "user_id": cq.from_user.id,
            "method": "upi_manual",
            "status": "pending",
        })
        if not tx:
            await cq.answer("Manual UPI request not found or already processed.", show_alert=True)
            return

        await state.clear()
        prompt = await cq.message.answer(
            "<h2>📸 Upload Payment Screenshot</h2>"
            "<blockquote>Upload a clear screenshot of your completed UPI transfer as a photo/image.<br>"
            "An administrator will verify the screenshot and credit your wallet promptly.</blockquote>",
            parse_mode="HTML",
            reply_markup=_cancel_kb().as_markup(),
        )
        await state.update_data(manual_upi_request_id=request_id, last_msg=prompt.message_id)
        await state.set_state(RechargeState.manual_upi_proof)
        await cq.answer()

    @dp.message(StateFilter(RechargeState.manual_upi_proof))
    async def manual_upi_proof_received(message: Message, state: FSMContext):
        data = await state.get_data()
        file_id = None
        file_type = None
        if getattr(message, "photo", None):
            file_id = message.photo[-1].file_id
            file_type = "photo"
        elif getattr(message, "document", None) and str(
            getattr(message.document, "mime_type", "")
        ).startswith("image/"):
            file_id = message.document.file_id
            file_type = "document"

        if not file_id:
            await _delete_message(message)
            prompt = await message.answer(
                "❌ Please send the payment screenshot as a photo or image file.",
                reply_markup=_cancel_kb().as_markup(),
            )
            await state.update_data(last_msg=prompt.message_id)
            return

        await _delete_message(message)
        await _delete_saved_prompt(message.chat.id, data)
        request_id = data.get("manual_upi_request_id")
        tx = txns_col.find_one({
            "_id": request_id,
            "user_id": message.from_user.id,
            "method": "upi_manual",
            "status": "pending",
        }) if request_id else None
        if not tx:
            await state.clear()
            await message.answer(
                "❌ This Manual UPI request was not found or is already processed.",
                reply_markup=_cancel_kb().as_markup(),
            )
            return

        now = datetime.datetime.utcnow()
        result = txns_col.update_one(
            {"_id": request_id, "method": "upi_manual", "status": "pending"},
            {"$set": {
                "proof_file_id": file_id,
                "proof_file_type": file_type,
                "proof_submitted_at": now,
            }},
        )
        if getattr(result, "modified_count", 1) == 0:
            await state.clear()
            await message.answer("This Manual UPI request was already processed.")
            return

        tx["proof_file_id"] = file_id
        tx["proof_file_type"] = file_type
        tx["proof_submitted_at"] = now
        user_id = message.from_user.id
        _remember_user_profile(user_id, message.from_user)
        admin_kb = InlineKeyboardBuilder()
        admin_kb.button(text="✅ Accept", callback_data=f"manual_upi_approve:{request_id}")
        admin_kb.button(text="❌ Reject", callback_data=f"manual_upi_reject:{request_id}")
        admin_kb.adjust(2)
        current_balance = get_balance(user_id)
        admin_caption = (
            "🏦 <b>Manual UPI — Review Required</b>\n\n"
            f"{_user_details_text(user_id, message.from_user)}\n"
            f"👤 <b>Payee:</b> {escape(str(tx.get('payee_name') or ''))}\n"
            f"🆔 <b>UPI ID:</b> <code>{escape(str(tx.get('upi_id') or ''))}</code>\n"
            f"💰 <b>Amount requested:</b> ₹{_fmt_amount(tx.get('amount_inr') or tx.get('amount'), 2)}\n"
            f"🏦 <b>Current balance:</b> ₹{_fmt_amount(current_balance, 2)}\n"
            f"🔖 <b>Request ID:</b> <code>{escape(request_id)}</code>\n"
            f"🕐 <b>Submitted:</b> <code>{_fmt_dt(now)}</code>\n\n"
            "<i>Verify the screenshot and amount, then Accept or Reject.</i>"
        )
        sent_to_admin = False
        for admin_id in ADMIN_IDS:
            try:
                if file_type == "document":
                    await bot.send_document(
                        admin_id, file_id, caption=admin_caption, parse_mode="HTML",
                        reply_markup=admin_kb.as_markup(),
                    )
                else:
                    await bot.send_photo(
                        admin_id, file_id, caption=admin_caption, parse_mode="HTML",
                        reply_markup=admin_kb.as_markup(),
                    )
                sent_to_admin = True
            except Exception as exc:
                print(f"Error sending Manual UPI proof to admin {admin_id}: {exc}")
                try:
                    await bot.send_message(
                        admin_id,
                        admin_caption + "\n\n⚠️ Screenshot could not be forwarded automatically.",
                        parse_mode="HTML",
                        reply_markup=admin_kb.as_markup(),
                    )
                    sent_to_admin = True
                except Exception:
                    pass

        await message.answer(
            "<h2>⏳ Manual UPI Proof Submitted</h2>"
            f"<blockquote>💰 <b>Requested Amount:</b> <code>₹{_fmt_amount(tx.get('amount_inr') or tx.get('amount'), 2)}</code><br>"
            f"🔖 <b>Request ID:</b> <code>{escape(request_id)}</code></blockquote>"
            + (
                "<blockquote>✅ <b>Under Review:</b> An administrator will verify your screenshot and credit your wallet shortly.</blockquote>"
                if sent_to_admin
                else "<blockquote>⚠️ Your request is saved, but admin notification failed. Please contact Support.</blockquote>"
            ),
            parse_mode="HTML",
            reply_markup=_cancel_kb().as_markup(),
        )
        await state.clear()

    @dp.message(StateFilter(RechargeState.upi_amount))
    async def upi_amount_entered(message: Message, state: FSMContext):
        data = await state.get_data()
        await _delete_message(message)
        await _delete_saved_prompt(message.chat.id, data)

        amount = _parse_positive_amount(message.text)
        if amount is None or amount < MIN_INR_DEPOSIT:
            msg = await message.answer(
                "<h2>❌ Invalid Deposit Amount</h2>"
                f"<blockquote>Please enter an amount of <b>₹{MIN_INR_DEPOSIT} or more</b>.</blockquote>",
                parse_mode="HTML",
                reply_markup=_cancel_kb().as_markup(),
            )
            await state.update_data(last_msg=msg.message_id)
            return

        wait_msg = await message.answer("⌛ <i>Generating UPI QR invoice…</i>", parse_mode="HTML")
        # `requests` is blocking: run the gateway call off the event loop.
        res = await asyncio.to_thread(create_upi_invoice, amount)
        if not res["success"]:
            await wait_msg.edit_text(
                f"<h2>❌ Gateway Error</h2><blockquote>{escape(str(res.get('error', 'Unable to create QR')))}</blockquote>",
                parse_mode="HTML",
                reply_markup=_cancel_kb().as_markup(),
            )
            await state.clear()
            return

        order_id = str(res["order_id"])
        now = datetime.datetime.utcnow()
        txns_col.insert_one({
            "_id": order_id,
            "user_id": message.from_user.id,
            "method": "upi",
            "amount": amount,
            "status": "pending",
            "created_at": now,
            "expires_at": now + datetime.timedelta(minutes=UPI_INVOICE_EXPIRY_MIN),
        })

        kb = InlineKeyboardBuilder()
        kb.button(text="✅ Verify Payment Now", callback_data=f"verify_upi:{order_id}")
        kb.button(text="⬅️ Back to Deposit Menu", callback_data="recharge")
        kb.adjust(1)
        caption = (
            "<h2>📲 Instant UPI QR Invoice</h2>"
            f"<blockquote>💵 <b>Amount to Pay:</b> <code>₹{_fmt_amount(amount, 2)}</code><br>"
            f"🆔 <b>Order ID:</b> <tg-spoiler><code>{escape(order_id)}</code></tg-spoiler><br>"
            f"⏳ <b>Validity:</b> <code>{UPI_INVOICE_EXPIRY_MIN} minutes</code></blockquote>"
            "<blockquote>⚡ <b>Auto-Verification Active</b><br>"
            "Scan with any UPI app (GPay, PhonePe, Paytm, FamPay). Our system auto-verifies every 60 seconds, "
            "or tap <b>✅ Verify Payment Now</b> immediately after paying!</blockquote>"
        )
        await wait_msg.delete()
        await message.answer_photo(
            res["qr_url"], caption=caption, parse_mode="HTML", reply_markup=kb.as_markup()
        )
        await state.clear()

    @dp.callback_query(F.data.startswith("verify_upi:"))
    async def verify_upi_cb(cq: CallbackQuery):
        order_id = cq.data.split(":", 1)[1]
        tx = txns_col.find_one({"_id": order_id})
        if not tx:
            await cq.answer("Invoice not found.", show_alert=True)
            return
        if tx.get("status") == "paid":
            await cq.answer("✅ Already credited!", show_alert=True)
            return

        if await asyncio.to_thread(verify_upi_invoice, order_id):
            await _credit_and_notify(cq, tx, method_label="UPI")
        else:
            await cq.answer("⏳ Payment not received yet. Try again in a moment.", show_alert=True)

    @dp.callback_query(F.data.startswith("verify_fampay:"))
    async def verify_fampay_cb(cq: CallbackQuery, state: FSMContext):
        payment_id = cq.data.split(":", 1)[1]
        tx = txns_col.find_one({
            "_id": payment_id,
            "user_id": cq.from_user.id,
            "method": "fampay",
        })
        if not tx:
            await cq.answer("Payment request not found.", show_alert=True)
            return
        if tx.get("status") == "paid":
            await cq.answer("✅ Already credited!", show_alert=True)
            return
        if tx.get("status") != "pending":
            await cq.answer("This payment request is no longer pending.", show_alert=True)
            return

        await state.clear()
        prompt = await cq.message.answer(
            "<h2>🧾 Verify UTR / FamPay Transaction ID</h2>"
            "<blockquote>Paste your 12-digit <b>UTR</b> or <b>FamPay Transaction ID</b> exactly as shown on your payment receipt.<br>"
            "⚡ <i>No screenshot or amount entry is needed — our system verifies and credits the exact amount automatically!</i></blockquote>",
            parse_mode="HTML",
            reply_markup=_cancel_kb().as_markup(),
        )
        await state.update_data(fampay_tx_id=payment_id, last_msg=prompt.message_id)
        await state.set_state(RechargeState.fampay_reference)
        await cq.answer()

    @dp.message(StateFilter(RechargeState.fampay_reference))
    async def fampay_reference_entered(message: Message, state: FSMContext):
        data = await state.get_data()
        reference = (message.text or "").strip()
        await _delete_message(message)
        await _delete_saved_prompt(message.chat.id, data)

        if not reference or len(reference) > 128 or any(ch.isspace() for ch in reference):
            prompt = await message.answer(
                "❌ <b>Invalid reference.</b> Send the UTR or transaction ID without spaces.",
                parse_mode="HTML",
                reply_markup=_cancel_kb().as_markup(),
            )
            await state.update_data(last_msg=prompt.message_id)
            return

        payment_id = data.get("fampay_tx_id")
        tx = txns_col.find_one({
            "_id": payment_id,
            "user_id": message.from_user.id,
            "method": "fampay",
        }) if payment_id else None
        if not tx:
            await state.clear()
            await message.answer(
                "❌ Payment session not found. Please start FamPay recharge again.",
                reply_markup=_cancel_kb().as_markup(),
            )
            return
        if tx.get("status") == "paid":
            await state.clear()
            await message.answer("✅ This payment has already been credited.")
            return
        if tx.get("status") != "pending":
            await state.clear()
            await message.answer(
                "This payment request is no longer pending.",
                reply_markup=_cancel_kb().as_markup(),
            )
            return

        normalized_input = reference.casefold()
        existing = txns_col.find_one({
            "method": "fampay",
            "$or": [
                {"claimed_txn_normalized": normalized_input},
                {"claimed_utr_normalized": normalized_input},
            ],
        })
        if existing and existing.get("_id") != payment_id:
            await state.clear()
            await message.answer(
                "⚠️ This FamPay payment reference has already been claimed. "
                "The same payment cannot be credited twice.",
                reply_markup=_cancel_kb().as_markup(),
            )
            return

        wait_msg = await message.answer("⌛ <i>Verifying payment…</i>", parse_mode="HTML")
        fampay_key, _fampay_source = await asyncio.to_thread(
            fampay_settings.resolve_api_key, settings_col
        )
        res = await asyncio.to_thread(verify_fampay_invoice, reference, fampay_key)

        if res.get("already_verified") is True:
            txns_col.update_one(
                {"_id": payment_id, "status": "pending"},
                {"$set": {"status": "duplicate", "verification_reference": reference}},
            )
            await state.clear()
            await wait_msg.edit_text(
                "⚠️ <b>This payment was already verified/claimed.</b>\n\n"
                "The same UTR or transaction cannot be credited again. If you believe "
                "this is a mistake, contact Support.",
                parse_mode="HTML",
                reply_markup=_cancel_kb().as_markup(),
            )
            return

        if not res.get("success") or res.get("received") is not True:
            status_code = int(res.get("status_code") or 0)
            if status_code == 401:
                # The API key is hard-coded in config.py, so a 401 means the
                # upstream rejected it. Log it for the admin and show the buyer a
                # normal "try again" message instead of a configuration error.
                logger.error("FamPay verify returned 401 for reference %s", reference)
                result_text = (
                    "⚠️ <b>Verification service is temporarily unavailable.</b> "
                    "You can send the same reference again in a little while."
                )
            elif status_code == 400:
                result_text = (
                    "❌ <b>That UTR/transaction ID is invalid.</b> "
                    "Check it and send the correct reference again."
                )
            elif status_code >= 500:
                result_text = (
                    "⚠️ <b>Verification service is temporarily unavailable.</b> "
                    "You can send the same reference again in a little while."
                )
            elif res.get("received") is False:
                result_text = (
                    "⏳ <b>Payment not found yet.</b> Check the reference and wait for "
                    "the payment to appear, then send the UTR/transaction ID again."
                )
            else:
                result_text = (
                    "⏳ <b>Payment could not be verified yet.</b> "
                    "Please check the reference and try again shortly."
                )
            await wait_msg.edit_text(
                result_text,
                parse_mode="HTML",
                reply_markup=_cancel_kb().as_markup(),
            )
            await state.update_data(last_msg=wait_msg.message_id)
            return

        if str(res.get("currency") or "").upper() != "INR":
            await state.clear()
            await wait_msg.edit_text(
                "❌ <b>Payment currency could not be confirmed as INR.</b> "
                "No credit was added. Please contact Support.",
                parse_mode="HTML",
                reply_markup=_cancel_kb().as_markup(),
            )
            return

        # The static QR has no fixed amount; credit the exact amount reported by the API.
        amount = _parse_positive_amount(res.get("amount"))
        if amount is None:
            await state.clear()
            await wait_msg.edit_text(
                "❌ <b>Payment was found, but the verification service returned an invalid amount.</b> "
                "No credit was added. Please contact Support.",
                parse_mode="HTML",
                reply_markup=_cancel_kb().as_markup(),
            )
            return
        if amount < MIN_INR_DEPOSIT:
            txns_col.update_one(
                {"_id": payment_id, "status": "pending"},
                {"$set": {
                    "status": "rejected",
                    "rejection_reason": "below_minimum",
                    "verification_reference": reference,
                    "amount": amount,
                }},
            )
            await state.clear()
            await wait_msg.edit_text(
                f"⚠️ <b>Received amount is below the ₹{MIN_INR_DEPOSIT} minimum deposit.</b> "
                "No balance was added. Please contact Support if you need help.",
                parse_mode="HTML",
                reply_markup=_cancel_kb().as_markup(),
            )
            return

        transaction_id = str(res.get("transaction_id") or "").strip()
        utr = str(res.get("utr") or "").strip()
        returned_references = {
            value.casefold()
            for value in (transaction_id, utr)
            if value
        }
        if normalized_input not in returned_references:
            await state.clear()
            await wait_msg.edit_text(
                "❌ <b>The returned payment reference did not match.</b> "
                "No credit was added; please contact Support.",
                parse_mode="HTML",
                reply_markup=_cancel_kb().as_markup(),
            )
            return

        claim_values = list({
            value.casefold()
            for value in (reference, transaction_id, utr)
            if value
        })
        duplicate = txns_col.find_one({
            "method": "fampay",
            "$or": [
                {"claimed_txn_normalized": {"$in": claim_values}},
                {"claimed_utr_normalized": {"$in": claim_values}},
            ],
        })
        if duplicate and duplicate.get("_id") != payment_id:
            await state.clear()
            await wait_msg.edit_text(
                "⚠️ <b>This FamPay payment has already been claimed.</b> "
                "The same payment cannot be credited twice.",
                parse_mode="HTML",
                reply_markup=_cancel_kb().as_markup(),
            )
            return

        claimed_txn = transaction_id or utr or reference
        extra_set = {
            "amount": amount,
            "claimed_txn": claimed_txn,
            "claimed_txn_normalized": claimed_txn.casefold(),
            "verification_reference": reference,
            "currency": str(res.get("currency") or "INR").upper(),
        }
        if transaction_id:
            extra_set["transaction_id"] = transaction_id
        if utr:
            extra_set["utr"] = utr
            extra_set["claimed_utr_normalized"] = utr.casefold()
        if res.get("date"):
            extra_set["fampay_date"] = res.get("date")
        if res.get("sender"):
            extra_set["sender"] = res.get("sender")
        tx.update(extra_set)

        await _credit_and_notify(
            message,
            tx,
            method_label="FamPay",
            sender=res.get("sender"),
            extra_set=extra_set,
        )
        await _delete_message(wait_msg)
        await state.clear()

    # ==============================
    # BINANCE PAY (AUTO)
    # ==============================
    @dp.callback_query(F.data == "recharge_binance")
    async def recharge_binance(cq: CallbackQuery, state: FSMContext):
        settings = get_settings(settings_col)
        if not settings.get("binance_enabled", True):
            await cq.answer("⚠️ Binance Pay is currently unavailable.", show_alert=True)
            return

        await _delete_message(cq.message)
        kb = InlineKeyboardBuilder()
        kb.button(text="📋 Copy Binance Pay ID", copy_text=CopyTextButton(text=str(BINANCE_PAY_ID)))
        kb.button(text="✅ Verify Payment Now", callback_data="binance_verify_start")
        kb.button(text="⬅️ Back to Deposit Menu", callback_data="recharge")
        kb.adjust(1)
        caption = (
            "<h2>🅱️ Binance Pay Instant Deposit</h2>"
            f"<blockquote>👤 <b>Payee Name:</b> Itachi_Era<br>"
            f"🆔 <b>Binance Pay ID:</b> <code>{escape(str(BINANCE_PAY_ID))}</code><br>"
            f"💱 <b>Rate:</b> <code>1 USDT = ₹{USDT_TO_INR}</code></blockquote>"
            "<blockquote>⚡ <b>How to Pay</b><br>"
            "1. Open Binance App → Binance Pay → Send to the Pay ID above.<br>"
            "2. Tap <b>✅ Verify Payment Now</b> below.<br>"
            "3. Paste your Binance Order ID or Transaction ID for instant credit!</blockquote>"
        )
        if BINANCE_QR_URL:
            await cq.message.answer_photo(
                BINANCE_QR_URL, caption=caption, parse_mode="HTML", reply_markup=kb.as_markup()
            )
        else:
            await cq.message.answer(caption, parse_mode="HTML", reply_markup=kb.as_markup())
        await cq.answer()

    @dp.callback_query(F.data == "binance_verify_start")
    async def binance_verify_start(cq: CallbackQuery, state: FSMContext):
        msg = await cq.message.answer(
            "<h2>🆔 Verify Binance Pay Order</h2>"
            "<blockquote>Paste your <b>Binance Pay Order ID</b> or <b>Transaction ID</b> below for instant verification:</blockquote>",
            parse_mode="HTML",
            reply_markup=_cancel_kb().as_markup(),
        )
        await state.update_data(last_msg=msg.message_id)
        await state.set_state(RechargeState.binance_orderid)
        await cq.answer()

    @dp.message(StateFilter(RechargeState.binance_orderid))
    async def binance_orderid_entered(message: Message, state: FSMContext):
        data = await state.get_data()
        target = message.text.strip() if message.text else ""
        await _delete_message(message)
        await _delete_saved_prompt(message.chat.id, data)
        await state.clear()

        if not target:
            await message.answer("<h2>❌ Invalid Order ID</h2><blockquote>Please provide a valid Binance Order ID.</blockquote>", reply_markup=_cancel_kb().as_markup())
            return

        if txns_col.find_one({"_id": f"bnc_{target}"}):
            await message.answer(
                "<h2>⚠️ Already Claimed</h2><blockquote>This Binance Order ID has already been credited.</blockquote>",
                reply_markup=_cancel_kb().as_markup(),
            )
            return

        wait_msg = await message.answer("⌛ <i>Verifying with Binance Pay…</i>", parse_mode="HTML")
        res = await asyncio.to_thread(verify_binance_order, target)
        if not res.get("success"):
            await wait_msg.edit_text(
                "<h2>❌ Payment Not Found</h2><blockquote>Please verify that your Order ID is accurate and try again in a moment.</blockquote>",
                parse_mode="HTML",
                reply_markup=_cancel_kb().as_markup(),
            )
            return

        amount_value = _parse_positive_amount(res.get("amount"))
        if amount_value is None:
            await wait_msg.edit_text(
                "❌ Invalid payment amount returned by Binance.",
                reply_markup=_cancel_kb().as_markup(),
            )
            return
        amount_inr = amount_value if str(res.get("currency")).upper() == "INR" else round(
            amount_value * USDT_TO_INR, 2
        )
        now = datetime.datetime.utcnow()
        txns_col.insert_one({
            "_id": f"bnc_{target}",
            "user_id": message.from_user.id,
            "method": "binance",
            "amount": amount_inr,
            "amount_received": amount_value,
            "currency": res.get("currency"),
            "status": "paid",
            "created_at": now,
            "settled_at": now,
        })
        new_balance = await _credit_deposit_and_referral_commission(
            message.from_user.id, amount_inr, "Binance Pay"
        )

        await wait_msg.edit_text(
            "<h2>✅ Binance Pay Deposit Verified!</h2>"
            f"<blockquote>💰 <b>Amount Credited:</b> <code>₹{_fmt_amount(amount_inr, 2)}</code><br>"
            f"🏦 <b>Updated Balance:</b> <code>₹{_fmt_amount(new_balance, 2)}</code><br>"
            f"👤 <b>Payer:</b> <code>{escape(str(res.get('payer_name', 'N/A')))}</code><br>"
            f"🆔 <b>Order ID:</b> <tg-spoiler><code>{escape(target)}</code></tg-spoiler></blockquote>",
            parse_mode="HTML",
            reply_markup=_cancel_kb().as_markup(),
        )
        _remember_user_profile(message.from_user.id, message.from_user)
        await _send_admin_message(
            "🅱️ <b>Binance Pay Received</b>\n\n"
            f"{_user_details_text(message.from_user.id, message.from_user)}\n"
            f"💵 <b>Amount:</b> {_fmt_amount(amount_value)} {escape(str(res.get('currency') or 'INR'))}\n"
            f"💰 <b>Total (INR):</b> ₹{_fmt_amount(amount_inr, 2)}\n"
            f"🏦 <b>New Balance:</b> ₹{_fmt_amount(new_balance, 2)}\n"
            f"🆔 <b>Order ID:</b> <code>{escape(target)}</code>"
        )

    # ==============================
    # CRYPTO: ALL COINS / CURRENCY (OXAPAY)
    # ==============================
    @dp.callback_query(F.data == "recharge_oxapay")
    async def recharge_oxapay(cq: CallbackQuery, state: FSMContext):
        settings = get_settings(settings_col)
        if not settings.get("crypto_enabled", True):
            await cq.answer("⚠️ Crypto payment is currently unavailable.", show_alert=True)
            return
        await _delete_message(cq.message)
        msg = await cq.message.answer(
            "<h2>🌐 Multi-Coin Crypto Deposit</h2>"
            f"<blockquote>💱 <b>Rate:</b> <code>1 USDT = ₹{USDT_TO_INR}</code><br>"
            f"💵 <b>Minimum Deposit:</b> <code>{MIN_USDT} USDT</code><br>"
            "🪙 <b>Supported Coins:</b> USDT, TRX, TON, BTC, LTC, ETH, BNB &amp; more</blockquote>"
            "<p>✍️ <i>Enter the deposit amount in <b>USDT</b>:</i></p>",
            parse_mode="HTML",
            reply_markup=_cancel_kb("recharge_crypto").as_markup(),
        )
        await state.update_data(last_msg=msg.message_id)
        await state.set_state(RechargeState.crypto_amount)
        await cq.answer()

    # Compatibility for invoices created by an older deployment that pointed
    # the OxaPay button at this callback name.
    @dp.callback_query(F.data == "recharge_crypto_oxapay")
    async def recharge_crypto_oxapay_compat(cq: CallbackQuery, state: FSMContext):
        await recharge_oxapay(cq, state)

    @dp.message(StateFilter(RechargeState.crypto_amount))
    async def crypto_amt(message: Message, state: FSMContext):
        data = await state.get_data()
        await _delete_message(message)
        await _delete_saved_prompt(message.chat.id, data)

        usdt = _parse_positive_amount(message.text)
        if usdt is None or usdt < MIN_USDT:
            msg = await message.answer(
                "<h2>❌ Invalid Amount</h2>"
                f"<blockquote>Please enter at least <b>{MIN_USDT} USDT</b>.</blockquote>",
                parse_mode="HTML",
                reply_markup=_cancel_kb("recharge_crypto").as_markup(),
            )
            await state.update_data(last_msg=msg.message_id)
            return

        wait_msg = await message.answer("⌛ <i>Generating crypto invoice…</i>", parse_mode="HTML")
        order_id = f"Oxa_{message.from_user.id}_{int(datetime.datetime.now().timestamp())}"
        res = await asyncio.to_thread(create_invoice, usdt, order_id)
        if not res["success"]:
            await wait_msg.edit_text(
                f"<h2>❌ Gateway Error</h2><blockquote>{escape(str(res.get('error', 'Unable to create invoice')))}</blockquote>",
                parse_mode="HTML",
                reply_markup=_cancel_kb("recharge_crypto").as_markup(),
            )
            await state.clear()
            return

        inv_data = res["data"]
        track_id = str(inv_data["track_id"])
        pay_url = inv_data["payment_url"]
        inr_val = round(usdt * USDT_TO_INR, 2)
        crypto_col.insert_one({
            "user_id": message.from_user.id,
            "track_id": track_id,
            "method": "oxapay",
            "amount_usdt": usdt,
            "amount_inr": inr_val,
            "status": "pending",
            "created_at": datetime.datetime.utcnow(),
        })

        kb = InlineKeyboardBuilder()
        kb.button(text="💳 Open Payment Page", url=pay_url)
        kb.button(text="✅ I Have Paid — Check Status", callback_data=f"check_crypto:{track_id}")
        kb.button(text="❌ Cancel Invoice", callback_data=f"cancel_crypto:{track_id}")
        kb.button(text="⬅️ Back", callback_data="recharge_crypto")
        kb.adjust(1)
        await wait_msg.delete()
        await message.answer(
            "<h2>🌐 Multi-Coin Crypto Invoice</h2>"
            f"<blockquote>💵 <b>Invoice Amount:</b> <code>{_fmt_amount(usdt)} USDT</code><br>"
            f"💰 <b>Wallet Credit:</b> <code>₹{_fmt_amount(inr_val, 2)}</code><br>"
            f"🆔 <b>Track ID:</b> <code>{escape(track_id)}</code><br>"
            "⏳ <b>Validity:</b> <code>30 minutes</code></blockquote>"
            "<blockquote>⚡ <b>Instructions</b><br>"
            "1. Tap <b>💳 Open Payment Page</b> and choose your coin/network.<br>"
            "2. Send the exact amount shown on the checkout screen.<br>"
            "3. Tap <b>✅ I Have Paid — Check Status</b> to credit your balance!</blockquote>",
            parse_mode="HTML",
            reply_markup=kb.as_markup(),
        )
        await state.clear()

    @dp.callback_query(F.data.startswith("check_crypto:"))
    async def check_crypto(cq: CallbackQuery):
        track_id = cq.data.split(":", 1)[1]
        inv = crypto_col.find_one({"track_id": track_id})
        if not inv:
            await cq.answer("Invoice not found.", show_alert=True)
            return
        if inv.get("status") == "paid":
            await cq.answer("✅ Already credited!", show_alert=True)
            return

        api_res = await asyncio.to_thread(check_invoice, track_id)
        remote_status = "unknown"
        if isinstance(api_res.get("data"), dict) and "status" in api_res["data"]:
            remote_status = str(api_res["data"]["status"]).lower()
        elif "status" in api_res:
            remote_status = str(api_res["status"]).lower()

        if remote_status in ["paid", "complete", "confirmed"]:
            result = crypto_col.update_one(
                {"track_id": track_id, "status": {"$ne": "paid"}},
                {"$set": {"status": "paid", "settled_at": datetime.datetime.utcnow()}},
            )
            if getattr(result, "modified_count", 1) == 0:
                await cq.answer("✅ Already credited!", show_alert=True)
                return
            usdt = inv["amount_usdt"]
            inr = inv["amount_inr"]
            new_balance = await _credit_deposit_and_referral_commission(
                inv["user_id"], inr, "OxaPay Crypto"
            )
            await _delete_message(cq.message)
            await bot.send_message(
                inv["user_id"],
                "<h2>✅ Crypto Deposit Confirmed!</h2>"
                f"<blockquote>💵 <b>Amount Received:</b> <code>{_fmt_amount(usdt)} USDT</code><br>"
                f"💰 <b>INR Credited:</b> <code>₹{_fmt_amount(inr, 2)}</code><br>"
                f"🏦 <b>Updated Balance:</b> <code>₹{_fmt_amount(new_balance, 2)}</code><br>"
                f"🆔 <b>Track ID:</b> <code>{escape(track_id)}</code></blockquote>",
                parse_mode="HTML",
                reply_markup=_cancel_kb().as_markup(),
            )
            _remember_user_profile(inv["user_id"], cq.from_user)
            await _send_admin_message(
                "🚀 <b>New All Coins Payment Received</b>\n\n"
                f"{_user_details_text(inv['user_id'], cq.from_user)}\n"
                f"🧾 <b>Method:</b> All Coins / Currency\n"
                f"🪙 <b>Amount:</b> {_fmt_amount(usdt)} USDT\n"
                f"💰 <b>Total (INR):</b> ₹{_fmt_amount(inr, 2)}\n"
                f"🏦 <b>New Balance:</b> ₹{_fmt_amount(new_balance, 2)}\n"
                f"🧾 <b>Track ID:</b> <code>{escape(track_id)}</code>"
            )
        elif remote_status == "confirming":
            await cq.answer("⏳ Payment detected! Waiting for blockchain confirmation.", show_alert=True)
        else:
            await cq.answer(
                f"Status: {escape(remote_status.capitalize())}\nPayment not confirmed yet.",
                show_alert=True,
            )

    @dp.callback_query(F.data.startswith("cancel_crypto:"))
    async def cancel_crypto(cq: CallbackQuery, state: FSMContext):
        await show_crypto_menu(cq.message, state, edit=True)
        await cq.answer()

    # ==============================
    # USDT (CWALLET API, AUTOMATIC)
    # ==============================
    address_locks = [asyncio.Lock() for _ in range(64)]

    def prime_credentials(uid):
        """The Prime Pay key for this user, or ``None`` when USDT is not offered.

        Only the pieces needed to **show an address and verify a deposit** are
        required.  The webhook secret is optional: without it a deposit is
        credited by ✅ Check Payment and the background poll instead of a push.
        (The old check also demanded ``PORT`` and a webhook secret, so a bot
        running as a worker — or an owner who never created a webhook — saw
        “USDT deposits are currently unavailable” on a perfectly valid key.)
        """
        settings = get_settings(settings_col)
        if (prime_addresses is None
                or not settings.get("crypto_enabled", True)
                or not settings.get("usdt_enabled", True)):
            return None
        user = users_col.find_one({"_id": uid}) or {}
        if not user.get("recharge_terms_accepted"):
            return None
        key, _ = gateway_settings.resolve("prime_pay_api_key", settings_col)
        return key or None

    def prime_blockers(uid) -> list:
        """Owner-facing list of what is still missing for static-crypto USDT."""
        reasons = []
        if prime_addresses is None:
            reasons.append("address collection not wired")
        settings = get_settings(settings_col)
        if not settings.get("crypto_enabled", True):
            reasons.append("Crypto menu OFF in Payment Settings")
        if not settings.get("usdt_enabled", True):
            reasons.append("USDT auto OFF in Payment Settings")
        key, _ = gateway_settings.resolve("prime_pay_api_key", settings_col)
        if not key:
            reasons.append("Prime Pay API key not set")
        user = users_col.find_one({"_id": uid}) or {}
        if not user.get("recharge_terms_accepted"):
            reasons.append("recharge terms not accepted by this user yet")
        return reasons

    def prime_auto_credit() -> bool:
        """True when the wallet can push deposits to us (webhook secret saved)."""
        secret, _ = gateway_settings.resolve("prime_pay_webhook_secret", settings_col)
        return bool(secret)

    @dp.callback_query(F.data == "recharge_usdt")
    async def recharge_usdt(cq: CallbackQuery, state: FSMContext):
        if cq.message.chat.type != "private" or not await asyncio.to_thread(prime_credentials, cq.from_user.id):
            hint = ""
            if is_admin(cq.from_user.id):
                missing = await asyncio.to_thread(prime_blockers, cq.from_user.id)
                if missing:
                    hint = "\n\nOwner: " + ", ".join(missing)
            await cq.answer("USDT deposits are currently unavailable." + hint[:180],
                            show_alert=True)
            return
        await state.clear()
        kb = InlineKeyboardBuilder()
        for route, label in prime_pay.LABELS.items():
            kb.button(text=label, callback_data=f"prime_usdt:{route}")
        kb.button(text="⬅️ Back", callback_data="recharge_crypto")
        kb.adjust(1)
        await cq.answer()
        await cq.message.edit_text(
            "<b>USDT — Automatic Deposit</b>\nChoose BEP20 or Polygon. Your personal "
            "deposit address is generated on your first network selection and has no expiry.",
            parse_mode="HTML", reply_markup=kb.as_markup(),
        )

    @dp.callback_query(F.data.startswith("prime_usdt:"))
    async def prime_usdt_selected(cq: CallbackQuery, state: FSMContext):
        uid = cq.from_user.id
        route = cq.data.split(":", 1)[1]
        if route not in prime_pay.LABELS or cq.message.chat.type != "private":
            await cq.answer("Network unavailable.", show_alert=True)
            return
        key = await asyncio.to_thread(prime_credentials, uid)
        if not key:
            await cq.answer("USDT deposits are currently unavailable.", show_alert=True)
            return
        await cq.answer()
        await state.clear()
        try:
            async with address_locks[uid % len(address_locks)]:
                deposit = await asyncio.to_thread(prime_pay.provision, prime_addresses, uid, key)
        except Exception:
            logger.warning("Prime Pay address provisioning failed")
            await cq.message.answer("Deposit address unavailable. Please try again later.")
            return
        if route not in deposit["networks"]:
            await cq.message.answer("This network is not available for USDT deposits right now. Please choose another network.")
            return
        label = prime_pay.LABELS[route]
        address = deposit["address"]
        kb = InlineKeyboardBuilder()
        kb.button(text="Open Deposit Page / QR", url=deposit["deposit_url"])
        kb.button(text="✅ Check Payment", callback_data="prime_check")
        kb.button(text="Copy Deposit Address", copy_text=CopyTextButton(text=address))
        kb.button(text="⬅️ Change Network", callback_data="recharge_usdt")
        kb.adjust(1)
        auto = await asyncio.to_thread(prime_auto_credit)
        credit_step = (
            "3. Your balance is credited automatically after confirmation — no TXID "
            "and no invoice is needed. If nothing arrives within 10 minutes, tap "
            "✅ Check Payment.\n\n"
            if auto else
            "3. After sending, tap ✅ Check Payment — this bot then fetches the "
            "deposit straight from Prime Pay. (Automatic webhook credit is not "
            "configured, so the balance is not pushed by itself.)\n\n"
        )
        await cq.message.answer(
            f"<b>USDT Deposit — {label}</b>\n\n"
            f"Your permanent address: <code>{escape(address)}</code>\n"
            f"Minimum: <b>{escape(deposit['minimum'])} USDT</b> · 1 USDT = ₹{USDT_TO_INR}\n\n"
            f"1. In your wallet, choose <b>USDT</b> and <b>{label}</b> only.\n"
            "2. Copy your address or scan the QR for that exact coin and network. "
            "Do not send other coins or use other networks.\n"
            + credit_step +
            "Below-minimum transfers wait until deposits of the same coin on the same network reach the minimum.",
            parse_mode="HTML", reply_markup=kb.as_markup(),
        )

    @dp.callback_query(F.data == "prime_check")
    async def prime_check(cq: CallbackQuery):
        if prime_addresses is None or cq.message.chat.type != "private":
            return await cq.answer("Payment check unavailable.", show_alert=True)
        uid = cq.from_user.id
        key, _ = await asyncio.to_thread(gateway_settings.resolve, "prime_pay_api_key", settings_col)
        if not key:
            return await cq.answer("Payment check unavailable. Please contact Support.", show_alert=True)
        await cq.answer("Checking your deposits…")
        try:
            credits, already_received = await asyncio.to_thread(
                prime_pay.check_deposits, prime_addresses.database, uid, key,
            )
        except prime_pay.CheckUnavailable:
            return await cq.message.answer("Open your USDT deposit address first, or wait 30 seconds between checks.")
        except Exception:
            logger.warning("Prime Pay manual payment check failed")
            return await cq.message.answer("Could not complete the check. Check your Deposit History or try again shortly.")
        if not credits:
            return await cq.message.answer("No new deposit found. Your previous deposit is already credited."
                                           if already_received else "No new deposit found. Try again later.")
        total = sum(tx["amount"] for tx, _ in credits)
        await cq.message.answer(f"✅ <b>USDT Deposit Credited</b>\n"
                                f"Added: ₹{total:,.2f} across {len(credits)} deposit(s).\n"
                                "See Deposit History for details.", parse_mode="HTML")

    @dp.callback_query(F.data.startswith("usdt_network:"))
    async def legacy_usdt_network(cq: CallbackQuery):
        await cq.answer("This address screen has moved. Reopen USDT from the deposit menu.", show_alert=True)

    @dp.callback_query(F.data.startswith("usdt_paid:"))
    async def usdt_paid(cq: CallbackQuery, state: FSMContext):
        token = cq.data.split(":", 1)[1]
        network = _resolve_network(settings_col, token)
        if not network or network not in get_usdt_networks(settings_col):
            await cq.answer("This network is no longer available.", show_alert=True)
            return
        msg = await cq.message.answer(
            "<h2>🧾 Submit USDT Transaction ID (TXID)</h2>"
            f"<blockquote>🌐 <b>Network:</b> <code>{escape(network)}</code><br>"
            "Paste the blockchain <b>TXID / Hash</b> from your wallet below for instant automated verification:</blockquote>",
            parse_mode="HTML",
            reply_markup=_cancel_kb("recharge_usdt").as_markup(),
        )
        await state.update_data(last_msg=msg.message_id, usdt_network=network)
        await state.set_state(RechargeState.cwallet_usdt_txid)
        await cq.answer()

    @dp.message(StateFilter(RechargeState.cwallet_usdt_txid))
    async def cwallet_usdt_txid_entered(message: Message, state: FSMContext):
        data = await state.get_data()
        txid = message.text.strip() if message.text else ""
        await _delete_message(message)
        await _delete_saved_prompt(message.chat.id, data)
        await state.clear()

        if not txid or len(txid) > 256 or any(ch.isspace() for ch in txid):
            await message.answer(
                "❌ <b>Invalid Transaction ID.</b> Please send the complete TXID without spaces.",
                parse_mode="HTML",
                reply_markup=_cancel_kb("recharge_usdt").as_markup(),
            )
            return

        normalized_txid = txid.casefold()
        # Check both the current schema and names used by possible earlier
        # integrations before making another provider request.
        existing = txns_col.find_one({
            "method": "cwallet_usdt",
            "transaction_id_normalized": normalized_txid,
        })
        if not existing:
            existing = txns_col.find_one({"claimed_txid": normalized_txid})
        if not existing:
            # Also catch records made by a deployment that stored the TXID
            # without the normalized helper field.
            existing = txns_col.find_one({"transaction_id": txid})
        if existing:
            await message.answer(
                "⚠️ <b>This transaction has already been claimed.</b>\n"
                "The same TXID cannot be used twice.",
                parse_mode="HTML",
                reply_markup=_cancel_kb("recharge_usdt").as_markup(),
            )
            return

        wait_msg = await message.answer("⌛ <i>Verifying USDT payment…</i>", parse_mode="HTML")
        api_res = verify_cwallet_payment(txid, expected_currency="USDT")

        if api_res.get("received") is not True or api_res.get("success") is False:
            status_code = api_res.get("status_code") or 200
            if status_code == 401:
                result_text = "❌ <b>Verification configuration error.</b> Please contact Support."
            elif status_code >= 500:
                result_text = "⚠️ <b>Verification service is temporarily unavailable.</b> Try again shortly."
            else:
                result_text = (
                    "⏳ <b>Payment not found yet.</b>\n"
                    "Check the TXID and wait for the payment confirmation email to arrive, then try again."
                )
            await wait_msg.edit_text(
                result_text,
                parse_mode="HTML",
                reply_markup=_cancel_kb("recharge_usdt").as_markup(),
            )
            return

        matched_id = str(api_res.get("transaction_id") or txid).strip()
        if matched_id.casefold() != normalized_txid:
            await wait_msg.edit_text(
                "❌ The returned transaction ID did not match the TXID you sent. No credit was added.",
                parse_mode="HTML",
                reply_markup=_cancel_kb("recharge_usdt").as_markup(),
            )
            return

        currency = str(api_res.get("currency") or "").upper()
        amount_usdt = _parse_positive_amount(api_res.get("amount"))
        if currency != "USDT" or amount_usdt is None or amount_usdt < MIN_USDT:
            await wait_msg.edit_text(
                "❌ The payment was found, but it is not a valid USDT amount for this deposit.",
                parse_mode="HTML",
                reply_markup=_cancel_kb("recharge_usdt").as_markup(),
            )
            return

        amount_inr = round(amount_usdt * USDT_TO_INR, 2)
        now = datetime.datetime.utcnow()
        claim_id = "cwallet_usdt_" + hashlib.sha256(normalized_txid.encode()).hexdigest()
        claim = {
            "_id": claim_id,
            "user_id": message.from_user.id,
            "method": "cwallet_usdt",
            "network": data.get("usdt_network"),
            "transaction_id": txid,
            "transaction_id_normalized": normalized_txid,
            "claimed_txid": normalized_txid,
            "amount_usdt": amount_usdt,
            # Wallet balance is INR in the existing bot, so retain the same
            # conversion used by the existing OxaPay and Binance flows.
            "amount": amount_inr,
            "amount_inr": amount_inr,
            "currency": "USDT",
            "status": "paid",
            "created_at": now,
            "settled_at": now,
            "cwallet_message": api_res.get("message"),
        }
        try:
            txns_col.insert_one(claim)
        except Exception:
            # A deterministic _id makes a concurrent/repeated submission safe.
            already_claimed = txns_col.find_one({"_id": claim_id}) or txns_col.find_one({
                "claimed_txid": normalized_txid
            })
            if already_claimed:
                await wait_msg.edit_text(
                    "⚠️ <b>This transaction has already been claimed.</b>",
                    parse_mode="HTML",
                    reply_markup=_cancel_kb("recharge_usdt").as_markup(),
                )
                return
            await wait_msg.edit_text(
                "❌ Could not save this transaction safely. Please try again.",
                reply_markup=_cancel_kb("recharge_usdt").as_markup(),
            )
            return

        network = escape(str(data.get("usdt_network") or "USDT"))
        new_balance = await _credit_deposit_and_referral_commission(
            message.from_user.id, amount_inr, f"USDT ({network})"
        )
        await wait_msg.edit_text(
            "<h2>✅ USDT Deposit Verified!</h2>"
            f"<blockquote>🌐 <b>Network:</b> <code>{network}</code><br>"
            f"💵 <b>Amount Received:</b> <code>{_fmt_amount(amount_usdt)} USDT</code><br>"
            f"💰 <b>INR Credited:</b> <code>₹{_fmt_amount(amount_inr, 2)}</code><br>"
            f"🏦 <b>Updated Balance:</b> <code>₹{_fmt_amount(new_balance, 2)}</code><br>"
            f"🧾 <b>TXID:</b> <tg-spoiler><code>{escape(txid)}</code></tg-spoiler></blockquote>",
            parse_mode="HTML",
            reply_markup=_cancel_kb().as_markup(),
        )
        _remember_user_profile(message.from_user.id, message.from_user)
        await _send_admin_message(
            "💵 <b>USDT Payment Received</b>\n\n"
            f"{_user_details_text(message.from_user.id, message.from_user)}\n"
            f"🌐 <b>Network:</b> <code>{network}</code>\n"
            f"💵 <b>Amount:</b> {_fmt_amount(amount_usdt)} USDT\n"
            f"💰 <b>Total (INR):</b> ₹{_fmt_amount(amount_inr, 2)}\n"
            f"🏦 <b>New Balance:</b> ₹{_fmt_amount(new_balance, 2)}\n"
            f"🧾 <b>TXID:</b> <code>{escape(txid)}</code>"
        )

    # ==============================
    # CWALLET (MANUAL)
    # ==============================
    @dp.callback_query(F.data == "recharge_cwallet_manual")
    async def recharge_cwallet_manual(cq: CallbackQuery, state: FSMContext):
        settings = get_settings(settings_col)
        if not settings.get("cwallet_manual_enabled", True):
            await cq.answer("⚠️ Manual Cwallet payment is currently unavailable.", show_alert=True)
            return

        cwallet_id = str(settings.get("cwallet_manual_id") or "47588130")
        await _delete_message(cq.message)
        kb = InlineKeyboardBuilder()
        kb.button(text="📋 Copy Cwallet ID", copy_text=CopyTextButton(text=cwallet_id))
        kb.button(text="⬅️ Back to Deposit Menu", callback_data="recharge")
        kb.adjust(1)
        msg = await cq.message.answer(
            "<h2>🧾 Cwallet ID Deposit (Manual)</h2>"
            f"<blockquote>🆔 <b>Cwallet ID:</b> <code>{escape(cwallet_id)}</code><br>"
            f"💱 <b>Rate:</b> <code>1 USDT = ₹{USDT_TO_INR}</code> · <b>Min:</b> <code>{MIN_USDT} USDT</code></blockquote>"
            "<blockquote>⚡ <b>How to Pay</b><br>"
            "1. Send USDT internally to the Cwallet ID above.<br>"
            "2. Reply below with the exact <b>USDT amount</b> you sent.<br>"
            "3. Upload your payment screenshot in the next step for admin approval.</blockquote>"
            f"<p>✍️ <i>Enter the USDT amount sent (minimum {MIN_USDT} USDT):</i></p>",
            parse_mode="HTML",
            reply_markup=kb.as_markup(),
        )
        await state.update_data(last_msg=msg.message_id)
        await state.set_state(RechargeState.cwallet_manual_amount)
        await cq.answer()

    @dp.message(StateFilter(RechargeState.cwallet_manual_amount))
    async def cwallet_manual_amount_entered(message: Message, state: FSMContext):
        data = await state.get_data()
        await _delete_message(message)
        await _delete_saved_prompt(message.chat.id, data)
        amount_usdt = _parse_positive_amount(message.text)
        if amount_usdt is None or amount_usdt < MIN_USDT:
            msg = await message.answer(
                f"<h2>❌ Invalid Amount</h2><blockquote>Please enter at least <b>{MIN_USDT} USDT</b>.</blockquote>",
                parse_mode="HTML",
                reply_markup=_cancel_kb("recharge_cwallet_manual").as_markup(),
            )
            await state.update_data(last_msg=msg.message_id)
            return

        settings = get_settings(settings_col)
        cwallet_id = str(settings.get("cwallet_manual_id") or "47588130")
        msg = await message.answer(
            "<h2>📸 Upload Cwallet Payment Screenshot</h2>"
            f"<blockquote>🆔 <b>Cwallet ID:</b> <code>{escape(cwallet_id)}</code><br>"
            f"💵 <b>Amount Declared:</b> <code>{_fmt_amount(amount_usdt)} USDT</code></blockquote>"
            "<blockquote>📤 Upload a clear screenshot showing the completed Cwallet transfer. "
            "An administrator will verify and credit your wallet shortly.</blockquote>",
            parse_mode="HTML",
            reply_markup=_cancel_kb("recharge_cwallet_manual").as_markup(),
        )
        await state.update_data(last_msg=msg.message_id, manual_amount_usdt=amount_usdt)
        await state.set_state(RechargeState.cwallet_manual_proof)

    @dp.message(StateFilter(RechargeState.cwallet_manual_proof))
    async def cwallet_manual_proof_received(message: Message, state: FSMContext):
        data = await state.get_data()
        file_id = None
        if getattr(message, "photo", None):
            file_id = message.photo[-1].file_id
        elif getattr(message, "document", None) and str(
            getattr(message.document, "mime_type", "")
        ).startswith("image/"):
            file_id = message.document.file_id

        if not file_id:
            await _delete_message(message)
            msg = await message.answer(
                "❌ Please send the screenshot as an image/photo.",
                reply_markup=_cancel_kb("recharge_cwallet_manual").as_markup(),
            )
            await state.update_data(last_msg=msg.message_id)
            return

        await _delete_message(message)
        await _delete_saved_prompt(message.chat.id, data)
        amount_usdt = _parse_positive_amount(data.get("manual_amount_usdt"))
        if amount_usdt is None:
            await state.clear()
            await message.answer(
                "❌ The amount session expired. Please start again.",
                reply_markup=_cancel_kb("recharge").as_markup(),
            )
            return

        amount_inr = round(amount_usdt * USDT_TO_INR, 2)
        request_id = f"cwm_{message.from_user.id}_{int(datetime.datetime.now().timestamp())}_{secrets.token_hex(3)}"
        settings = get_settings(settings_col)
        cwallet_id = str(settings.get("cwallet_manual_id") or "47588130")
        now = datetime.datetime.utcnow()
        tx = {
            "_id": request_id,
            "user_id": message.from_user.id,
            "method": "cwallet_manual",
            "cwallet_id": cwallet_id,
            "amount_usdt": amount_usdt,
            "amount": amount_inr,
            "amount_inr": amount_inr,
            "currency": "USDT",
            "proof_file_id": file_id,
            "status": "pending",
            "created_at": now,
        }
        txns_col.insert_one(tx)

        user_id = message.from_user.id
        current_balance = get_balance(user_id)
        _remember_user_profile(user_id, message.from_user)
        admin_kb = InlineKeyboardBuilder()
        admin_kb.button(text="✅ Accept", callback_data=f"cwm_approve:{request_id}")
        admin_kb.button(text="❌ Reject", callback_data=f"cwm_reject:{request_id}")
        admin_kb.adjust(2)
        admin_caption = (
            "🧾 <b>Cwallet (Manual) — Review Required</b>\n\n"
            f"{_user_details_text(user_id, message.from_user)}\n"
            f"🧾 <b>Method:</b> Cwallet (Manual)\n"
            f"💵 <b>Amount:</b> {_fmt_amount(amount_usdt)} USDT\n"
            f"💰 <b>Total (INR):</b> ₹{_fmt_amount(amount_inr, 2)}\n"
            f"🏦 <b>Current Balance:</b> ₹{_fmt_amount(current_balance, 2)}\n"
            f"🆔 <b>Cwallet ID:</b> <code>{escape(cwallet_id)}</code>\n"
            f"🔖 <b>Request ID:</b> <code>{escape(request_id)}</code>\n"
            f"🕐 <b>Submitted:</b> <code>{_fmt_dt(now)}</code>\n\n"
            "<i>Check the screenshot, then choose Accept or Reject.</i>"
        )
        sent_to_admin = False
        for admin_id in ADMIN_IDS:
            try:
                await bot.send_photo(
                    admin_id,
                    file_id,
                    caption=admin_caption,
                    parse_mode="HTML",
                    reply_markup=admin_kb.as_markup(),
                )
                sent_to_admin = True
            except Exception as exc:
                print(f"Error sending manual proof to admin {admin_id}: {exc}")
                try:
                    await bot.send_message(
                        admin_id,
                        admin_caption + "\n\n⚠️ Screenshot could not be forwarded automatically.",
                        parse_mode="HTML",
                        reply_markup=admin_kb.as_markup(),
                    )
                    sent_to_admin = True
                except Exception:
                    pass

        await message.answer(
            "<h2>⏳ Cwallet Payment Proof Submitted</h2>"
            f"<blockquote>💵 <b>Amount Declared:</b> <code>{_fmt_amount(amount_usdt)} USDT</code><br>"
            f"🔖 <b>Request ID:</b> <tg-spoiler><code>{escape(request_id)}</code></tg-spoiler></blockquote>"
            + (
                "<blockquote>✅ <b>Under Review:</b> An administrator will verify your screenshot and credit your wallet shortly.</blockquote>"
                if sent_to_admin
                else "<blockquote>⚠️ Your request is saved, but admin notification failed. Please contact Support.</blockquote>"
            ),
            parse_mode="HTML",
            reply_markup=_cancel_kb().as_markup(),
        )
        await state.clear()

    async def _edit_manual_review_message(message: Message, text: str):
        try:
            if getattr(message, "photo", None) or getattr(message, "document", None):
                await message.edit_caption(caption=text, parse_mode="HTML", reply_markup=None)
            else:
                await message.edit_text(text, parse_mode="HTML", reply_markup=None)
        except Exception:
            pass

    async def _manual_action(cq: CallbackQuery, approve: bool):
        if not is_admin(cq.from_user.id):
            await cq.answer("Not authorized.", show_alert=True)
            return
        request_id = cq.data.split(":", 1)[1]
        tx = txns_col.find_one({"_id": request_id, "method": "cwallet_manual"})
        if not tx:
            await cq.answer("Manual request not found.", show_alert=True)
            return
        if tx.get("status") != "pending":
            await cq.answer(f"Already {tx.get('status', 'processed')}.", show_alert=True)
            return

        now = datetime.datetime.utcnow()
        if approve:
            result = txns_col.update_one(
                {"_id": request_id, "method": "cwallet_manual", "status": "pending"},
                {
                    "$set": {
                        "status": "paid",
                        "review_status": "approved",
                        "reviewed_by": cq.from_user.id,
                        "reviewed_at": now,
                        "settled_at": now,
                    }
                },
            )
            if getattr(result, "modified_count", 1) == 0:
                await cq.answer("This request was already processed.", show_alert=True)
                return

            amount_inr = float(tx.get("amount_inr") or tx.get("amount") or 0)
            new_balance = await _credit_deposit_and_referral_commission(
                tx["user_id"], amount_inr, "Cwallet Manual"
            )
            try:
                await bot.send_message(
                    tx["user_id"],
                    "<h2>✅ Manual Payment Approved</h2>"
                    f"<blockquote>💵 <b>Amount:</b> <code>{_fmt_amount(tx.get('amount_usdt'))} USDT</code>\n"
                    f"💰 <b>Wallet Credit:</b> <code>₹{_fmt_amount(amount_inr, 2)}</code>\n"
                    f"🏦 <b>New Balance:</b> <code>₹{_fmt_amount(new_balance, 2)}</code>\n"
                    f"🔖 <b>Request ID:</b> <code>{escape(request_id)}</code></blockquote>",
                    parse_mode="HTML",
                    reply_markup=_cancel_kb().as_markup(),
                )
            except Exception:
                pass
            admin_text = (
                "✅ <b>Cwallet (Manual) Accepted</b>\n\n"
                f"{_user_details_text(tx['user_id'])}\n"
                f"💵 <b>Amount:</b> {_fmt_amount(tx.get('amount_usdt'))} USDT\n"
                f"💰 <b>Total Credited:</b> ₹{_fmt_amount(amount_inr, 2)}\n"
                f"🏦 <b>New Balance:</b> ₹{_fmt_amount(new_balance, 2)}\n"
                f"🔖 <b>Request ID:</b> <code>{escape(request_id)}</code>\n"
                f"👮 <b>Reviewed by:</b> <code>{cq.from_user.id}</code>"
            )
            await _edit_manual_review_message(cq.message, admin_text)
            await cq.answer("✅ Accepted and credited")
        else:
            result = txns_col.update_one(
                {"_id": request_id, "method": "cwallet_manual", "status": "pending"},
                {
                    "$set": {
                        "status": "rejected",
                        "review_status": "rejected",
                        "reviewed_by": cq.from_user.id,
                        "reviewed_at": now,
                    }
                },
            )
            if getattr(result, "modified_count", 1) == 0:
                await cq.answer("This request was already processed.", show_alert=True)
                return

            try:
                await bot.send_message(
                    tx["user_id"],
                    "<h2>❌ Manual Payment Rejected</h2>"
                    "<blockquote>No balance was added. Please check that the screenshot is clear and the payment was sent to the correct Cwallet ID, then contact Support.</blockquote>",
                    parse_mode="HTML",
                    reply_markup=_cancel_kb().as_markup(),
                )
            except Exception:
                pass
            admin_text = (
                "❌ <b>Cwallet (Manual) Rejected</b>\n\n"
                f"{_user_details_text(tx['user_id'])}\n"
                f"💵 <b>Amount:</b> {_fmt_amount(tx.get('amount_usdt'))} USDT\n"
                f"💰 <b>INR Value:</b> ₹{_fmt_amount(tx.get('amount_inr') or tx.get('amount') or 0, 2)}\n"
                f"🔖 <b>Request ID:</b> <code>{escape(request_id)}</code>\n"
                f"👮 <b>Reviewed by:</b> <code>{cq.from_user.id}</code>"
            )
            await _edit_manual_review_message(cq.message, admin_text)
            await cq.answer("❌ Rejected")

    async def _manual_upi_action(cq: CallbackQuery, approve: bool):
        if not is_admin(cq.from_user.id):
            await cq.answer("Not authorized.", show_alert=True)
            return
        request_id = cq.data.split(":", 1)[1]
        tx = txns_col.find_one({"_id": request_id, "method": "upi_manual"})
        if not tx:
            await cq.answer("Manual UPI request not found.", show_alert=True)
            return
        if tx.get("status") != "pending":
            await cq.answer(f"Already {tx.get('status', 'processed')}.", show_alert=True)
            return
        if not tx.get("proof_file_id"):
            await cq.answer("Screenshot proof is missing.", show_alert=True)
            return

        amount = _parse_positive_amount(tx.get("amount_inr") or tx.get("amount"))
        if amount is None:
            await cq.answer("Invalid request amount. Please contact Support.", show_alert=True)
            return

        now = datetime.datetime.utcnow()
        if approve:
            result = txns_col.update_one(
                {"_id": request_id, "method": "upi_manual", "status": "pending"},
                {"$set": {
                    "status": "paid",
                    "review_status": "approved",
                    "reviewed_by": cq.from_user.id,
                    "reviewed_at": now,
                    "settled_at": now,
                }},
            )
            if getattr(result, "modified_count", 1) == 0:
                await cq.answer("This request was already processed.", show_alert=True)
                return

            new_balance = await _credit_deposit_and_referral_commission(
                tx["user_id"], amount, "Manual UPI"
            )
            try:
                await bot.send_message(
                    tx["user_id"],
                    "<h2>✅ Manual UPI Payment Approved</h2>"
                    f"<blockquote>💰 <b>Amount Added:</b> <code>₹{_fmt_amount(amount, 2)}</code>\n"
                    f"🏦 <b>New Balance:</b> <code>₹{_fmt_amount(new_balance, 2)}</code>\n"
                    f"🔖 <b>Request ID:</b> <code>{escape(request_id)}</code></blockquote>",
                    parse_mode="HTML",
                    reply_markup=_cancel_kb().as_markup(),
                )
            except Exception:
                pass
            admin_text = (
                "✅ <b>Manual UPI Payment Accepted</b>\n\n"
                f"{_user_details_text(tx['user_id'])}\n"
                f"💰 <b>Amount credited:</b> ₹{_fmt_amount(amount, 2)}\n"
                f"🏦 <b>New balance:</b> ₹{_fmt_amount(new_balance, 2)}\n"
                f"🔖 <b>Request ID:</b> <code>{escape(request_id)}</code>\n"
                f"👮 <b>Reviewed by:</b> <code>{cq.from_user.id}</code>"
            )
            await _edit_manual_review_message(cq.message, admin_text)
            await cq.answer("✅ Accepted and credited")
        else:
            result = txns_col.update_one(
                {"_id": request_id, "method": "upi_manual", "status": "pending"},
                {"$set": {
                    "status": "rejected",
                    "review_status": "rejected",
                    "reviewed_by": cq.from_user.id,
                    "reviewed_at": now,
                }},
            )
            if getattr(result, "modified_count", 1) == 0:
                await cq.answer("This request was already processed.", show_alert=True)
                return
            try:
                await bot.send_message(
                    tx["user_id"],
                    "❌ <b>Manual UPI Payment Rejected</b>\n\n"
                    "No balance was added. Please contact Support if you believe this was a mistake.",
                    parse_mode="HTML",
                    reply_markup=_cancel_kb().as_markup(),
                )
            except Exception:
                pass
            admin_text = (
                "❌ <b>Manual UPI Payment Rejected</b>\n\n"
                f"{_user_details_text(tx['user_id'])}\n"
                f"💰 <b>Amount requested:</b> ₹{_fmt_amount(amount, 2)}\n"
                f"🔖 <b>Request ID:</b> <code>{escape(request_id)}</code>\n"
                f"👮 <b>Reviewed by:</b> <code>{cq.from_user.id}</code>"
            )
            await _edit_manual_review_message(cq.message, admin_text)
            await cq.answer("❌ Rejected")

    @dp.callback_query(F.data.startswith("manual_upi_approve:"))
    async def manual_upi_approve(cq: CallbackQuery):
        await _manual_upi_action(cq, approve=True)

    @dp.callback_query(F.data.startswith("manual_upi_reject:"))
    async def manual_upi_reject(cq: CallbackQuery):
        await _manual_upi_action(cq, approve=False)

    @dp.callback_query(F.data.startswith("cwm_approve:"))
    async def cwallet_manual_approve(cq: CallbackQuery):
        await _manual_action(cq, approve=True)

    @dp.callback_query(F.data.startswith("cwm_reject:"))
    async def cwallet_manual_reject(cq: CallbackQuery):
        await _manual_action(cq, approve=False)

    # ==============================
    # RECHARGE HISTORY
    # ==============================
    @dp.callback_query(F.data == "recharge_history")
    async def recharge_history(cq: CallbackQuery, state: FSMContext):
        user_id = cq.from_user.id
        gateway_txns = list(
            txns_col.find({"user_id": user_id, "status": "paid"})
            .sort("settled_at", -1)
            .limit(HISTORY_LIMIT)
        )
        crypto_txns = list(
            crypto_col.find({"user_id": user_id, "status": "paid"})
            .sort("settled_at", -1)
            .limit(HISTORY_LIMIT)
        )

        method_labels = {
            "upi": "UPI",
            "upi_manual": "UPI (MANUAL)",
            "fampay": "FAMPAY",
            "binance": "BINANCE PAY",
            "cwallet_usdt": "USDT",
            "prime_pay": "USDT (AUTO)",
            "cwallet_manual": "CWALLET MANUAL",
            "oxapay": "ALL COINS",
        }
        combined = []
        for tx in gateway_txns:
            method = tx.get("method", "unknown")
            combined.append({
                "method": method_labels.get(method, str(method).upper()),
                "amount": tx.get("amount_inr") or tx.get("amount") or 0,
                "date": tx.get("settled_at") or tx.get("created_at"),
            })
        for tx in crypto_txns:
            combined.append({
                "method": method_labels.get(tx.get("method"), "ALL COINS"),
                "amount": tx.get("amount_inr") or 0,
                "date": tx.get("settled_at") or tx.get("created_at"),
            })

        india_tz = datetime.timezone(datetime.timedelta(hours=5, minutes=30))
        utc_tz = datetime.timezone.utc

        def history_sort_timestamp(value):
            if not isinstance(value, datetime.datetime):
                return float("-inf")
            if value.tzinfo is None:
                value = value.replace(tzinfo=utc_tz)
            try:
                return value.timestamp()
            except (OverflowError, OSError, ValueError):
                return float("-inf")

        def history_date_parts(value):
            if isinstance(value, datetime.datetime):
                if value.tzinfo is None:
                    value = value.replace(tzinfo=utc_tz)
                local_value = value.astimezone(india_tz)
                return local_value.strftime("%d %b %Y"), local_value.strftime("%I:%M %p IST")
            if value:
                return str(value), "Not available"
            return "Not available", "Not available"

        combined.sort(key=lambda item: history_sort_timestamp(item.get("date")), reverse=True)
        combined = combined[:HISTORY_LIMIT]
        if not combined:
            text = (
                "<h2>📜 Wallet Deposit History</h2>"
                "<blockquote>📭 No completed deposits found on your account yet.</blockquote>"
            )
        else:
            blocks = []
            total_shown = 0.0
            for tx in combined:
                date_str, time_str = history_date_parts(tx.get("date"))
                try:
                    amount = float(tx.get("amount") or 0)
                except (TypeError, ValueError, OverflowError):
                    amount = 0.0
                if not math.isfinite(amount):
                    amount = 0.0
                total_shown += amount
                blocks.append(
                    "<blockquote>"
                    f"💳 <b>Payment Method:</b> {escape(str(tx['method']))}<br>"
                    f"💰 <b>Amount:</b> <code>₹{_fmt_amount(amount, 2)}</code><br>"
                    f"📅 <b>Date:</b> <code>{escape(date_str)}</code><br>"
                    f"🕒 <b>Time:</b> <code>{escape(time_str)}</code>"
                    "</blockquote>"
                )
            text = (
                f"<h2>📜 Wallet Deposit History <i>· Latest {len(combined)}</i></h2>"
                + "".join(blocks)
                + "<blockquote>"
                f"💰 <b>Recent total:</b> <code>₹{_fmt_amount(total_shown, 2)}</code>"
                "</blockquote>"
            )

        await state.clear()
        kb = _back_kb("recharge", text="⬅️ Back to Deposit Menu")
        try:
            await cq.message.edit_text(text, parse_mode="HTML", reply_markup=kb.as_markup())
        except Exception:
            await cq.message.answer(text, parse_mode="HTML", reply_markup=kb.as_markup())
        await cq.answer()

    # ==============================
    # SHARED CREDIT HELPER (UPI / FAMPAY)
    # ==============================
    async def _credit_and_notify(
        event: CallbackQuery | Message,
        tx: dict,
        method_label: str,
        sender: str | None = None,
        extra_set: dict | None = None,
    ) -> bool:
        now = datetime.datetime.utcnow()
        update_fields = {"status": "paid", "settled_at": now}
        if extra_set:
            update_fields.update(extra_set)

        try:
            result = txns_col.update_one(
                {"_id": tx["_id"], "status": "pending"},
                {"$set": update_fields},
            )
        except Exception as exc:
            duplicate = None
            for field in ("claimed_txn_normalized", "claimed_utr_normalized"):
                value = (extra_set or {}).get(field)
                if value:
                    try:
                        candidate = txns_col.find_one({field: value})
                    except Exception:
                        candidate = None
                    if candidate and candidate.get("_id") != tx["_id"]:
                        duplicate = candidate
                        break
            if duplicate:
                error_text = "⚠️ This FamPay payment has already been claimed. No balance was added."
            else:
                print(f"[payment_credit] failed to save {method_label} payment: {exc}")
                error_text = (
                    "❌ Verification completed, but the payment could not be saved safely. "
                    "Please contact Support and do not submit this payment again."
                )
            if isinstance(event, CallbackQuery):
                await event.answer(error_text, show_alert=True)
            else:
                await event.answer(error_text, reply_markup=_cancel_kb().as_markup())
            return False

        if getattr(result, "modified_count", 1) == 0:
            if isinstance(event, CallbackQuery):
                await event.answer("✅ Already credited!", show_alert=True)
            else:
                await event.answer("✅ This payment has already been credited.")
            return False

        if extra_set:
            tx.update(extra_set)
        new_balance = await _credit_deposit_and_referral_commission(
            tx["user_id"], float(tx["amount"]), method_label
        )
        from_user = event.from_user
        _remember_user_profile(tx["user_id"], from_user)
        source_message = event.message if isinstance(event, CallbackQuery) else event
        await _delete_message(source_message)

        if method_label == "FamPay":
            payment_reference = (
                tx.get("utr") or tx.get("transaction_id") or tx.get("claimed_txn")
            )
            reference_line = (
                f"🧾 Reference: <code>{escape(str(payment_reference))}</code>\n"
                if payment_reference else ""
            )
            order_line = reference_line
            admin_reference_line = (
                f"🧾 <b>UTR / Transaction ID:</b> "
                f"<code>{escape(str(payment_reference))}</code>\n"
                if payment_reference else ""
            )
        else:
            order_line = f"🆔 Order ID: <code>{escape(str(tx['_id']))}</code>\n"
            admin_reference_line = f"🆔 <b>Order ID:</b> <code>{escape(str(tx['_id']))}</code>\n"

        await bot.send_message(
            tx["user_id"],
            "<h2>✅ Deposit Verified &amp; Credited!</h2>"
            f"<blockquote>💳 <b>Gateway:</b> <code>{escape(method_label)}</code><br>"
            f"💰 <b>Amount Added:</b> <code>₹{_fmt_amount(tx['amount'], 2)}</code><br>"
            f"🏦 <b>Updated Balance:</b> <code>₹{_fmt_amount(new_balance, 2)}</code><br>"
            f"{order_line}</blockquote>",
            parse_mode="HTML",
            reply_markup=_cancel_kb().as_markup(),
        )
        admin_text = (
            f"💳 <b>{escape(method_label)} Payment Received</b>\n\n"
            f"{_user_details_text(tx['user_id'], from_user)}\n"
            f"💰 <b>Total (INR):</b> ₹{_fmt_amount(tx['amount'], 2)}\n"
            f"🏦 <b>New Balance:</b> ₹{_fmt_amount(new_balance, 2)}\n"
            f"{admin_reference_line}"
        )
        if sender:
            admin_text += f"🧾 <b>Sender:</b> {escape(str(sender))}\n"
        await _send_admin_message(admin_text)
        if isinstance(event, CallbackQuery):
            await event.answer("✅ Payment verified")
        return True

    # ==============================
    # ADMIN: PAYMENT SETTINGS PANEL
    # ==============================
    def _settings_kb(settings: dict) -> InlineKeyboardBuilder:
        kb = InlineKeyboardBuilder()
        gateway = settings.get("active_inr_gateway")
        fampay_masked, _fampay_src, fampay_set = fampay_settings.status(settings_col)
        upi_key_masked, _upi_src, _upi_set = gateway_settings.status("upi_api_key", settings_col)
        cw_key_masked, _cw_src, _cw_set = gateway_settings.status("cwallet_api_key", settings_col)
        bn_key_masked, _bn_src, bn_key_set = gateway_settings.status("binance_api_key", settings_col)
        bn_secret_masked, _bn_sec_src, bn_secret_set = gateway_settings.status("binance_secret", settings_col)
        kb.button(
            text=f"💳 INR: {'UPI ✅' if gateway == 'upi' else 'UPI'}",
            callback_data="pset_inr:upi",
        )
        kb.button(
            text=f"💳 INR: {'FamPay ✅' if gateway == 'fampay' else 'FamPay'}",
            callback_data="pset_inr:fampay",
        )
        kb.button(
            text="🚫 Disable INR ✅" if not gateway else "🚫 Disable INR",
            callback_data="pset_inr:off",
        )
        kb.button(
            text=f"🅱️ Binance: {'ON ✅' if settings.get('binance_enabled', True) else 'OFF ❌'}",
            callback_data="pset_toggle:binance",
        )
        kb.button(
            text=f"🪙 Crypto menu: {'ON ✅' if settings.get('crypto_enabled', True) else 'OFF ❌'}",
            callback_data="pset_toggle:crypto",
        )
        kb.button(
            text=f"💵 USDT auto: {'ON ✅' if settings.get('usdt_enabled', True) else 'OFF ❌'}",
            callback_data="pset_toggle:usdt",
        )
        kb.button(
            text=f"🧾 Cwallet manual: {'ON ✅' if settings.get('cwallet_manual_enabled', True) else 'OFF ❌'}",
            callback_data="pset_toggle:cwallet_manual",
        )
        kb.button(
            text=f"🏦 Manual UPI: {'ON ✅' if settings.get('manual_upi_enabled', False) else 'OFF ❌'}",
            callback_data="pset_toggle:manual_upi",
        )
        kb.button(text="⚙️ Legacy USDT Addresses", callback_data="pset_usdt_networks")
        kb.button(
            text=f"🆔 Manual Cwallet ID: {str(settings.get('cwallet_manual_id', '47588130'))[:20]}",
            callback_data="pset_manual_id",
        )
        kb.button(
            text=f"💳 Manual UPI ID: {str(settings.get('manual_upi_id') or 'Not set')[:20]}",
            callback_data="pset_manual_upi_id",
        )
        kb.button(
            text=f"👤 Manual UPI Name: {str(settings.get('manual_upi_name') or 'Not set')[:20]}",
            callback_data="pset_manual_upi_name",
        )
        kb.button(
            text="📷 Set/Replace Manual UPI QR",
            callback_data="pset_manual_upi_qr",
        )
        kb.button(
            text=f"🔑 FamPay API Key: {fampay_masked}",
            callback_data="pset_fampay_key",
        )
        if fampay_set:
            kb.button(text="🗑 Clear FamPay API Key", callback_data="pset_fampay_key_clear")
        kb.button(text=f"🔑 UPI API Key: {upi_key_masked}", callback_data="pset_upi_key")
        kb.button(text="🌐 Set UPI API URL", callback_data="pset_upi_url")
        kb.button(text=f"🔑 USDT Cwallet Key: {cw_key_masked}", callback_data="pset_cwallet_key")
        kb.button(text="🌐 Set Cwallet API URL", callback_data="pset_cwallet_url")
        kb.button(text=f"🔑 Binance API Key: {bn_key_masked}", callback_data="pset_binance_key")
        kb.button(text=f"🔐 Binance Secret: {bn_secret_masked}", callback_data="pset_binance_secret")
        if bn_key_set or bn_secret_set:
            kb.button(text="🗑 Clear Binance Keys", callback_data="pset_binance_clear")
        for field in ("prime_pay_api_key", "prime_pay_webhook_secret"):
            masked, _, _ = gateway_settings.status(field, settings_col)
            kb.button(text=f"{gateway_settings.FIELDS[field]}: {masked}", callback_data=f"pset:{field}")
        kb.button(text="⬅️ Admin Panel", callback_data="admin_refresh")
        kb.button(text="❌ Close", callback_data="pset_close")
        kb.adjust(2, 1, 2, 2, 1, 1, 1, 2, 1, 2, 1, 1, 2, 2, 1, 1, 1)
        return kb

    async def show_payment_settings(target, state: FSMContext | None = None, edit=False):
        if state:
            await state.clear()
        settings = get_settings(settings_col)
        manual_qr_status = "Set ✅" if settings.get("manual_upi_qr_file_id") else "Not set ❌"
        fampay_masked, fampay_source, fampay_set = fampay_settings.status(settings_col)
        upi_key_masked, upi_key_src, _upi_key_set = gateway_settings.status("upi_api_key", settings_col)
        upi_url_masked, _src, _ = gateway_settings.status("upi_api_url", settings_col)
        cw_key_masked, cw_key_src, _cw_key_set = gateway_settings.status("cwallet_api_key", settings_col)
        cw_url_masked, _src, _ = gateway_settings.status("cwallet_api_url", settings_col)
        bn_key_masked, bn_key_src, _bn_key_set = gateway_settings.status("binance_api_key", settings_col)
        bn_secret_masked, _src, _bn_secret_set = gateway_settings.status("binance_secret", settings_col)
        pp_key_masked, pp_key_src, pp_key_set = gateway_settings.status("prime_pay_api_key", settings_col)
        pp_secret_masked, _src, pp_secret_set = gateway_settings.status(
            "prime_pay_webhook_secret", settings_col)
        pp_hook = prime_pay.webhook_url() or "https://YOUR-HOST/webhooks/prime-pay"
        if pp_key_set and pp_secret_set:
            pp_mode = "auto (webhook) + poll + Check Payment"
        elif pp_key_set:
            pp_mode = "poll + Check Payment (no webhook secret)"
        else:
            pp_mode = "off — key missing"
        text = (
            "<h2>💳 Payment Gateway Control Center</h2>"
            "<blockquote>⚡ <b>Automated Gateways</b><br>"
            f"• <b>Active INR Gateway:</b> <code>{escape(str(settings.get('active_inr_gateway') or 'Disabled').upper())}</code><br>"
            f"• <b>Binance Pay:</b> <code>{'ON ✅' if settings.get('binance_enabled', True) else 'OFF ❌'}</code><br>"
            f"• <b>Crypto Menu (OxaPay):</b> <code>{'ON ✅' if settings.get('crypto_enabled', True) else 'OFF ❌'}</code><br>"
            f"• <b>USDT Auto (Prime Pay):</b> <code>{'ON ✅' if settings.get('usdt_enabled', True) else 'OFF ❌'}</code> (BEP20 / Polygon)</blockquote>"
            "<blockquote>🧾 <b>Manual Approval Gateways</b><br>"
            f"• <b>Cwallet Manual:</b> <code>{'ON ✅' if settings.get('cwallet_manual_enabled', True) else 'OFF ❌'}</code> (ID: <code>{escape(str(settings.get('cwallet_manual_id', '47588130')))}</code>)<br>"
            f"• <b>Manual UPI:</b> <code>{'ON ✅' if settings.get('manual_upi_enabled', False) else 'OFF ❌'}</code><br>"
            f"• <b>Manual UPI ID:</b> <code>{escape(str(settings.get('manual_upi_id') or 'Not set'))}</code><br>"
            f"• <b>Manual UPI Payee:</b> <code>{escape(str(settings.get('manual_upi_name') or 'Not set'))}</code><br>"
            f"• <b>Manual UPI QR:</b> <code>{manual_qr_status}</code></blockquote>"
            f"<blockquote>🔑 <b>FamPay Configuration</b><br>"
            f"• <b>API Key:</b> <code>{escape(fampay_masked)}</code> · "
            f"<code>{escape(fampay_source)}</code><br>"
            f"• <b>UPI ID:</b> <code>{escape(FAMPAY_UPI)}</code></blockquote>"
            f"<blockquote>🔐 <b>Gateway API Keys</b><br>"
            f"• <b>UPI Key:</b> <code>{escape(upi_key_masked)}</code> · <code>{escape(upi_key_src)}</code><br>"
            f"• <b>UPI URL:</b> <code>{escape(upi_url_masked)}</code><br>"
            f"• <b>Cwallet Key:</b> <code>{escape(cw_key_masked)}</code> · <code>{escape(cw_key_src)}</code><br>"
            f"• <b>Cwallet URL:</b> <code>{escape(cw_url_masked)}</code><br>"
            f"• <b>Binance Key:</b> <code>{escape(bn_key_masked)}</code> · <code>{escape(bn_key_src)}</code><br>"
            f"• <b>Binance Secret:</b> <code>{escape(bn_secret_masked)}</code></blockquote>"
            f"<blockquote>🪙 <b>Static Crypto (Prime Pay USDT)</b><br>"
            f"• <b>API key:</b> <code>{escape(pp_key_masked)}</code> · <code>{escape(pp_key_src)}</code><br>"
            f"• <b>Webhook secret:</b> <code>{escape(pp_secret_masked)}</code><br>"
            f"• <b>Webhook URL:</b> <code>{escape(pp_hook)}</code><br>"
            f"• <b>Credit mode:</b> <code>{escape(pp_mode)}</code></blockquote>"
            "<blockquote>💡 <i>Register the webhook URL above in your Prime Wallet account "
            "to get instant credit. Without it a deposit is still credited by the "
            "background check (every ~4 min) or by the buyer's ✅ Check Payment.</i></blockquote>"
            "<p>🎛️ <i>Tap any switch below to toggle gateways or configure deposit details:</i></p>"
        )
        kb = _settings_kb(settings)
        if edit:
            try:
                await target.edit_text(text, parse_mode="HTML", reply_markup=kb.as_markup())
            except Exception:
                await _delete_message(target)
                await target.answer(text, parse_mode="HTML", reply_markup=kb.as_markup())
        else:
            await target.answer(text, parse_mode="HTML", reply_markup=kb.as_markup())

    async def show_usdt_settings(target, state: FSMContext | None = None, edit=False):
        if state:
            await state.clear()
        configured = get_usdt_networks(settings_col)
        names = _known_networks(settings_col)
        lines = [
            "⚙️ <b>USDT Network Addresses</b>",
            "",
            "<blockquote>Only networks with an address are shown to users. "
            "Choose a network to add or replace its address.</blockquote>",
            "",
        ]
        for network in names:
            if network in configured:
                address = escape(configured[network])
                lines.append(f"• <b>{escape(network)}</b> — <tg-spoiler><code>{address}</code></tg-spoiler>")
            else:
                lines.append(f"• <b>{escape(network)}</b> — <i>Not configured</i>")

        kb = InlineKeyboardBuilder()
        for network in names:
            icon = "✅" if network in configured else "➕"
            kb.button(
                text=f"{icon} {network}",
                callback_data=f"pset_usdt_network:{_network_token(network)}",
            )
            if network in configured:
                kb.button(
                    text=f"🗑 {network}",
                    callback_data=f"pset_usdt_remove:{_network_token(network)}",
                )
        kb.button(text="➕ Add custom network", callback_data="pset_usdt_custom")
        kb.button(text="🔙 Back to settings", callback_data="pset_back")
        kb.adjust(2)
        text = "\n".join(lines)
        if edit:
            try:
                await target.edit_text(text, parse_mode="HTML", reply_markup=kb.as_markup())
            except Exception:
                await _delete_message(target)
                await target.answer(text, parse_mode="HTML", reply_markup=kb.as_markup())
        else:
            await target.answer(text, parse_mode="HTML", reply_markup=kb.as_markup())

    async def ask_admin_network_address(message: Message, state: FSMContext, network: str):
        current = get_usdt_networks(settings_col).get(network)
        current_text = (
            f"\nCurrent: <tg-spoiler><code>{escape(current)}</code></tg-spoiler>"
            if current
            else "\nCurrent: <i>Not configured</i>"
        )
        kb = InlineKeyboardBuilder()
        kb.button(text="🗑 Remove", callback_data=f"pset_usdt_remove:{_network_token(network)}")
        kb.button(text="🔙 Back", callback_data="pset_usdt_networks")
        kb.adjust(1)
        prompt = await message.answer(
            "📍 <b>USDT address</b>\n\n"
            f"Network: <code>{escape(network)}</code>{current_text}\n\n"
            "Send the deposit address now, or use <b>Remove</b> to disable this network.",
            parse_mode="HTML",
            reply_markup=kb.as_markup(),
        )
        await state.update_data(last_msg=prompt.message_id, admin_network=network)
        await state.set_state(RechargeState.admin_usdt_address)

    @dp.message(Command("paymentsettings"))
    async def payment_settings_cmd(message: Message, state: FSMContext):
        if not is_admin(message.from_user.id):
            return
        await show_payment_settings(message, state=state, edit=False)

    @dp.callback_query(F.data.startswith("pset_inr:"))
    async def pset_inr(cq: CallbackQuery):
        if not is_admin(cq.from_user.id):
            await cq.answer("Not authorized.", show_alert=True)
            return
        choice = cq.data.split(":", 1)[1]
        if choice == "fampay":
            _masked, _src, key_set = fampay_settings.status(settings_col)
            if not key_set:
                await cq.answer(
                    "Set the FamPay API key first (🔑 FamPay API Key button).",
                    show_alert=True,
                )
                return
        set_inr_gateway(settings_col, None if choice == "off" else choice)
        await show_payment_settings(cq.message, edit=True)
        await cq.answer(f"INR gateway set to: {choice}")

    @dp.callback_query(F.data.startswith("pset_toggle:"))
    async def pset_toggle(cq: CallbackQuery):
        if not is_admin(cq.from_user.id):
            await cq.answer("Not authorized.", show_alert=True)
            return
        which = cq.data.split(":", 1)[1]
        if which == "binance":
            toggle_binance(settings_col)
        elif which == "crypto":
            toggle_crypto(settings_col)
        elif which == "usdt":
            toggle_usdt(settings_col)
        elif which == "cwallet_manual":
            toggle_cwallet_manual(settings_col)
        elif which == "manual_upi":
            current = get_settings(settings_col).get("manual_upi_enabled", False)
            settings_col.update_one(
                {"_id": "payment_gateways"},
                {"$set": {"manual_upi_enabled": not current}},
                upsert=True,
            )
        await show_payment_settings(cq.message, edit=True)
        await cq.answer("Updated")

    @dp.callback_query(F.data == "pset_usdt_networks")
    async def pset_usdt_networks(cq: CallbackQuery, state: FSMContext):
        if not is_admin(cq.from_user.id):
            await cq.answer("Not authorized.", show_alert=True)
            return
        await show_usdt_settings(cq.message, state=state, edit=True)
        await cq.answer()

    @dp.callback_query(F.data.startswith("pset_usdt_network:"))
    async def pset_usdt_network(cq: CallbackQuery, state: FSMContext):
        if not is_admin(cq.from_user.id):
            await cq.answer("Not authorized.", show_alert=True)
            return
        token = cq.data.split(":", 1)[1]
        network = _resolve_network(settings_col, token, include_unconfigured=True)
        if not network:
            await cq.answer("Network not found.", show_alert=True)
            return
        await state.clear()
        await ask_admin_network_address(cq.message, state, network)
        await cq.answer()

    @dp.callback_query(F.data.startswith("pset_usdt_remove:"))
    async def pset_usdt_remove(cq: CallbackQuery, state: FSMContext):
        if not is_admin(cq.from_user.id):
            await cq.answer("Not authorized.", show_alert=True)
            return
        token = cq.data.split(":", 1)[1]
        network = _resolve_network(settings_col, token, include_unconfigured=True)
        if network:
            remove_usdt_network(settings_col, network)
        await show_usdt_settings(cq.message, state=state, edit=True)
        await cq.answer("Network removed")

    @dp.callback_query(F.data == "pset_usdt_custom")
    async def pset_usdt_custom(cq: CallbackQuery, state: FSMContext):
        if not is_admin(cq.from_user.id):
            await cq.answer("Not authorized.", show_alert=True)
            return
        await state.clear()
        msg = await cq.message.answer(
            "✏️ <b>Custom network name</b>\n\nSend a short label such as <code>TRC20</code> or <code>BASE</code>.",
            parse_mode="HTML",
            reply_markup=_back_kb("pset_usdt_networks").as_markup(),
        )
        await state.update_data(last_msg=msg.message_id)
        await state.set_state(RechargeState.admin_usdt_network_name)
        await cq.answer()

    @dp.message(StateFilter(RechargeState.admin_usdt_network_name))
    async def admin_usdt_network_name(message: Message, state: FSMContext):
        if not is_admin(message.from_user.id):
            return
        data = await state.get_data()
        network = message.text.strip() if message.text else ""
        await _delete_message(message)
        await _delete_saved_prompt(message.chat.id, data)
        if not network or len(network) > 48 or ":" in network:
            msg = await message.answer(
                "❌ Invalid network name. Use 1–48 characters without a colon.",
                reply_markup=_back_kb("pset_usdt_networks").as_markup(),
            )
            await state.update_data(last_msg=msg.message_id)
            return
        await ask_admin_network_address(message, state, network)

    @dp.message(StateFilter(RechargeState.admin_usdt_address))
    async def admin_usdt_address(message: Message, state: FSMContext):
        if not is_admin(message.from_user.id):
            return
        data = await state.get_data()
        network = data.get("admin_network")
        address = message.text.strip() if message.text else ""
        await _delete_message(message)
        await _delete_saved_prompt(message.chat.id, data)
        if not network or not address:
            msg = await message.answer(
                "❌ Address cannot be empty. Send the address as text.",
                reply_markup=_back_kb("pset_usdt_networks").as_markup(),
            )
            await state.update_data(last_msg=msg.message_id)
            return
        try:
            set_usdt_network(settings_col, network, address)
        except ValueError as exc:
            msg = await message.answer(
                f"❌ {escape(str(exc))}",
                parse_mode="HTML",
                reply_markup=_back_kb("pset_usdt_networks").as_markup(),
            )
            await state.update_data(last_msg=msg.message_id)
            return
        await show_usdt_settings(message, state=state, edit=False)

    @dp.callback_query(F.data == "pset_manual_upi_id")
    async def pset_manual_upi_id(cq: CallbackQuery, state: FSMContext):
        if not is_admin(cq.from_user.id):
            await cq.answer("Not authorized.", show_alert=True)
            return
        await state.clear()
        current = get_settings(settings_col).get("manual_upi_id") or "Not set"
        prompt = await cq.message.answer(
            "💳 <b>Manual UPI ID</b>\n\n"
            f"Current: <code>{escape(str(current))}</code>\n\n"
            "Send the UPI ID now, for example <code>name@bank</code>.",
            parse_mode="HTML",
            reply_markup=_back_kb("pset_back").as_markup(),
        )
        await state.update_data(last_msg=prompt.message_id)
        await state.set_state(RechargeState.admin_manual_upi_id)
        await cq.answer()

    @dp.message(StateFilter(RechargeState.admin_manual_upi_id))
    async def admin_manual_upi_id(message: Message, state: FSMContext):
        if not is_admin(message.from_user.id):
            return
        data = await state.get_data()
        upi_id = message.text.strip() if message.text else ""
        await _delete_message(message)
        await _delete_saved_prompt(message.chat.id, data)
        parts = upi_id.rsplit("@", 1)
        if (
            len(parts) != 2 or not parts[0] or not parts[1]
            or len(upi_id) > 128 or any(ch.isspace() for ch in upi_id)
        ):
            prompt = await message.answer(
                "❌ Invalid UPI ID. Send a valid ID such as <code>name@bank</code>.",
                parse_mode="HTML",
                reply_markup=_back_kb("pset_back").as_markup(),
            )
            await state.update_data(last_msg=prompt.message_id)
            return
        settings_col.update_one(
            {"_id": "payment_gateways"},
            {"$set": {"manual_upi_id": upi_id}},
            upsert=True,
        )
        await show_payment_settings(message, state=state, edit=False)

    # ---- FamPay API key (admin panel only; nothing is hard-coded) ----
    @dp.callback_query(F.data == "pset_fampay_key")
    async def pset_fampay_key(cq: CallbackQuery, state: FSMContext):
        if not is_admin(cq.from_user.id):
            await cq.answer("Not authorized.", show_alert=True)
            return
        await state.clear()
        masked, source, _is_set = fampay_settings.status(settings_col)
        prompt = await cq.message.answer(
            "🔑 <b>FamPay API Key</b>\n\n"
            f"Current: <code>{escape(masked)}</code> (<code>{escape(source)}</code>)\n\n"
            "Send the FamPay / Rulebreaker verification key now. It is stored in the "
            "bot database, applied immediately and shown only as the last 4 characters.",
            parse_mode="HTML",
            reply_markup=_back_kb("pset_back").as_markup(),
        )
        await state.update_data(last_msg=prompt.message_id)
        await state.set_state(RechargeState.admin_fampay_key)
        await cq.answer()

    @dp.message(StateFilter(RechargeState.admin_fampay_key))
    async def admin_fampay_key(message: Message, state: FSMContext):
        if not is_admin(message.from_user.id):
            return
        data = await state.get_data()
        raw = message.text or ""
        await _delete_message(message)          # never leave a raw key in the chat
        await _delete_saved_prompt(message.chat.id, data)
        try:
            await asyncio.to_thread(
                fampay_settings.set_key, raw, settings_col, message.from_user.id
            )
        except ValueError as exc:
            prompt = await message.answer(
                f"❌ {escape(str(exc))}\n\nSend the key again, or tap Back to cancel.",
                parse_mode="HTML",
                reply_markup=_back_kb("pset_back").as_markup(),
            )
            await state.update_data(last_msg=prompt.message_id)
            return
        except Exception as exc:  # pragma: no cover - DB hiccup
            logger.warning("FamPay key save failed: %r", exc)
            prompt = await message.answer(
                "❌ Could not save that key. Please try again.",
                reply_markup=_back_kb("pset_back").as_markup(),
            )
            await state.update_data(last_msg=prompt.message_id)
            return
        await message.answer(
            "✅ <b>FamPay API key saved.</b> Deposits will use it right away.",
            parse_mode="HTML",
        )
        await show_payment_settings(message, state=state, edit=False)

    @dp.callback_query(F.data == "pset_fampay_key_clear")
    async def pset_fampay_key_clear(cq: CallbackQuery, state: FSMContext):
        if not is_admin(cq.from_user.id):
            await cq.answer("Not authorized.", show_alert=True)
            return
        try:
            await asyncio.to_thread(
                fampay_settings.clear_key, settings_col, cq.from_user.id
            )
        except Exception as exc:  # pragma: no cover - DB hiccup
            logger.warning("FamPay key clear failed: %r", exc)
            await cq.answer("Could not clear the key, try again.", show_alert=True)
            return
        await show_payment_settings(cq.message, state=state, edit=True)
        await cq.answer("FamPay API key cleared")

    # ---- UPI / Cwallet gateway credentials (admin panel only) ----
    async def _gateway_prompt(cq: CallbackQuery, state: FSMContext, field: str):
        if not is_admin(cq.from_user.id) or (field.startswith("prime_pay_") and cq.message.chat.type != "private"):
            await cq.answer("Use the admin panel in private chat.", show_alert=True)
            return
        await state.clear()
        title, hint = GATEWAY_PROMPTS[field]
        if "{hook}" in hint:            # show the real public webhook URL when known
            hook = prime_pay.webhook_url() or "https://YOUR-HOST/webhooks/prime-pay"
            hint = hint.replace("{hook}", escape(hook))
        masked, source, _is_set = gateway_settings.status(field, settings_col)
        extra = (
            "It is stored in the bot database, applied immediately and shown only as "
            "the last 4 characters."
            if field in gateway_settings.KEY_FIELDS
            else "It is stored in the bot database and applied immediately."
        )
        prompt = await cq.message.answer(
            f"{title}\n\n"
            f"Current: <code>{escape(masked)}</code> (<code>{escape(source)}</code>)\n\n"
            f"{hint}\n{extra}\n\n"
            "Send <code>clear</code> to remove the panel value.",
            parse_mode="HTML",
            reply_markup=_back_kb("pset_back").as_markup(),
        )
        await state.update_data(last_msg=prompt.message_id)
        await state.set_state(GATEWAY_STATES[field])
        await cq.answer()

    async def _gateway_save(message: Message, state: FSMContext, field: str):
        if not is_admin(message.from_user.id):
            return
        data = await state.get_data()
        raw = (message.text or "").strip()
        secret = field in gateway_settings.KEY_FIELDS
        if secret:
            await _delete_message(message)      # never leave a raw key in the chat
        await _delete_saved_prompt(message.chat.id, data)
        try:
            if raw.lower() in {"clear", "-", "remove", "delete"}:
                await asyncio.to_thread(
                    gateway_settings.clear_value, field, settings_col, message.from_user.id
                )
                saved = "cleared"
            else:
                await asyncio.to_thread(
                    gateway_settings.set_value, field, raw, settings_col, message.from_user.id
                )
                saved = "saved"
        except ValueError as exc:
            prompt = await message.answer(
                f"❌ {escape(str(exc))}\n\nSend the value again, or tap Back to cancel.",
                parse_mode="HTML",
                reply_markup=_back_kb("pset_back").as_markup(),
            )
            await state.update_data(last_msg=prompt.message_id)
            return
        except Exception as exc:  # pragma: no cover - DB hiccup
            logger.warning("Gateway setting %s save failed", field)
            prompt = await message.answer(
                "❌ Could not save that value. Please try again.",
                reply_markup=_back_kb("pset_back").as_markup(),
            )
            await state.update_data(last_msg=prompt.message_id)
            return
        label = gateway_settings.FIELDS[field]
        await message.answer(
            f"✅ <b>{escape(label)} {saved}.</b> "
            "Deposits will use the new value right away.",
            parse_mode="HTML",
        )
        await show_payment_settings(message, state=state, edit=False)

    @dp.callback_query(F.data.in_(("pset:prime_pay_api_key", "pset:prime_pay_webhook_secret")))
    async def pset_prime_pay(cq: CallbackQuery, state: FSMContext):
        await _gateway_prompt(cq, state, cq.data.split(":", 1)[1])

    @dp.message(StateFilter(RechargeState.admin_prime_pay_key), F.chat.type == "private")
    async def admin_prime_pay_key(message: Message, state: FSMContext):
        await _gateway_save(message, state, "prime_pay_api_key")

    @dp.message(StateFilter(RechargeState.admin_prime_pay_secret), F.chat.type == "private")
    async def admin_prime_pay_secret(message: Message, state: FSMContext):
        await _gateway_save(message, state, "prime_pay_webhook_secret")

    @dp.callback_query(F.data == "pset_upi_key")
    async def pset_upi_key(cq: CallbackQuery, state: FSMContext):
        await _gateway_prompt(cq, state, "upi_api_key")

    @dp.message(StateFilter(RechargeState.admin_upi_key))
    async def admin_upi_key(message: Message, state: FSMContext):
        await _gateway_save(message, state, "upi_api_key")

    @dp.callback_query(F.data == "pset_upi_url")
    async def pset_upi_url(cq: CallbackQuery, state: FSMContext):
        await _gateway_prompt(cq, state, "upi_api_url")

    @dp.message(StateFilter(RechargeState.admin_upi_url))
    async def admin_upi_url(message: Message, state: FSMContext):
        await _gateway_save(message, state, "upi_api_url")

    @dp.callback_query(F.data == "pset_cwallet_key")
    async def pset_cwallet_key(cq: CallbackQuery, state: FSMContext):
        await _gateway_prompt(cq, state, "cwallet_api_key")

    @dp.message(StateFilter(RechargeState.admin_cwallet_key))
    async def admin_cwallet_key(message: Message, state: FSMContext):
        await _gateway_save(message, state, "cwallet_api_key")

    @dp.callback_query(F.data == "pset_cwallet_url")
    async def pset_cwallet_url(cq: CallbackQuery, state: FSMContext):
        await _gateway_prompt(cq, state, "cwallet_api_url")

    @dp.message(StateFilter(RechargeState.admin_cwallet_url))
    async def admin_cwallet_url(message: Message, state: FSMContext):
        await _gateway_save(message, state, "cwallet_api_url")

    @dp.callback_query(F.data == "pset_binance_key")
    async def pset_binance_key(cq: CallbackQuery, state: FSMContext):
        await _gateway_prompt(cq, state, "binance_api_key")

    @dp.message(StateFilter(RechargeState.admin_binance_key))
    async def admin_binance_key(message: Message, state: FSMContext):
        await _gateway_save(message, state, "binance_api_key")

    @dp.callback_query(F.data == "pset_binance_secret")
    async def pset_binance_secret(cq: CallbackQuery, state: FSMContext):
        await _gateway_prompt(cq, state, "binance_secret")

    @dp.message(StateFilter(RechargeState.admin_binance_secret))
    async def admin_binance_secret(message: Message, state: FSMContext):
        await _gateway_save(message, state, "binance_secret")

    @dp.callback_query(F.data == "pset_binance_clear")
    async def pset_binance_clear(cq: CallbackQuery, state: FSMContext):
        if not is_admin(cq.from_user.id):
            await cq.answer("Not authorized.", show_alert=True)
            return
        try:
            for field in ("binance_api_key", "binance_secret"):
                await asyncio.to_thread(
                    gateway_settings.clear_value, field, settings_col, cq.from_user.id
                )
        except Exception as exc:  # pragma: no cover - DB hiccup
            logger.warning("Binance keys clear failed: %r", exc)
            await cq.answer("Could not clear the keys, try again.", show_alert=True)
            return
        await show_payment_settings(cq.message, state=state, edit=True)
        await cq.answer("Binance API key + secret cleared")

    @dp.callback_query(F.data == "pset_manual_upi_name")
    async def pset_manual_upi_name(cq: CallbackQuery, state: FSMContext):
        if not is_admin(cq.from_user.id):
            await cq.answer("Not authorized.", show_alert=True)
            return
        await state.clear()
        current = get_settings(settings_col).get("manual_upi_name") or "Not set"
        prompt = await cq.message.answer(
            "👤 <b>Manual UPI Payee Name</b>\n\n"
            f"Current: <b>{escape(str(current))}</b>\n\nSend the name shown to users.",
            parse_mode="HTML",
            reply_markup=_back_kb("pset_back").as_markup(),
        )
        await state.update_data(last_msg=prompt.message_id)
        await state.set_state(RechargeState.admin_manual_upi_name)
        await cq.answer()

    @dp.message(StateFilter(RechargeState.admin_manual_upi_name))
    async def admin_manual_upi_name(message: Message, state: FSMContext):
        if not is_admin(message.from_user.id):
            return
        data = await state.get_data()
        payee_name = message.text.strip() if message.text else ""
        await _delete_message(message)
        await _delete_saved_prompt(message.chat.id, data)
        if not payee_name or len(payee_name) > 100:
            prompt = await message.answer(
                "❌ Name cannot be empty and must be at most 100 characters.",
                reply_markup=_back_kb("pset_back").as_markup(),
            )
            await state.update_data(last_msg=prompt.message_id)
            return
        settings_col.update_one(
            {"_id": "payment_gateways"},
            {"$set": {"manual_upi_name": payee_name}},
            upsert=True,
        )
        await show_payment_settings(message, state=state, edit=False)

    @dp.callback_query(F.data == "pset_manual_upi_qr")
    async def pset_manual_upi_qr(cq: CallbackQuery, state: FSMContext):
        if not is_admin(cq.from_user.id):
            await cq.answer("Not authorized.", show_alert=True)
            return
        await state.clear()
        prompt = await cq.message.answer(
            "📷 <b>Manual UPI QR</b>\n\n"
            "Send the ready-made QR as a Telegram photo (not as a document). This replaces the current QR.",
            parse_mode="HTML",
            reply_markup=_back_kb("pset_back").as_markup(),
        )
        await state.update_data(last_msg=prompt.message_id)
        await state.set_state(RechargeState.admin_manual_upi_qr)
        await cq.answer()

    @dp.message(StateFilter(RechargeState.admin_manual_upi_qr))
    async def admin_manual_upi_qr(message: Message, state: FSMContext):
        if not is_admin(message.from_user.id):
            return
        data = await state.get_data()
        file_id = message.photo[-1].file_id if getattr(message, "photo", None) else None
        await _delete_message(message)
        await _delete_saved_prompt(message.chat.id, data)
        if not file_id:
            prompt = await message.answer(
                "❌ Send the QR as a photo/image, not as text or a document.",
                reply_markup=_back_kb("pset_back").as_markup(),
            )
            await state.update_data(last_msg=prompt.message_id)
            return
        settings_col.update_one(
            {"_id": "payment_gateways"},
            {"$set": {"manual_upi_qr_file_id": file_id}},
            upsert=True,
        )
        await show_payment_settings(message, state=state, edit=False)

    @dp.callback_query(F.data == "pset_manual_id")
    async def pset_manual_id(cq: CallbackQuery, state: FSMContext):
        if not is_admin(cq.from_user.id):
            await cq.answer("Not authorized.", show_alert=True)
            return
        await state.clear()
        current = get_settings(settings_col).get("cwallet_manual_id", "47588130")
        msg = await cq.message.answer(
            "🆔 <b>Manual Cwallet ID</b>\n\n"
            f"Current: <code>{escape(str(current))}</code>\n\nSend the new Cwallet ID.",
            parse_mode="HTML",
            reply_markup=_back_kb("pset_back").as_markup(),
        )
        await state.update_data(last_msg=msg.message_id)
        await state.set_state(RechargeState.admin_cwallet_id)
        await cq.answer()

    @dp.message(StateFilter(RechargeState.admin_cwallet_id))
    async def admin_cwallet_id(message: Message, state: FSMContext):
        if not is_admin(message.from_user.id):
            return
        data = await state.get_data()
        cwallet_id = message.text.strip() if message.text else ""
        await _delete_message(message)
        await _delete_saved_prompt(message.chat.id, data)
        try:
            set_cwallet_manual_id(settings_col, cwallet_id)
        except ValueError as exc:
            msg = await message.answer(
                f"❌ {escape(str(exc))}",
                parse_mode="HTML",
                reply_markup=_back_kb("pset_back").as_markup(),
            )
            await state.update_data(last_msg=msg.message_id)
            return
        await show_payment_settings(message, state=state, edit=False)

    @dp.callback_query(F.data.in_(("pset_back", "ps:home")))
    async def pset_back(cq: CallbackQuery, state: FSMContext):
        if not is_admin(cq.from_user.id):
            await cq.answer("Not authorized.", show_alert=True)
            return
        await show_payment_settings(cq.message, state=state, edit=True)
        await cq.answer()

    @dp.callback_query(F.data == "pset_close")
    async def pset_close(cq: CallbackQuery, state: FSMContext):
        if is_admin(cq.from_user.id):
            await state.clear()
            await _delete_message(cq.message)
        await cq.answer()

    # ==============================
    # BACKGROUND AUTO-SWEEPER
    # ==============================
    async def _auto_notify(tx: dict, amount: float, method_label: str):
        new_balance = await _credit_deposit_and_referral_commission(
            tx["user_id"], float(amount), method_label
        )
        await bot.send_message(
            tx["user_id"],
            "<h2>✅ Payment Auto-Verified!</h2>"
            f"<blockquote>💳 <b>Method:</b> {escape(method_label)}\n"
            f"💰 <b>Amount Added:</b> <code>₹{_fmt_amount(amount, 2)}</code>\n"
            f"🏦 <b>New Balance:</b> <code>₹{_fmt_amount(new_balance, 2)}</code>\n"
            f"🆔 <b>Order ID:</b> <code>{escape(str(tx['_id']))}</code></blockquote>",
            parse_mode="HTML",
            reply_markup=_cancel_kb().as_markup(),
        )
        await _send_admin_message(
            f"💳 <b>{escape(method_label)} Payment Received (Auto-Sweep)</b>\n\n"
            f"{_user_details_text(tx['user_id'])}\n"
            f"💰 <b>Total (INR):</b> ₹{_fmt_amount(amount, 2)}\n"
            f"🏦 <b>New Balance:</b> ₹{_fmt_amount(new_balance, 2)}\n"
            f"🆔 <b>Order ID:</b> <code>{escape(str(tx['_id']))}</code>"
        )

    async def _pending_upi_transactions(now):
        def _query():
            return list(txns_col.find({
                "status": "pending",
                "method": "upi",
                "expires_at": {"$gt": now},
            }))

        return await asyncio.to_thread(_query)

    # ---- static crypto (Prime Pay): credit deposits without the buyer tapping ----
    async def _prime_candidates(now):
        """Users with a saved USDT address that the poller has not checked lately."""
        def _query():
            cutoff = now - datetime.timedelta(seconds=PRIME_POLL_INTERVAL_SEC - 60)
            return list(prime_addresses.find(
                {"$or": [{"last_auto_check": {"$exists": False}},
                         {"last_auto_check": {"$lte": cutoff}}]},
                {"_id": 1},
            ).limit(PRIME_POLL_BATCH))

        return await asyncio.to_thread(_query)

    async def _prime_notify(tx, balance):
        try:
            await bot.send_message(
                tx["user_id"],
                "<h2>✅ USDT Deposit Credited</h2>"
                f"<blockquote>🌐 <b>Network:</b> {escape(str(tx['network']))}\n"
                f"💵 <b>Received:</b> <code>{escape(str(tx['amount_usdt']))} USDT</code>\n"
                f"💰 <b>Added:</b> <code>₹{_fmt_amount(tx['amount'], 2)}</code>\n"
                f"🏦 <b>Balance:</b> <code>₹{_fmt_amount(balance, 2)}</code>\n"
                f"🆔 <b>Deposit:</b> <code>{escape(str(tx['deposit_id']))}</code></blockquote>",
                parse_mode="HTML",
            )
        except Exception:
            logger.warning("Prime Pay credit message to %s failed", tx.get("user_id"))
        await _send_admin_message(
            f"🪙 <b>USDT Deposit Auto-Credited</b>\n\n"
            f"{_user_details_text(tx['user_id'])}\n"
            f"🌐 <b>Network:</b> {escape(str(tx['network']))}\n"
            f"💵 <b>Received:</b> {escape(str(tx['amount_usdt']))} USDT\n"
            f"💰 <b>Added (INR):</b> ₹{_fmt_amount(tx['amount'], 2)}\n"
            f"🆔 <b>Deposit:</b> <code>{escape(str(tx['deposit_id']))}</code>"
        )

    async def _prime_sweep():
        """Fetch every pending personal address' deposits and credit them once."""
        if prime_addresses is None:
            return
        settings = get_settings(settings_col)
        if not settings.get("crypto_enabled", True) or not settings.get("usdt_enabled", True):
            return
        key, _ = await asyncio.to_thread(
            gateway_settings.resolve, "prime_pay_api_key", settings_col)
        if not key:
            return
        now = datetime.datetime.utcnow()
        for doc in await _prime_candidates(now):
            uid = doc.get("_id")
            try:
                credits, _already = await asyncio.to_thread(
                    prime_pay.check_deposits, prime_addresses.database, uid, key,
                    stamp="last_auto_check",
                    cooldown=PRIME_POLL_INTERVAL_SEC - 60,
                )
            except prime_pay.CheckUnavailable:
                continue
            except Exception as exc:
                logger.warning("Prime Pay background check for %s failed: %r", uid, exc)
                continue
            for tx, balance in credits:
                await _prime_notify(tx, balance)

    async def _auto_sweep_loop():
        loop = asyncio.get_running_loop()
        next_prime_poll = loop.time()          # first pass right away
        while True:
            try:
                now = datetime.datetime.utcnow()
                pending = await _pending_upi_transactions(now)
                if pending:
                    for tx in pending:
                        # Blocking HTTP gateway call -> worker thread, so the
                        # sweep never stalls live users.
                        if await asyncio.to_thread(verify_upi_invoice, tx["_id"]):
                            result = await asyncio.to_thread(
                                txns_col.update_one,
                                {"_id": tx["_id"], "status": "pending"},
                                {"$set": {"status": "paid", "settled_at": now}},
                            )
                            if getattr(result, "modified_count", 1) != 0:
                                await _auto_notify(tx, float(tx["amount"]), "UPI")

            except Exception as exc:
                print(f"[auto_sweep] error: {exc}")

            if loop.time() >= next_prime_poll:
                next_prime_poll = loop.time() + PRIME_POLL_INTERVAL_SEC
                try:
                    await _prime_sweep()
                except Exception as exc:
                    print(f"[prime_poll] error: {exc}")

            await asyncio.sleep(AUTO_SWEEP_INTERVAL_SEC)

    def start_auto_sweeper():
        return asyncio.create_task(_auto_sweep_loop())

    return start_auto_sweeper
