"""The clone store bot itself — one instance per slot, fully English.

Each :class:`CloneApp` owns

* its own ``RichBot`` (Rich Message markup + Premium emoji, exactly like the
  main bot — a plain ``Bot`` would reject ``<h2>``/``<blockquote>``),
* its own dispatcher + memory storage,
* its own collections (``clone<n>_*``) and its own settings document,
* its own ``/admin`` panel split into the same sections the main bot uses
  (Business · API & Stock · Payments · Pricing · Settings · Statistics).

Money moves only inside the clone's own wallet; stock is bought through the
main store's public API with the owner's API key.
"""

from __future__ import annotations

import asyncio
import logging
import re
import time
from aiogram import Dispatcher, F
from aiogram.client.default import DefaultBotProperties
from aiogram.filters import Command, StateFilter
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.fsm.storage.memory import MemoryStorage
from aiogram.types import (
    CallbackQuery,
    CopyTextButton,
    InlineKeyboardMarkup,
    Message,
)

import i18n
import sales_log
import clone_s1 as s1_stock
from clone_core import (
    DEFAULT_REFERRAL_PERCENT,
    LAST_ERROR,
    REGISTRY,
    RESTART_TEXT,
    TASKS,
    api_base,
    api_buy,
    api_code,
    api_countries,
    api_price_inr,
    clone_collections,
    clone_settings,
    clone_stats,
    credit_balance,
    default_markup,
    get_or_create_clone_user,
    money,
    reason_short,
    register_referral,
    transfer_balance,
    update_clone_settings,
    ApiError,
)
import clone_ui as ui
from rich_messages import RichBot, safe_edit_or_send

logger = logging.getLogger("clone")

UPI_SWEEP_INTERVAL = 45


class CloneStates(StatesGroup):
    setting_value = State()
    cut_user = State()
    cut_amount = State()
    pay_amount = State()
    pay_reference = State()
    manual_payment = State()
    transfer = State()
    redeem = State()
    gift_amount = State()


# Fields the owner can edit from the panel: field → (label, hint)
ADMIN_FIELDS: dict[str, tuple[str, str]] = {
    "bot_name": ("🏪 Bot Name", "The name shown on the dashboard and every card."),
    "support": ("👨‍💻 Support Username", "Username without @ (for example mystore_support)."),
    "sales_channel": ("📢 Sales Log Channel", "Channel ID or @username for public sales log."),
    "admin_channel": ("🛠 Admin Log Channel", "Channel ID or @username for admin alerts."),
    "updates_channel": ("✈️ Updates Channel",
                        "Public @handle printed on every card (empty → your bot name)."),
    "api_key": ("🔑 Stock API Key",
                "The API key you bought from the store (TGAS…). Without it the shop "
                "shows “Service Busy”. The message is deleted after saving."),
    "markup": ("📈 Profit %", "Your profit added on top of the store price (for example 15)."),
    "min_deposit": ("💰 Minimum Deposit", "Minimum recharge amount in ₹."),
    "referral_percent": ("🎁 Referral %", "Commission your users earn from referred deposits."),
}

NUMERIC_FIELDS = {"markup", "min_deposit", "referral_percent"}
CHANNEL_FIELDS = {"sales_channel", "admin_channel", "updates_channel"}
SECRET_ADMIN_FIELDS = {"api_key"}


class CloneApp:
    """One clone bot: own token, own dispatcher, own collections."""

    def __init__(self, slot: int, token: str, *, db, settings_col, owner_id=None,
                 title: str | None = None):
        self.slot = int(slot)
        self.token = token
        self.db = db
        self.settings_col = settings_col
        self.owner_id = owner_id
        self.username = ""
        self.bot_title = title or "Store"
        self.cols = clone_collections(db, self.slot, owner_id)
        self.users = self.cols["users"]
        self.orders = self.cols["orders"]
        self.deposits = self.cols["deposits"]
        self.settings_doc = self.cols["settings"]
        # RichBot: same Rich-Message rendering + premium emoji as the main bot.
        self.bot = RichBot(token=token, default=DefaultBotProperties(parse_mode="HTML"))
        self.dp = Dispatcher(storage=MemoryStorage())
        self.States = CloneStates
        self.SECRET_ADMIN_FIELDS = SECRET_ADMIN_FIELDS
        self.task: asyncio.Task | None = None
        self._stopping = False
        self._alert_at = 0.0
        self._sweeper: asyncio.Task | None = None
        self.register()

    # ===================== helpers =====================
    def is_owner(self, user_id) -> bool:
        return self.owner_id is not None and int(user_id) == int(self.owner_id)

    def settings(self) -> dict:
        return clone_settings(self.settings_doc)

    def markup(self) -> float:
        value = self.settings().get("markup")
        return default_markup(self.settings_col) if value is None else float(value)

    def api_key(self) -> str:
        """Only the owner's own stock key — a clone never borrows the store key.

        Without it nothing is bought, so a buyer can never spend the main store's
        balance. He sees “Service Busy · contact the admin”, the owner gets an
        alert to paste his key in ``/admin → 🔑 API & Stock``.
        """
        return str(self.settings().get("api_key") or "").strip()

    def has_api_key(self) -> bool:
        return bool(self.api_key())

    def endpoint(self) -> str:
        """Fixed store endpoint — a clone can never point anywhere else."""
        return api_base(self.settings_col)

    # ---------- server switches / stock ----------
    def server1_active(self) -> bool:
        """Live switch from the main bot — never cached, never overridden."""
        return s1_stock.server1_active(self.settings_col)

    def server1_rows(self) -> list[dict]:
        return s1_stock.stock_rows(self.db, self.markup())

    def bot_name(self) -> str:
        cfg = self.settings()
        return str(cfg.get("bot_name") or self.bot_title or "Store").strip()

    def card_footer(self) -> str:
        """`• ✈️ @this_bot || @owner_updates_channel` for every public card.

        The handle always belongs to *this* clone — never to the main store.
        When the owner has not set an updates channel the card shows the clone's
        own store name instead of a handle.
        """
        from rich_messages import tg_icon

        cfg = self.settings()
        username = str(self.username or "").lstrip("@")
        channel = str(cfg.get("updates_channel") or "").strip().lstrip("@")
        if not channel:
            sales = str(cfg.get("sales_channel") or "").strip()
            # a numeric chat id (-100…) cannot be shown as a public handle
            if sales and not sales.lstrip("-").isdigit():
                channel = sales.lstrip("@")
        parts = []
        if username:
            parts.append(f"@{ui._esc(username)}")
        else:
            parts.append(ui._esc(self.bot_name()))
        parts.append(f"@{ui._esc(channel)}" if channel else f"{ui._esc(self.bot_name())}")
        return f"<b>• {tg_icon()} {' || '.join(parts)}</b>"

    def public_card(self, **kwargs) -> str:
        """Sales-log card with this clone's own footer."""
        kwargs.setdefault("footer", self.card_footer())
        return sales_log.public_card(**kwargs)

    def stats(self) -> dict:
        return clone_stats(self.db, self.slot, self.owner_id)

    def user_doc(self, from_user, *, create: bool = True) -> dict:
        if not create:
            return self.users.find_one({"_id": from_user.id}) or {}
        return get_or_create_clone_user(
            self.users, from_user.id,
            getattr(from_user, "username", None),
            getattr(from_user, "first_name", None),
        )

    def public_reason(self, message: str, user_id=None) -> str:
        """Raw API errors go to the owner, never to a buyer."""
        if user_id is not None and self.is_owner(user_id):
            return reason_short(message)
        return ("Service is busy right now — please try again in a moment or "
                "contact the admin.")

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

    async def notify_owner_markup(self, text: str, markup=None) -> bool:
        """Owner card with buttons (used for manual deposit approval)."""
        cfg = self.settings()
        for target in (cfg.get("admin_channel"), self.owner_id):
            if not target:
                continue
            try:
                await self.bot.send_message(target, text, parse_mode="HTML",
                                            reply_markup=markup)
                return True
            except Exception as exc:
                logger.error("clone %s owner card failed: %r", self.slot, exc)
        return False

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

    async def alert_owner(self, message: str) -> None:
        now = time.time()
        if now - self._alert_at < 120:
            return
        self._alert_at = now
        await self.notify_owner(
            "<h2>⚠️ API Problem</h2>"
            f"<blockquote>{ui._esc(reason_short(message))}</blockquote>"
            "<p>Check your API key or balance in <b>/admin → 🔑 API &amp; Stock</b>.</p>"
        )

    async def show(self, target, text: str, markup=None, *, edit: bool = True):
        if edit:
            return await safe_edit_or_send(self.bot, target, text, reply_markup=markup)
        return await target.answer(text, parse_mode="HTML", reply_markup=markup)

    # ===================== handlers =====================
    def register(self) -> None:
        dp = self.dp

        # ---------- dashboard ----------
        async def show_home(target, from_user, *, edit: bool = True):
            account = self.user_doc(from_user)
            if not account.get("language"):
                return await self.show(
                    target, i18n.TEXT["en"]["choose_language"],
                    ui.language_markup(None, back=False), edit=edit,
                )
            await self.show(target, ui.dashboard_text(from_user, self.bot_name(),
                                                      account=account),
                            ui.main_menu_markup(account), edit=edit)

        @dp.message(Command("start"))
        async def cmd_start(message: Message):
            payload = (message.text or "").split(maxsplit=1)
            arg = payload[1].strip() if len(payload) > 1 else ""
            account = self.user_doc(message.from_user)
            if arg.startswith("ref_"):
                if register_referral(self.users, message.from_user.id, arg[4:]):
                    try:
                        await self.bot.send_message(
                            int(arg[4:]),
                            "<h2>🎉 New Referral</h2>"
                            "<blockquote>Somebody joined with your link — you will earn "
                            "commission on every recharge they make.</blockquote>",
                        )
                    except Exception:
                        pass
            if not account.get("language"):
                return await self.show(
                    message, i18n.TEXT["en"]["choose_language"],
                    ui.language_markup(None, back=False), edit=False,
                )
            await show_home(message, message.from_user, edit=False)

        @dp.callback_query(F.data == "cl_home")
        async def cb_home(cq: CallbackQuery):
            await cq.answer()
            await show_home(cq.message, cq.from_user, edit=True)

        # ---------- language & currency ----------
        @dp.callback_query(F.data.startswith("cl_lang:"))
        async def cb_language(cq: CallbackQuery):
            code = cq.data.split(":", 1)[1]
            if code not in i18n.LANGUAGES:
                return await cq.answer("Unknown language.", show_alert=True)
            self.users.update_one({"_id": cq.from_user.id},
                                  {"$set": {"language": code}}, upsert=True)
            account = self.user_doc(cq.from_user)
            await cq.answer("✅ Language saved")
            if not account.get("currency"):
                return await self.show(cq.message, i18n.TEXT[code]["choose_currency"],
                                       ui.currency_markup(None, back=False))
            await show_home(cq.message, cq.from_user, edit=True)

        @dp.callback_query(F.data.startswith("cl_cur:"))
        async def cb_currency(cq: CallbackQuery):
            code = cq.data.split(":", 1)[1].upper()
            if code not in i18n.CURRENCIES:
                return await cq.answer("Unknown currency.", show_alert=True)
            self.users.update_one({"_id": cq.from_user.id},
                                  {"$set": {"currency": code}}, upsert=True)
            await cq.answer("✅ Currency saved")
            await show_home(cq.message, cq.from_user, edit=True)

        @dp.callback_query(F.data == "cl_language")
        async def cb_language_menu(cq: CallbackQuery):
            account = self.user_doc(cq.from_user)
            await self.show(cq.message, i18n.TEXT["en"]["choose_language"],
                            ui.language_markup(account.get("language")))
            await cq.answer()

        @dp.callback_query(F.data == "cl_currency")
        async def cb_currency_menu(cq: CallbackQuery):
            account = self.user_doc(cq.from_user)
            await self.show(cq.message, i18n.TEXT["en"]["choose_currency"],
                            ui.currency_markup(account.get("currency")))
            await cq.answer()

        # ---------- account / more / settings ----------
        @dp.callback_query(F.data == "cl_account")
        async def cb_account(cq: CallbackQuery):
            account = self.user_doc(cq.from_user)
            count = len(list(self.orders.find({"user_id": cq.from_user.id})))
            await self.show(cq.message, ui.account_text(account, count),
                            InlineKeyboardMarkup(inline_keyboard=[
                                [ui.premium_button(text="💳 Recharge",
                                                   callback_data="cl_recharge")],
                                [ui.premium_button(text="⬅️ Menu", callback_data="cl_home")],
                            ]))
            await cq.answer()

        @dp.callback_query(F.data == "cl_more")
        async def cb_more(cq: CallbackQuery):
            account = self.user_doc(cq.from_user)
            await self.show(cq.message, ui.more_text(account), ui.more_markup(account))
            await cq.answer()

        @dp.callback_query(F.data == "cl_settings")
        async def cb_settings(cq: CallbackQuery):
            account = self.user_doc(cq.from_user)
            await self.show(cq.message, ui.settings_text(account),
                            ui.settings_markup(account))
            await cq.answer()

        @dp.callback_query(F.data == "cl_balance")
        async def cb_balance(cq: CallbackQuery):
            account = self.user_doc(cq.from_user)
            await self.show(cq.message, ui.balance_text(account),
                            InlineKeyboardMarkup(inline_keyboard=[
                                [ui.premium_button(text="💳 Recharge",
                                                   callback_data="cl_recharge"),
                                 ui.premium_button(text="🔁 Transfer",
                                                   callback_data="cl_transfer")],
                                [ui.premium_button(text="⬅️ Back", callback_data="cl_more")],
                            ]))
            await cq.answer()

        @dp.callback_query(F.data == "cl_refer")
        async def cb_refer(cq: CallbackQuery):
            account = self.user_doc(cq.from_user)
            percent = float(self.settings().get("referral_percent")
                            or DEFAULT_REFERRAL_PERCENT)
            await self.show(cq.message,
                            ui.refer_text(account, self.username, percent, account),
                            ui.refer_markup(account, self.username))
            await cq.answer()

        @dp.callback_query(F.data == "cl_support")
        async def cb_support(cq: CallbackQuery):
            handle = str(self.settings().get("support") or "").lstrip("@")
            if not handle:
                return await cq.answer("Support is not set yet.", show_alert=True)
            await self.show(
                cq.message,
                "<h2>👨‍💻 Support</h2>"
                f"<blockquote>Need help? Message us:<br>@{ui._esc(handle)}</blockquote>",
                InlineKeyboardMarkup(inline_keyboard=[
                    [ui.premium_button(text="👨‍💻 Contact Support",
                                       url=f"https://t.me/{handle}")],
                    [ui.premium_button(text="⬅️ Back", callback_data="cl_home")],
                ]),
            )
            await cq.answer()

        # ---------- transfer / redeem / history ----------
        @dp.callback_query(F.data == "cl_transfer")
        async def cb_transfer(cq: CallbackQuery, state: FSMContext):
            await state.set_state(CloneStates.transfer)
            account = self.user_doc(cq.from_user)
            await self.show(
                cq.message,
                "<h2>🔁 Transfer Balance</h2>"
                "<blockquote>Send <b>user ID and amount</b> in one message, for example "
                "<code>123456789 250</code>.<br>"
                f"💰 <b>Your balance:</b> "
                f"<code>{ui.display_money(account, account.get('balance'))}</code>"
                "</blockquote>",
                ui.ask_amount_markup("cl_more"),
            )
            await cq.answer()

        @dp.message(StateFilter(CloneStates.transfer))
        async def on_transfer(message: Message, state: FSMContext):
            await state.clear()
            parts = [p for p in re.split(r"[\s,]+", (message.text or "").strip()) if p]
            if len(parts) < 2 or not parts[0].isdigit():
                return await message.answer(
                    "<h2>⚠️ Wrong Format</h2><blockquote>Send <b>user ID and amount</b>, "
                    "for example <code>123456789 250</code>.</blockquote>",
                    parse_mode="HTML",
                    reply_markup=ui.ask_amount_markup("cl_more"),
                )
            target_id = int(parts[0])
            try:
                amount = float(parts[1].replace("₹", "").replace(",", ""))
            except ValueError:
                return await message.answer("❌ Send a valid amount.", parse_mode="HTML")
            ok, text = transfer_balance(self.users, message.from_user.id, target_id, amount)
            if ok:
                try:
                    await self.bot.send_message(
                        target_id,
                        "<h2>💸 Balance Received</h2>"
                        f"<blockquote>💰 <b>Amount:</b> <code>{money(amount)}</code><br>"
                        f"👤 <b>From:</b> <code>{message.from_user.id}</code></blockquote>",
                    )
                except Exception:
                    pass
            await message.answer(
                ("<h2>✅ Transfer Complete</h2>" if ok else "<h2>⚠️ Transfer Failed</h2>")
                + f"<blockquote>{ui._esc(text)}</blockquote>",
                parse_mode="HTML",
                reply_markup=InlineKeyboardMarkup(inline_keyboard=[
                    [ui.premium_button(text="⬅️ More", callback_data="cl_more")],
                ]),
            )

        @dp.callback_query(F.data == "cl_redeem")
        async def cb_redeem(cq: CallbackQuery, state: FSMContext):
            await state.set_state(CloneStates.redeem)
            await self.show(
                cq.message,
                "<h2>🎟 Redeem Gift Code</h2>"
                "<blockquote>Send your gift code and the amount is added to your wallet "
                "instantly.</blockquote>",
                ui.ask_amount_markup("cl_more"),
            )
            await cq.answer()

        @dp.message(StateFilter(CloneStates.redeem))
        async def on_redeem(message: Message, state: FSMContext):
            await state.clear()
            code = (message.text or "").strip()
            bonus = redeem_gift_code(self.users, self.settings_doc, message.from_user.id, code)
            if not bonus:
                return await message.answer(
                    "<h2>⚠️ Invalid Code</h2><blockquote>This gift code is not valid or "
                    "was already used.</blockquote>",
                    parse_mode="HTML",
                    reply_markup=ui.ask_amount_markup("cl_more"),
                )
            account = self.user_doc(message.from_user)
            await message.answer(
                "<h2>🎉 Code Redeemed</h2>"
                f"<blockquote>💰 <b>Added:</b> <code>{money(bonus)}</code><br>"
                f"💳 <b>Balance:</b> "
                f"<code>{ui.display_money(account, account.get('balance'))}</code></blockquote>",
                parse_mode="HTML",
                reply_markup=InlineKeyboardMarkup(inline_keyboard=[
                    [ui.premium_button(text="⬅️ More", callback_data="cl_more")],
                ]),
            )

        @dp.callback_query(F.data == "cl_history")
        async def cb_history(cq: CallbackQuery):
            await self.show(cq.message, self.history_text(cq.from_user.id),
                            InlineKeyboardMarkup(inline_keyboard=[
                                [ui.premium_button(text="📦 My Orders",
                                                   callback_data="cl_orders"),
                                 ui.premium_button(text="💳 Recharges",
                                                   callback_data="cl_deposits")],
                                [ui.premium_button(text="⬅️ Back", callback_data="cl_more")],
                            ]))
            await cq.answer()

        @dp.callback_query(F.data == "cl_deposits")
        async def cb_deposits(cq: CallbackQuery):
            docs = list(self.deposits.find({"user_id": cq.from_user.id}))
            docs.sort(key=lambda d: float(d.get("created_at") or 0), reverse=True)
            lines = []
            for doc in docs[:10]:
                status = str(doc.get("status") or "pending")
                dot = {"approved": "🟢", "pending": "🟡", "rejected": "🔴"}.get(status, "⚪")
                lines.append(
                    f"{dot} <code>{money(doc.get('amount'))}</code> · "
                    f"{ui._esc(str(doc.get('method') or '').upper())} · "
                    f"{ui._esc(status.title())}"
                )
            text = ("<h2>💳 Recharge History</h2><blockquote>"
                    + ("<br>".join(lines) if lines else "No recharges yet.")
                    + "</blockquote>")
            await self.show(cq.message, text, InlineKeyboardMarkup(inline_keyboard=[
                [ui.premium_button(text="⬅️ History", callback_data="cl_history")],
            ]))
            await cq.answer()

        @dp.callback_query(F.data == "cl_orders")
        async def cb_orders(cq: CallbackQuery):
            docs = list(self.orders.find({"user_id": cq.from_user.id}))
            docs.sort(key=lambda d: str(d.get("created_at") or ""), reverse=True)
            rows = []
            for doc in docs[:8]:
                label = (f"🌍 {str(doc.get('country') or 'Order')[:16]} · "
                         f"+{str(doc.get('number') or '').lstrip('+')[-4:]}")
                rows.append([ui.premium_button(text=label,
                                               callback_data=f"cl_order:{doc.get('_id')}")])
            rows.append([ui.premium_button(text="⬅️ History", callback_data="cl_history")])
            text = ("<h2>📦 My Orders</h2><blockquote>Open an order to get its code "
                    "again.</blockquote>" if docs else
                    "<h2>📦 My Orders</h2><blockquote>You have no orders yet.</blockquote>")
            await self.show(cq.message, text, InlineKeyboardMarkup(inline_keyboard=rows))
            await cq.answer()

        @dp.callback_query(F.data.startswith("cl_order:"))
        async def cb_order(cq: CallbackQuery):
            order = self.orders.find_one({"_id": cq.data.split(":", 1)[1]})
            if not order or str(order.get("user_id")) != str(cq.from_user.id):
                return await cq.answer("Order not found.", show_alert=True)
            created = order.get("created_at")
            created_txt = (created.strftime("%d %b %Y, %H:%M UTC")
                           if hasattr(created, "strftime") else "—")
            code_line = (f"<br>💬 <b>Code:</b> <code>{ui._esc(order.get('code'))}</code>"
                         if order.get("code") else "")
            await self.show(
                cq.message,
                "<h2>📦 Order</h2>"
                "<blockquote>"
                f"🌍 <b>Country:</b> {ui._esc(order.get('country'))}<br>"
                f"📞 <b>Number:</b> <code>+{ui._esc(str(order.get('number')).lstrip('+'))}</code><br>"
                f"🏷️ <b>Price:</b> <code>{money(order.get('price'))}</code>{code_line}<br>"
                f"🗓 <b>Date:</b> {created_txt}"
                "</blockquote>",
                InlineKeyboardMarkup(inline_keyboard=[
                    [ui.premium_button(text="📩 Get Code",
                                       callback_data=f"cl_code:{order.get('_id')}")],
                    [ui.premium_button(text="⬅️ My Orders", callback_data="cl_orders")],
                ]),
            )
            await cq.answer()

        self._register_buy_handlers(dp, show_home)
        from clone_flows import register_admin_handlers, register_recharge_handlers
        register_recharge_handlers(self, dp, show_home)
        register_admin_handlers(self, dp, show_home)

    # ===================== history helper =====================
    def history_text(self, user_id: int) -> str:
        orders = list(self.orders.find({"user_id": user_id}))
        deposits = list(self.deposits.find({"user_id": user_id}))
        approved = [d for d in deposits if str(d.get("status")) == "approved"]
        spent = sum(float(o.get("price") or 0) for o in orders)
        added = sum(float(d.get("amount") or 0) for d in approved)
        return (
            "<h2>📑 My History</h2>"
            "<blockquote>"
            f"📦 <b>Orders:</b> <code>{len(orders)}</code> · "
            f"🛍 <b>Spent:</b> <code>{money(spent)}</code><br>"
            f"💳 <b>Recharges:</b> <code>{len(approved)}</code> · "
            f"💰 <b>Added:</b> <code>{money(added)}</code>"
            "</blockquote>"
            "<p>👇 <i>Open a list:</i></p>"
        )

    # ===================== buy flow =====================
    def _register_buy_handlers(self, dp, show_home) -> None:
        @dp.callback_query(F.data == "cl_buy")
        async def cb_buy(cq: CallbackQuery):
            if self.settings().get("maintenance"):
                return await cq.answer("🛠 The shop is in maintenance. Please try later.",
                                       show_alert=True)
            await cq.answer()
            await self.render_servers(cq.message, cq.from_user)

        # ---------- server 1 (store accounts) ----------
        @dp.callback_query(F.data == "cl_srv_off:1")
        async def cb_s1_off(cq: CallbackQuery):
            await cq.answer("⚠️ Server 1 is under maintenance or temporarily disabled "
                            "by the admin.", show_alert=True)

        @dp.callback_query(F.data == "cl_srv:1")
        async def cb_s1(cq: CallbackQuery):
            if not self.server1_active():
                return await cq.answer("⚠️ Server 1 is under maintenance right now.",
                                       show_alert=True)
            await cq.answer()
            await self.render_server1(cq.message, cq.from_user, 0)

        @dp.callback_query(F.data.startswith("cl_s1p:"))
        async def cb_s1_page(cq: CallbackQuery):
            try:
                page = int(cq.data.split(":", 1)[1])
            except (IndexError, ValueError):
                page = 0
            await cq.answer()
            await self.render_server1(cq.message, cq.from_user, page)

        @dp.callback_query(F.data.startswith("cl_s1c:"))
        async def cb_s1_country(cq: CallbackQuery):
            country = cq.data.split(":", 1)[1]
            if not self.server1_active():
                return await cq.answer("⚠️ Server 1 is under maintenance right now.",
                                       show_alert=True)
            rows = await asyncio.to_thread(self.server1_rows)
            row = next((r for r in rows if r["name"].lower() == country.lower()), None)
            if not row:
                return await cq.answer("This country is not available right now.",
                                       show_alert=True)
            account = self.user_doc(cq.from_user)
            enough = float(account.get("balance") or 0) >= row["price"]
            await self.show(cq.message, ui.confirm_text(row, account, server=1),
                            ui.confirm_markup(row["name"], row["price"], enough,
                                              account, server=1))
            await cq.answer()

        @dp.callback_query(F.data.startswith("cl_s1go:"))
        async def cb_s1_go(cq: CallbackQuery):
            await self.buy_server1(cq, cq.data.split(":", 1)[1])

        # ---------- server 2 (stock API) ----------
        @dp.callback_query(F.data == "cl_srv:2")
        async def cb_s2(cq: CallbackQuery):
            await cq.answer()
            await self.render_countries(cq.message, cq.from_user, 0)

        @dp.callback_query(F.data.startswith("cl_cp:"))
        async def cb_page(cq: CallbackQuery):
            try:
                page = int(cq.data.split(":", 1)[1])
            except (IndexError, ValueError):
                page = 0
            await cq.answer()
            await self.render_countries(cq.message, cq.from_user, page)

        @dp.callback_query(F.data.startswith("cl_c:"))
        async def cb_country(cq: CallbackQuery):
            code = cq.data.split(":", 1)[1].upper()
            rows = await self.load_countries(cq)
            if rows is None:
                return await cq.answer(
                    self.public_reason("no stock", cq.from_user.id), show_alert=True)
            row = next((r for r in rows if r["code"] == code), None)
            if not row:
                return await cq.answer("This country is not available right now.",
                                       show_alert=True)
            account = self.user_doc(cq.from_user)
            enough = float(account.get("balance") or 0) >= row["price"]
            await self.show(cq.message, ui.confirm_text(row, account, server=2),
                            ui.confirm_markup(code, row["price"], enough, account,
                                              server=2))
            await cq.answer()

        @dp.callback_query(F.data.startswith("cl_go:"))
        async def cb_go(cq: CallbackQuery):
            code = cq.data.split(":", 1)[1].upper()
            if self.settings().get("maintenance"):
                return await cq.answer("🛠 The shop is in maintenance.", show_alert=True)
            user_id = cq.from_user.id
            rows = await self.load_countries(cq)
            if rows is None:
                return await cq.answer(
                    self.public_reason("no stock", cq.from_user.id), show_alert=True)
            row = next((r for r in rows if r["code"] == code), None)
            if not row:
                return await cq.answer("This country is not available right now.",
                                       show_alert=True)
            account = self.user_doc(cq.from_user)
            price = float(row["price"])
            if float(account.get("balance") or 0) < price:
                return await cq.answer("❌ Balance too low — please recharge first.",
                                       show_alert=True)
            await cq.answer("⏳ Getting your number…")

            debit = self.users.update_one(
                {"_id": user_id, "balance": {"$gte": price}},
                {"$inc": {"balance": -price}},
            )
            if not getattr(debit, "modified_count", 0):
                return await cq.answer("❌ Balance too low — please recharge first.",
                                       show_alert=True)
            try:
                payload = await asyncio.to_thread(api_buy, self.endpoint(),
                                                  self.api_key(), code)
            except ApiError as exc:
                self.users.update_one({"_id": user_id}, {"$inc": {"balance": price}})
                await self.notify_owner(
                    "<h2>⚠️ Purchase Failed</h2>"
                    "<blockquote>"
                    f"👤 <code>{user_id}</code><br>"
                    f"🌍 {ui._esc(str(code))}<br>"
                    f"💬 {ui._esc(reason_short(str(exc)))}"
                    "</blockquote><p>The balance was refunded automatically.</p>"
                )
                return await cq.answer(self.public_reason(str(exc), cq.from_user.id),
                                       show_alert=True)
            number = str(payload.get("Number") or "").strip()
            if not number:
                self.users.update_one({"_id": user_id}, {"$inc": {"balance": price}})
                return await cq.answer("❌ Purchase failed — contact support.",
                                       show_alert=True)

            final_price = api_price_inr(payload.get("price"), self.markup()) or price
            if abs(final_price - price) >= 0.01:
                self.users.update_one({"_id": user_id},
                                      {"$inc": {"balance": price - final_price}})
            fresh = self.users.find_one({"_id": user_id}) or {}
            order = {
                "_id": f"{self.slot}-{int(time.time() * 1000)}",
                "user_id": user_id,
                "username": cq.from_user.username or "",
                "country": row["name"],
                "country_code": code,
                "number": number,
                "price": final_price,
                "status": "purchased",
                "created_at": ui_time(),
                "public_logged": False,
                "source": "clone",
            }
            try:
                self.orders.insert_one(dict(order))
            except Exception as exc:
                logger.error("clone %s order insert failed: %r", self.slot, exc)

            await self.show(
                cq.message,
                "<h2>✅ Number Purchased</h2>"
                "<blockquote>"
                f"🌍 <b>Country:</b> {ui._esc(row['name'])}<br>"
                f"📞 <b>Number:</b> <code>+{ui._esc(number.lstrip('+'))}</code><br>"
                f"🏷️ <b>Price Paid:</b> <code>{money(final_price)}</code><br>"
                f"💰 <b>Balance:</b> <code>{ui.display_money(fresh, fresh.get('balance'))}</code>"
                "</blockquote>"
                "<p>👇 <i>Log in to Telegram with this number, then tap Get Code:</i></p>",
                InlineKeyboardMarkup(inline_keyboard=[
                    [ui.premium_button(text="📩 Get Code",
                                       callback_data=f"cl_code:{order['_id']}"),
                     ui.premium_button(text="📋 Copy Number",
                                       copy_text=CopyTextButton(text=f"+{number.lstrip('+')}"))],
                    [ui.premium_button(text="⬅️ Menu", callback_data="cl_home")],
                ]),
            )
            await self.notify_owner(
                "<h2>🛒 New Purchase</h2>"
                "<blockquote>"
                f"👤 <b>User:</b> @{ui._esc(order['username'] or 'N/A')} · "
                f"<code>{user_id}</code><br>"
                f"🌍 <b>Country:</b> {ui._esc(order['country'])}<br>"
                f"📞 <b>Number:</b> <code>+{ui._esc(number.lstrip('+'))}</code><br>"
                f"🏷️ <b>Price:</b> <code>{money(final_price)}</code>"
                "</blockquote>"
            )

        @dp.callback_query(F.data.startswith("cl_code:"))
        async def cb_code(cq: CallbackQuery):
            order_id = cq.data.split(":", 1)[1]
            order = self.orders.find_one({"_id": order_id})
            if not order or str(order.get("user_id")) != str(cq.from_user.id):
                return await cq.answer("Order not found.", show_alert=True)
            await cq.answer("🔄 Checking for the code…")
            if str(order.get("server") or "") == "s1":
                # Server 1: the code is read from the account's own session
                result = await s1_stock.fetch_code(self.db, str(order["number"]))
                code = str(result.get("code") or "").strip()
                password = str(result.get("password") or "None").strip()
                if not code:
                    return await cq.answer(
                        "⏳ The code has not arrived yet. Please try again in a moment.",
                        show_alert=True,
                    )
            else:
                try:
                    payload = await asyncio.to_thread(
                        api_code, self.endpoint(), self.api_key(),
                        f"+{str(order['number']).lstrip('+')}",
                    )
                except ApiError:
                    return await cq.answer(
                        "⏳ The code has not arrived yet. Please try again in a moment.",
                        show_alert=True,
                    )
                code = str(payload.get("code") or "").strip()
                password = str(payload.get("pass") or payload.get("password") or "None").strip()
            if not code:
                return await cq.answer("⏳ The code has not arrived yet.", show_alert=True)
            self.orders.update_one({"_id": order_id},
                                   {"$set": {"code": code, "code_at": ui_time()}})
            await self.show(
                cq.message,
                "<h2>✅ Code Received</h2>"
                "<blockquote>"
                f"📞 <b>Number:</b> <code>+{ui._esc(str(order['number']).lstrip('+'))}</code><br>"
                f"💬 <b>Code:</b> <code>{ui._esc(code)}</code><br>"
                f"🔐 <b>2FA Password:</b> <code>{ui._esc(password)}</code>"
                "</blockquote>",
                InlineKeyboardMarkup(inline_keyboard=[
                    [ui.premium_button(text="📋 Copy Code",
                                       copy_text=CopyTextButton(text=code)),
                     ui.premium_button(text="📋 Copy 2FA",
                                       copy_text=CopyTextButton(text=password))],
                    [ui.premium_button(text="🔄 Get New Code",
                                       callback_data=f"cl_code:{order_id}")],
                    [ui.premium_button(text="⬅️ Menu", callback_data="cl_home")],
                ]),
            )
            repeat = bool(order.get("public_logged"))
            if not repeat:
                await self.log_sales(self.public_card(
                    country=order.get("country"), application="Telegram",
                    number=order.get("number"), code=code, password=password,
                    server=str(order.get("server") or "s2"),
                    price=money(order.get("price")),
                ))
                self.orders.update_one({"_id": order_id},
                                       {"$set": {"public_logged": True}})
            await self.notify_owner(sales_log.admin_card(
                country=order.get("country"), application="Telegram",
                number=order.get("number"), code=code, password=password,
                server=str(order.get("server") or "s2"),
                price=money(order.get("price")),
                buyer=f"@{ui._esc(str(order.get('username') or 'N/A'))}",
                user_id=order.get("user_id"),
                header="Code Received Again" if repeat else "New Number Purchase Successful",
            ))

    async def load_countries(self, cq: CallbackQuery):
        try:
            return await asyncio.to_thread(api_countries, self.endpoint(),
                                           self.api_key(), self.markup())
        except ApiError as exc:
            await self.alert_owner(str(exc))
            await cq.answer(self.public_reason(str(exc), cq.from_user.id), show_alert=True)
            return None

    async def render_countries(self, target, from_user, page: int) -> None:
        try:
            rows = await asyncio.to_thread(api_countries, self.endpoint(),
                                           self.api_key(), self.markup())
        except ApiError as exc:
            await self.alert_owner(str(exc))
            return await self.show(
                target,
                "<h2>⚠️ Service Busy</h2>"
                "<blockquote>The shop is temporarily unavailable. Please try again in a "
                "few minutes or contact the admin.</blockquote>",
                InlineKeyboardMarkup(inline_keyboard=[
                    [ui.premium_button(text="🔄 Try Again", callback_data="cl_buy"),
                     ui.premium_button(text="⬅️ Menu", callback_data="cl_home")],
                ]),
            )
        if not rows:
            return await self.show(
                target,
                "<h2>📭 Out of Stock</h2>"
                "<blockquote>No country is available right now. Please try again later."
                "</blockquote>",
                InlineKeyboardMarkup(inline_keyboard=[
                    [ui.premium_button(text="🔄 Refresh", callback_data="cl_buy")],
                    [ui.premium_button(text="⬅️ Menu", callback_data="cl_home")],
                ]),
            )
        account = self.user_doc(from_user)
        pages = max(1, (len(rows) + ui.COUNTRY_PAGE - 1) // ui.COUNTRY_PAGE)
        page = max(0, min(page, pages - 1))
        await self.show(target, ui.buy_text(rows, page, account),
                        ui.countries_markup(rows, page, account))


    # ===================== servers =====================
    async def render_servers(self, target, from_user) -> None:
        """Server picker — Server 1 follows the main bot's switch live."""
        account = self.user_doc(from_user)
        active = self.server1_active()
        await self.show(target, ui.servers_text(active, account), ui.servers_markup(active))

    async def render_server1(self, target, from_user, page: int) -> None:
        account = self.user_doc(from_user)
        if not self.server1_active():
            return await self.show(target, ui.server_off_text(1), ui.servers_markup(False))
        rows = await asyncio.to_thread(self.server1_rows)
        if not rows:
            return await self.show(
                target,
                "<h2>📭 Out of Stock</h2>"
                "<blockquote>No country is stocked on Server 1 right now.</blockquote>",
                InlineKeyboardMarkup(inline_keyboard=[
                    [ui.premium_button(text="🔄 Refresh", callback_data="cl_srv:1")],
                    [ui.premium_button(text="⬅️ Servers", callback_data="cl_buy")],
                ]),
            )
        pages = max(1, (len(rows) + ui.COUNTRY_PAGE - 1) // ui.COUNTRY_PAGE)
        page = max(0, min(page, pages - 1))
        await self.show(target, ui.buy_text(rows, page, account, server=1),
                        ui.countries_markup(rows, page, account, server=1))

    async def buy_server1(self, cq: CallbackQuery, country: str) -> None:
        """Charge the clone wallet and hand over one store account."""
        user_id = cq.from_user.id
        if self.settings().get("maintenance"):
            return await cq.answer("🛠 The shop is in maintenance.", show_alert=True)
        if not self.server1_active():
            return await cq.answer("⚠️ Server 1 is under maintenance right now.",
                                   show_alert=True)
        rows = await asyncio.to_thread(self.server1_rows)
        row = next((r for r in rows if r["name"].lower() == str(country).lower()), None)
        if not row:
            return await cq.answer("This country is sold out right now.", show_alert=True)
        price = float(row["price"])
        debit = self.users.update_one(
            {"_id": user_id, "balance": {"$gte": price}},
            {"$inc": {"balance": -price}},
        )
        if not getattr(debit, "modified_count", 0):
            return await cq.answer("❌ Balance too low — please recharge first.",
                                   show_alert=True)
        await cq.answer("⏳ Reserving your account…")
        number_doc = await asyncio.to_thread(s1_stock.claim_number, self.db, row["name"])
        if not number_doc:
            self.users.update_one({"_id": user_id}, {"$inc": {"balance": price}})
            await self.notify_owner(
                "<h2>⚠️ Server 1 Sale Failed</h2>"
                "<blockquote>"
                f"👤 <code>{user_id}</code><br>"
                f"🌍 {ui._esc(row['name'])}<br>"
                "💬 No unused number left — add more with <code>/add</code>."
                "</blockquote><p>The balance was refunded automatically.</p>"
            )
            return await cq.answer("⚠️ Just sold out — your balance was refunded.",
                                   show_alert=True)
        number = str(number_doc.get("number") or "").strip()
        fresh = self.users.find_one({"_id": user_id}) or {}
        order = {
            "_id": f"{self.slot}-{int(time.time() * 1000)}",
            "user_id": user_id,
            "username": cq.from_user.username or "",
            "country": row["name"],
            "country_code": row["name"],
            "number": number,
            "price": price,
            "status": "purchased",
            "server": "s1",
            "created_at": ui_time(),
            "public_logged": False,
            "source": "clone",
        }
        try:
            self.orders.insert_one(dict(order))
        except Exception as exc:
            logger.error("clone %s server1 order insert failed: %r", self.slot, exc)

        await self.show(
            cq.message,
            "<h2>✅ Number Purchased — Server 1 (Main Server)</h2>"
            "<blockquote>"
            f"🌍 <b>Country:</b> {ui._esc(row['name'])}<br>"
            f"📞 <b>Number:</b> <code>+{ui._esc(number.lstrip('+'))}</code><br>"
            f"🏷️ <b>Price Paid:</b> <code>{money(price)}</code><br>"
            f"💰 <b>Balance:</b> <code>{ui.display_money(fresh, fresh.get('balance'))}</code>"
            "</blockquote>"
            "<p>👇 <i>Log in to Telegram with this number, then tap Get Code:</i></p>",
            InlineKeyboardMarkup(inline_keyboard=[
                [ui.premium_button(text="📩 Get Code",
                                   callback_data=f"cl_code:{order['_id']}"),
                 ui.premium_button(text="📋 Copy Number",
                                   copy_text=CopyTextButton(text=f"+{number.lstrip('+')}"))],
                [ui.premium_button(text="⬅️ Servers", callback_data="cl_buy")],
            ]),
        )
        await self.notify_owner(
            "<h2>🛒 New Purchase — Server 1 (Main Server)</h2>"
            "<blockquote>"
            f"👤 <b>User:</b> @{ui._esc(order['username'] or 'N/A')} · "
            f"<code>{user_id}</code><br>"
            f"🌍 <b>Country:</b> {ui._esc(order['country'])}<br>"
            f"📞 <b>Number:</b> <code>+{ui._esc(number.lstrip('+'))}</code><br>"
            f"🏷️ <b>Price:</b> <code>{money(price)}</code>"
            "</blockquote>"
        )

    # ===================== lifecycle =====================
    async def start(self) -> None:
        try:
            await self.bot.delete_webhook(drop_pending_updates=True)
        except Exception as exc:
            logger.warning("clone %s webhook reset failed: %r", self.slot, exc)
        try:
            me = await self.bot.get_me()
            self.bot_title = str(getattr(me, "first_name", "") or self.bot_title)
            self.username = str(getattr(me, "username", "") or self.username)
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
        """Short “Bot Restarted Successfully” to the owner after a restart.

        The very first start of a fresh clone stays silent — the main bot has
        just told the owner that his clone is ready.
        """
        try:
            first = not bool(self.settings().get("started_once"))
            if first:
                update_clone_settings(self.settings_doc, started_once=True)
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


# ===================== helpers used by the handlers =====================
def ui_time():
    from clone_core import _now
    return _now()


def redeem_gift_code(users, settings_doc, user_id: int, code: str) -> float:
    """Redeem one single-use gift code stored by the owner (``gift_codes``)."""
    code = str(code or "").strip().upper()
    if not code or len(code) > 64:
        return 0.0
    try:
        doc = settings_doc.find_one({"_id": f"gift:{code}"})
    except Exception:
        doc = None
    if not doc or doc.get("used_by"):
        return 0.0
    try:
        amount = float(doc.get("amount") or 0)
    except (TypeError, ValueError):
        return 0.0
    if amount <= 0:
        return 0.0
    settings_doc.update_one({"_id": f"gift:{code}"},
                            {"$set": {"used_by": int(user_id), "used_at": ui_time()}})
    credit_balance(users, user_id, amount)
    return amount
