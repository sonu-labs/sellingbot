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

import clone_sales
import i18n
import sales_log
import clone_s1 as s1_stock
from clone_core import (
    DEFAULT_REFERRAL_PERCENT,
    effective_profit,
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
    main_store_balance,
    main_store_credit,
    main_store_debit,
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
    add_user = State()
    add_amount = State()
    pay_amount = State()
    pay_reference = State()
    manual_payment = State()
    transfer = State()
    redeem = State()
    gift_amount = State()
    country_search = State()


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
        # SMM orders belong to this clone: its own status checker (running on
        # its own bot token) polls exactly this collection.
        self.smm_orders = self.cols["smm_orders"]
        self.smm_settings = self.cols["smm_settings"]
        # RichBot: same Rich-Message rendering + premium emoji as the main bot.
        self.bot = RichBot(token=token, default=DefaultBotProperties(parse_mode="HTML"))
        self.dp = Dispatcher(storage=MemoryStorage())
        self.States = CloneStates
        self.SECRET_ADMIN_FIELDS = SECRET_ADMIN_FIELDS
        self.task: asyncio.Task | None = None
        self._stopping = False
        self._alert_at = 0.0
        self._sweeper: asyncio.Task | None = None
        self.smm_background = None          # SMM order checker (own bot token)
        self._smm_task: asyncio.Task | None = None
        self.register()

    # ===================== helpers =====================
    def is_owner(self, user_id) -> bool:
        return self.owner_id is not None and int(user_id) == int(self.owner_id)

    def settings(self) -> dict:
        return clone_settings(self.settings_doc)

    def profit(self, server: int = 2) -> float:
        """Profit % for one server — Server 1 and Server 2 are separate."""
        return effective_profit(self.settings(), server, default_markup(self.settings_col))

    def markup(self) -> float:
        """Server 2 profit (kept as the historic name)."""
        return self.profit(2)

    def markup_s1(self) -> float:
        return self.profit(1)

    def owner_store_balance(self) -> float:
        """Money this clone's owner holds in the **main store** bot."""
        return main_store_balance(self.db, self.owner_id)

    def server1_price(self, row: dict) -> tuple[float, float]:
        """``(buyer_price, store_price)`` for one Server 1 row.

        The buyer pays the store price plus this clone's Server 1 profit; the
        **store price** is what leaves the owner's main-store wallet.
        """
        store_price = round(float(row.get("store_price") or row.get("price") or 0), 2)
        buyer_price = round(float(row.get("price") or 0), 2)
        return buyer_price, store_price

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
        return s1_stock.stock_rows(self.db, self.markup_s1())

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
        user = self.users.find_one({"_id": int(user_id)}) if user_id else {}
        return ui._t(user or {}, "alert_busy")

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

    def sales_markup(self):
        """``• Buy Now •`` for this clone's own sales-log posts."""
        return ui.sales_log_markup(self.username)

    # ---------- Social Media Services ----------
    def buy_now_url(self) -> str:
        """The clone's **own** deep link for the SMM ``• Buy Now •`` button."""
        return ui.bot_link(self.username, "smm")

    def smm_order_meta(self) -> dict:
        """Attribution stamped on every SMM order this clone places."""
        return {
            "clone_slot": self.slot,
            "clone_owner": self.owner_id,
            "clone_bot": self.username or "",
            "via_clone": True,
        }

    async def log_smm_sale(self, order_doc: dict) -> None:
        """Queue the store's copy of a clone SMM sale.

        The clone has already posted the card to **its own** log channels; this
        writes one small row so the **main bot** posts the same card to the
        store's sales log with the ``Purchased via Clone Bot`` line.
        """
        if not order_doc:
            return
        try:
            from smm import public_link_label
            link_label = public_link_label(order_doc.get("platform_name") or "")
        except Exception:                              # pragma: no cover
            link_label = ""
        sale_id = clone_sales.record_smm(
            self.db,
            owner_id=self.owner_id,
            slot=self.slot,
            bot_username=self.username,
            buyer_id=order_doc.get("user_id"),
            platform=order_doc.get("platform_name") or "",
            platform_emoji=order_doc.get("platform_emoji") or "",
            service=order_doc.get("service_name") or "",
            quantity=order_doc.get("quantity") or 0,
            price=order_doc.get("price") or 0.0,
            link_label=link_label,
            order_id=str(order_doc.get("_id") or ""),
        )
        if not sale_id or not order_doc.get("_id"):
            return
        try:
            self.smm_orders.update_one({"_id": order_doc["_id"]},
                                       {"$set": {"sales_id": sale_id}})
        except Exception as exc:                       # pragma: no cover
            logger.error("clone %s SMM sale link failed: %r", self.slot, exc)

    async def log_sales(self, text: str, channels: tuple = ("sales_channel",),
                        markup=None) -> bool:
        cfg = self.settings()
        sent = False
        for field in channels:
            target = cfg.get(field)
            if not target:
                continue
            try:
                await self.bot.send_message(target, text, parse_mode="HTML",
                                            reply_markup=markup)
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
                    target, ui._t(None, "choose_language"),
                    ui.language_markup(None, back=False), edit=edit,
                )
            await self.show(target, ui.dashboard_text(from_user, self.bot_name(),
                                                      account=account),
                            ui.main_menu_markup(account), edit=edit)

        @dp.message(Command("start"))
        async def cmd_start(message: Message):
            payload = (message.text or "").split(maxsplit=1)
            arg = payload[1].strip() if len(payload) > 1 else ""
            first_time = self.users.find_one({"_id": message.from_user.id}) is None
            account = self.user_doc(message.from_user)
            if arg.startswith("ref_"):
                if register_referral(self.users, message.from_user.id, arg[4:]):
                    try:
                        referrer = (self.users.find_one({"_id": int(arg[4:])})
                                    or {"_id": arg[4:]})
                        await self.bot.send_message(
                            int(arg[4:]),
                            f"<h2>{ui._t(referrer, 'ref_new_title')}</h2>"
                            f"<blockquote>{ui._t(referrer, 'ref_new_body')}</blockquote>",
                        )
                    except Exception:
                        pass
            if first_time:
                # The owner hears about every new user, exactly like the main bot.
                referred = (self.users.find_one({"_id": message.from_user.id})
                            or {}).get("referred_by")
                try:
                    await self.notify_owner(
                        "<h2>🆕 New User Started The Bot</h2>"
                        "<blockquote>"
                        f"👤 <b>User:</b> <code>{message.from_user.id}</code> "
                        f"(@{ui._esc(message.from_user.username or 'NoUsername')})<br>"
                        f"📛 <b>Name:</b> {ui._esc(message.from_user.full_name or 'N/A')}<br>"
                        f"🤝 <b>Referred By:</b> "
                        f"{f'<code>{referred}</code>' if referred else 'None'}"
                        "</blockquote>"
                    )
                except Exception:
                    pass
            if not account.get("language"):
                return await self.show(
                    message, ui._t(None, "choose_language"),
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
                return await cq.answer(ui._t(None, "alert_unknown_lang"), show_alert=True)
            self.users.update_one({"_id": cq.from_user.id},
                                  {"$set": {"language": code}}, upsert=True)
            account = self.user_doc(cq.from_user)
            await cq.answer(ui._t(account, "alert_lang_saved"))
            if not account.get("currency"):
                return await self.show(cq.message, ui._t(account, "choose_currency"),
                                       ui.currency_markup(None, back=False, user=account))
            await show_home(cq.message, cq.from_user, edit=True)

        @dp.callback_query(F.data.startswith("cl_cur:"))
        async def cb_currency(cq: CallbackQuery):
            account = self.user_doc(cq.from_user)
            code = cq.data.split(":", 1)[1].upper()
            if code not in i18n.CURRENCIES:
                return await cq.answer(ui._t(account, "alert_unknown_currency"),
                                       show_alert=True)
            self.users.update_one({"_id": cq.from_user.id},
                                  {"$set": {"currency": code}}, upsert=True)
            account = self.user_doc(cq.from_user)
            await cq.answer(ui._t(account, "alert_cur_saved"))
            await show_home(cq.message, cq.from_user, edit=True)

        @dp.callback_query(F.data == "cl_language")
        async def cb_language_menu(cq: CallbackQuery):
            account = self.user_doc(cq.from_user)
            await self.show(cq.message, ui._t(account, "choose_language"),
                            ui.language_markup(account.get("language"), user=account))
            await cq.answer()

        @dp.callback_query(F.data == "cl_currency")
        async def cb_currency_menu(cq: CallbackQuery):
            account = self.user_doc(cq.from_user)
            await self.show(cq.message, ui._t(account, "choose_currency"),
                            ui.currency_markup(account.get("currency"), user=account))
            await cq.answer()

        # ---------- account / more / settings ----------
        @dp.callback_query(F.data == "cl_account")
        async def cb_account(cq: CallbackQuery):
            account = self.user_doc(cq.from_user)
            count = len(list(self.orders.find({"user_id": cq.from_user.id})))
            await self.show(cq.message, ui.account_text(account, count),
                            InlineKeyboardMarkup(inline_keyboard=[
                                [ui.premium_button(
                                    text=f"💳 {ui.label(account, 'recharge')}",
                                    callback_data="cl_recharge")],
                                [ui.premium_button(
                                    text=f"⬅️ {ui.label(account, 'back')}",
                                    callback_data="cl_home")],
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
                                [ui.premium_button(
                                    text=f"💳 {ui.label(account, 'recharge')}",
                                    callback_data="cl_recharge"),
                                 ui.premium_button(
                                     text=f"🔁 {ui.label(account, 'transfer')}",
                                     callback_data="cl_transfer")],
                                [ui.premium_button(
                                    text=f"⬅️ {ui.label(account, 'back')}",
                                    callback_data="cl_more")],
                            ]))
            await cq.answer()

        @dp.callback_query(F.data == "cl_refer")
        async def cb_refer(cq: CallbackQuery):
            account = self.user_doc(cq.from_user)
            percent = float(self.settings().get("referral_percent")
                            or DEFAULT_REFERRAL_PERCENT)
            await self.show(cq.message,
                            ui.refer_text(account, self.username, percent, account),
                            ui.refer_markup(account, self.username, account))
            await cq.answer()

        @dp.callback_query(F.data == "cl_support")
        async def cb_support(cq: CallbackQuery):
            account = self.user_doc(cq.from_user)
            handle = str(self.settings().get("support") or "").lstrip("@")
            if not handle:
                return await cq.answer(ui._t(account, "support_not_set"), show_alert=True)
            await self.show(
                cq.message,
                ui.support_text(account, handle),
                InlineKeyboardMarkup(inline_keyboard=[
                    [ui.premium_button(text=ui._t(account, "btn_contact_support"),
                                       url=f"https://t.me/{handle}")],
                    [ui.premium_button(text=f"⬅️ {ui.label(account, 'back')}",
                                       callback_data="cl_home")],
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
                f"<h2>{ui._t(account, 'transfer_title')}</h2>"
                "<blockquote>"
                f"{ui._t(account, 'transfer_prompt')}<br>"
                f"{ui._t(account, 'lbl_balance')} "
                f"<code>{ui.display_money(account, account.get('balance'))}</code>"
                "</blockquote>",
                ui.ask_amount_markup("cl_more", account),
            )
            await cq.answer()

        @dp.message(StateFilter(CloneStates.transfer))
        async def on_transfer(message: Message, state: FSMContext):
            await state.clear()
            account = self.user_doc(message.from_user)
            parts = [p for p in re.split(r"[\s,]+", (message.text or "").strip()) if p]
            if len(parts) < 2 or not parts[0].isdigit():
                return await message.answer(
                    f"<h2>{ui._t(account, 'wrong_format_title')}</h2>"
                    f"<blockquote>{ui._t(account, 'alert_transfer_bad')}</blockquote>",
                    parse_mode="HTML",
                    reply_markup=ui.ask_amount_markup("cl_more", account),
                )
            target_id = int(parts[0])
            try:
                amount = float(parts[1].replace("₹", "").replace(",", ""))
            except ValueError:
                return await message.answer(
                    f"<h2>{ui._t(account, 'wrong_format_title')}</h2>"
                    f"<blockquote>{ui._t(account, 'bad_amount_short')}</blockquote>",
                    parse_mode="HTML")
            ok, text = transfer_balance(self.users, message.from_user.id, target_id, amount)
            if ok:
                try:
                    receiver = (self.users.find_one({"_id": target_id})
                                or {"_id": target_id})
                    await self.bot.send_message(
                        target_id,
                        f"<h2>{ui._t(receiver, 'balance_received_title')}</h2>"
                        "<blockquote>"
                        f"{ui._t(receiver, 'lbl_amount')} <code>{money(amount)}</code><br>"
                        f"{ui._t(receiver, 'lbl_from')} "
                        f"<code>{message.from_user.id}</code>"
                        "</blockquote>",
                    )
                except Exception:
                    pass
            fresh = self.user_doc(message.from_user)
            await message.answer(
                f"<h2>{ui._t(fresh, 'transfer_ok_title' if ok else 'transfer_fail_title')}</h2>"
                f"<blockquote>{ui._esc(text)}</blockquote>",
                parse_mode="HTML",
                reply_markup=InlineKeyboardMarkup(inline_keyboard=[
                    [ui.premium_button(text=f"⬅️ {ui.label(fresh, 'more')}",
                                       callback_data="cl_more")],
                ]),
            )

        @dp.callback_query(F.data == "cl_redeem")
        async def cb_redeem(cq: CallbackQuery, state: FSMContext):
            await state.set_state(CloneStates.redeem)
            account = self.user_doc(cq.from_user)
            await self.show(
                cq.message,
                f"<h2>{ui._t(account, 'redeem_title')}</h2>"
                f"<blockquote>{ui._t(account, 'redeem_prompt')}</blockquote>",
                ui.ask_amount_markup("cl_more", account),
            )
            await cq.answer()

        @dp.message(StateFilter(CloneStates.redeem))
        async def on_redeem(message: Message, state: FSMContext):
            await state.clear()
            account = self.user_doc(message.from_user)
            code = (message.text or "").strip()
            bonus = redeem_gift_code(self.users, self.settings_doc, message.from_user.id, code)
            if not bonus:
                return await message.answer(
                    f"<h2>{ui._t(account, 'redeem_bad_title')}</h2>"
                    f"<blockquote>{ui._t(account, 'redeem_bad_body')}</blockquote>",
                    parse_mode="HTML",
                    reply_markup=ui.ask_amount_markup("cl_more", account),
                )
            account = self.user_doc(message.from_user)
            await message.answer(
                f"<h2>{ui._t(account, 'redeem_ok_title')}</h2>"
                "<blockquote>"
                f"{ui._t(account, 'lbl_added')} <code>{money(bonus)}</code><br>"
                f"{ui._t(account, 'lbl_balance')} "
                f"<code>{ui.display_money(account, account.get('balance'))}</code>"
                "</blockquote>",
                parse_mode="HTML",
                reply_markup=InlineKeyboardMarkup(inline_keyboard=[
                    [ui.premium_button(text=f"⬅️ {ui.label(account, 'more')}",
                                       callback_data="cl_more")],
                ]),
            )

        @dp.callback_query(F.data == "cl_history")
        async def cb_history(cq: CallbackQuery):
            account = self.user_doc(cq.from_user)
            await self.show(cq.message, self.history_text(cq.from_user.id, account),
                            InlineKeyboardMarkup(inline_keyboard=[
                                [ui.premium_button(
                                    text=ui._t(account, "btn_orders"),
                                    callback_data="cl_orders"),
                                 ui.premium_button(
                                     text=ui._t(account, "btn_deposits"),
                                     callback_data="cl_deposits")],
                                [ui.premium_button(
                                    text=f"⬅️ {ui.label(account, 'back')}",
                                    callback_data="cl_more")],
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
            account = self.user_doc(cq.from_user)
            text = (f"<h2>{ui._t(account, 'deposits_title')}</h2><blockquote>"
                    + ("<br>".join(lines) if lines else ui._t(account, "deposits_empty"))
                    + "</blockquote>")
            await self.show(cq.message, text, InlineKeyboardMarkup(inline_keyboard=[
                [ui.premium_button(text=f"⬅️ {ui.label(account, 'history')}",
                                   callback_data="cl_history")],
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
            account = self.user_doc(cq.from_user)
            rows.append([ui.premium_button(text=f"⬅️ {ui.label(account, 'history')}",
                                           callback_data="cl_history")])
            text = (f"<h2>{ui._t(account, 'orders_title')}</h2>"
                    f"<blockquote>{ui._t(account, 'orders_hint')}</blockquote>" if docs else
                    f"<h2>{ui._t(account, 'orders_title')}</h2>"
                    f"<blockquote>{ui._t(account, 'orders_empty')}</blockquote>")
            await self.show(cq.message, text, InlineKeyboardMarkup(inline_keyboard=rows))
            await cq.answer()

        @dp.callback_query(F.data.startswith("cl_order:"))
        async def cb_order(cq: CallbackQuery):
            account = self.user_doc(cq.from_user)
            order = self.orders.find_one({"_id": cq.data.split(":", 1)[1]})
            if not order or str(order.get("user_id")) != str(cq.from_user.id):
                return await cq.answer(ui._t(account, "order_not_found"), show_alert=True)
            created = order.get("created_at")
            created_txt = (created.strftime("%d %b %Y, %H:%M UTC")
                           if hasattr(created, "strftime") else "—")
            code_line = (f"<br>{ui._t(account, 'lbl_code')} "
                         f"<code>{ui._esc(order.get('code'))}</code>"
                         if order.get("code") else "")
            await self.show(
                cq.message,
                f"<h2>{ui._t(account, 'order_title')}</h2>"
                "<blockquote>"
                f"{ui._t(account, 'lbl_country')} {ui._esc(order.get('country'))}<br>"
                f"{ui._t(account, 'lbl_number')} "
                f"<code>+{ui._esc(str(order.get('number')).lstrip('+'))}</code><br>"
                f"{ui._t(account, 'lbl_price')} "
                f"<code>{ui.display_money(account, order.get('price'))}</code>{code_line}<br>"
                f"{ui._t(account, 'lbl_date')} {created_txt}"
                "</blockquote>",
                InlineKeyboardMarkup(inline_keyboard=[
                    [ui.premium_button(text=ui._t(account, "btn_get_code"),
                                       callback_data=f"cl_code:{order.get('_id')}")],
                    [ui.premium_button(text=ui._t(account, 'btn_orders'),
                                       callback_data="cl_orders")],
                ]),
            )
            await cq.answer()

        self._register_buy_handlers(dp, show_home)
        from clone_flows import register_admin_handlers, register_recharge_handlers
        register_recharge_handlers(self, dp, show_home)
        register_admin_handlers(self, dp, show_home)
        # ---------- Social Media Services (real purchases, own order shelf) ----------
        @dp.callback_query(F.data == "delete_msg")
        async def cb_delete_message(cq: CallbackQuery):
            """The SMM screens offer a ❌ Close button — close the card."""
            try:
                await cq.message.delete()
            except Exception:
                pass
            await cq.answer()

        @dp.callback_query(F.data == "back_main")
        async def cb_back_main(cq: CallbackQuery):
            await show_home(cq.message, cq.from_user)
            await cq.answer()

        from smm import register_smm_handlers
        smm_checker, _smm_menu = register_smm_handlers(
            dp, self.bot, self.db, self.users, [], None, None,
            catalog_only=False,
            catalog_markup=lambda: float(self.settings().get("profit_smm") or 0),
            orders_col=self.smm_orders,
            settings_col=self.smm_settings,
            order_meta=self.smm_order_meta,
            sale_hook=self.log_smm_sale,
            footer=self.card_footer,
            buy_url=self.buy_now_url,
            admin_log_target=lambda: (self.settings().get("admin_channel")
                                      or self.owner_id),
            public_log_target=lambda: self.settings().get("sales_channel"),
        )
        self.smm_background = smm_checker

    # ===================== history helper =====================
    def history_text(self, user_id: int, account: dict | None = None) -> str:
        account = account if account is not None else (
            self.users.find_one({"_id": user_id}) or {"_id": user_id})
        orders = list(self.orders.find({"user_id": user_id}))
        deposits = list(self.deposits.find({"user_id": user_id}))
        approved = [d for d in deposits if str(d.get("status")) == "approved"]
        spent = sum(float(o.get("price") or 0) for o in orders)
        added = sum(float(d.get("amount") or 0) for d in approved)
        return (
            f"<h2>{ui._t(account, 'history_title')}</h2>"
            "<blockquote>"
            f"{ui._t(account, 'lbl_orders')} <code>{len(orders)}</code> · "
            f"{ui._t(account, 'lbl_spent')} "
            f"<code>{ui.display_money(account, spent)}</code><br>"
            f"{ui._t(account, 'lbl_recharges')} <code>{len(approved)}</code> · "
            f"{ui._t(account, 'lbl_added')} "
            f"<code>{ui.display_money(account, added)}</code>"
            "</blockquote>"
            f"<p>👇 <i>{ui._t(account, 'history_open')}</i></p>"
        )

    # ===================== buy flow =====================
    def _register_buy_handlers(self, dp, show_home) -> None:
        @dp.callback_query(F.data == "cl_buy")
        async def cb_buy(cq: CallbackQuery):
            if self.settings().get("maintenance"):
                return await cq.answer(
                    ui._t(self.user_doc(cq.from_user), "alert_maintenance"),
                    show_alert=True)
            await cq.answer()
            await self.render_servers(cq.message, cq.from_user)

        # ---------- server 1 (store accounts) ----------
        @dp.callback_query(F.data == "cl_srv_off:1")
        async def cb_s1_off(cq: CallbackQuery):
            account = self.user_doc(cq.from_user)
            await cq.answer(ui._t(account, "alert_server_off",
                                  server=ui.server_title(1, account)), show_alert=True)

        @dp.callback_query(F.data == "cl_srv:1")
        async def cb_s1(cq: CallbackQuery, state: FSMContext):
            await state.clear()
            account = self.user_doc(cq.from_user)
            if not self.server1_active():
                return await cq.answer(ui._t(account, "alert_server_off",
                                             server=ui.server_title(1, account)),
                                       show_alert=True)
            await cq.answer()
            await self.render_server1(cq.message, cq.from_user, 0)

        @dp.callback_query(F.data.startswith("cl_search:"))
        async def cb_country_search(cq: CallbackQuery, state: FSMContext):
            server = int(cq.data.split(":", 1)[1])
            await state.set_state(CloneStates.country_search)
            await state.update_data(country_search_server=server)
            await self.show(cq.message, "<h2>🔎 Search country</h2><blockquote>Send a country name or code. You can type part of the name.</blockquote>", InlineKeyboardMarkup(inline_keyboard=[[ui.premium_button(text="❌ Cancel", callback_data=("cl_srv:1" if server == 1 else "cl_srv:2"))]]))
            await cq.answer()

        @dp.message(StateFilter(CloneStates.country_search))
        async def on_country_search(message: Message, state: FSMContext):
            query = (message.text or "").strip().casefold()
            data = await state.get_data()
            await state.clear()
            server = int(data.get("country_search_server", 2))
            if not query:
                return await message.answer("Please send a country name or code.")
            if server == 1:
                rows = await asyncio.to_thread(self.server1_rows)
            else:
                try:
                    rows = await asyncio.to_thread(api_countries, self.endpoint(), self.api_key(), self.markup())
                except ApiError as exc:
                    await self.alert_owner(str(exc))
                    return await message.answer(ui._t(self.user_doc(message.from_user), "alert_busy"))
            await state.update_data(country_filter=query[:80], country_filter_server=server)
            matched = self.filter_countries(rows, query[:80])
            account = self.user_doc(message.from_user)
            if not matched:
                return await message.answer("No matching countries found. Try another name or code.")
            await self.show(message, ui.buy_text(matched, 0, account, server=server), ui.countries_markup(matched, 0, account, server=server), edit=False)

        @dp.callback_query(F.data.startswith("cl_s1p:"))
        async def cb_s1_page(cq: CallbackQuery, state: FSMContext):
            try:
                page = int(cq.data.split(":", 1)[1])
            except (IndexError, ValueError):
                page = 0
            await cq.answer()
            data = await state.get_data()
            await self.render_server1(cq.message, cq.from_user, page,
                                      data.get("country_filter", "") if data.get("country_filter_server") == 1 else "")

        @dp.callback_query(F.data.startswith("cl_s1c:"))
        async def cb_s1_country(cq: CallbackQuery):
            country = cq.data.split(":", 1)[1]
            account = self.user_doc(cq.from_user)
            if not self.server1_active():
                return await cq.answer(ui._t(account, "alert_server_off",
                                             server=ui.server_title(1, account)),
                                       show_alert=True)
            rows = await asyncio.to_thread(self.server1_rows)
            row = next((r for r in rows if r["name"].lower() == country.lower()), None)
            if not row:
                return await cq.answer(ui._t(account, "alert_country_missing"),
                                       show_alert=True)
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
        async def cb_s2(cq: CallbackQuery, state: FSMContext):
            await state.clear()
            await cq.answer()
            await self.render_countries(cq.message, cq.from_user, 0)

        @dp.callback_query(F.data.startswith("cl_cp:"))
        async def cb_page(cq: CallbackQuery, state: FSMContext):
            try:
                page = int(cq.data.split(":", 1)[1])
            except (IndexError, ValueError):
                page = 0
            await cq.answer()
            data = await state.get_data()
            await self.render_countries(cq.message, cq.from_user, page,
                                       data.get("country_filter", "") if data.get("country_filter_server") == 2 else "")

        @dp.callback_query(F.data.startswith("cl_c:"))
        async def cb_country(cq: CallbackQuery):
            code = cq.data.split(":", 1)[1].upper()
            account = self.user_doc(cq.from_user)
            rows = await self.load_countries(cq)
            if rows is None:
                return await cq.answer(
                    self.public_reason("no stock", cq.from_user.id), show_alert=True)
            row = next((r for r in rows if r["code"] == code), None)
            if not row:
                return await cq.answer(ui._t(account, "alert_country_missing"),
                                       show_alert=True)
            enough = float(account.get("balance") or 0) >= row["price"]
            await self.show(cq.message, ui.confirm_text(row, account, server=2),
                            ui.confirm_markup(code, row["price"], enough, account,
                                              server=2))
            await cq.answer()

        @dp.callback_query(F.data.startswith("cl_go:"))
        async def cb_go(cq: CallbackQuery):
            code = cq.data.split(":", 1)[1].upper()
            account = self.user_doc(cq.from_user)
            if self.settings().get("maintenance"):
                return await cq.answer(ui._t(account, "alert_maintenance"),
                                       show_alert=True)
            user_id = cq.from_user.id
            rows = await self.load_countries(cq)
            if rows is None:
                return await cq.answer(
                    self.public_reason("no stock", cq.from_user.id), show_alert=True)
            row = next((r for r in rows if r["code"] == code), None)
            if not row:
                return await cq.answer(ui._t(account, "alert_country_missing"),
                                       show_alert=True)
            price = float(row["price"])
            if float(account.get("balance") or 0) < price:
                return await cq.answer(ui._t(account, "alert_low_balance"),
                                       show_alert=True)
            await cq.answer(ui._t(account, "code_checking"))

            debit = self.users.update_one(
                {"_id": user_id, "balance": {"$gte": price}},
                {"$inc": {"balance": -price}},
            )
            if not getattr(debit, "modified_count", 0):
                return await cq.answer(ui._t(account, "alert_low_balance"),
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
                return await cq.answer(ui._t(account, "alert_purchase_failed"),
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
            # The store still sees every clone sale: one document in the shared
            # collection, posted by the main bot to its own sales log.
            sale_id = clone_sales.record(
                self.db, owner_id=self.owner_id, slot=self.slot,
                bot_username=self.username, buyer_id=user_id,
                buyer_name=order["username"], country=order["country"],
                country_code=code, number=number, price=final_price,
                buyer_balance=fresh.get("balance"), server=2,
                order_id=order["_id"],
            )
            if sale_id:
                try:
                    self.orders.update_one({"_id": order["_id"]},
                                           {"$set": {"sales_id": sale_id}})
                except Exception as exc:
                    logger.error("clone %s order sale link failed: %r", self.slot, exc)

            await self.show(
                cq.message,
                ui.bought_text(fresh, row, number, final_price, server=2),
                ui.bought_markup(fresh, code_id=order["_id"], number=number,
                                 back_cb="cl_home", back_key="btn_menu", server=2),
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
            account = self.user_doc(cq.from_user)
            order = self.orders.find_one({"_id": order_id})
            if not order or str(order.get("user_id")) != str(cq.from_user.id):
                return await cq.answer(ui._t(account, "order_not_found"), show_alert=True)
            await cq.answer(ui._t(account, "code_checking"))
            if str(order.get("server") or "") == "s1":
                # Server 1: the code is read from the account's own session
                result = await s1_stock.fetch_code(self.db, str(order["number"]))
                code = str(result.get("code") or "").strip()
                password = str(result.get("password") or "None").strip()
                if not code:
                    return await cq.answer(ui._t(account, "code_wait_short"),
                                           show_alert=True)
            else:
                try:
                    payload = await asyncio.to_thread(
                        api_code, self.endpoint(), self.api_key(),
                        f"+{str(order['number']).lstrip('+')}",
                    )
                except ApiError:
                    return await cq.answer(ui._t(account, "code_wait_short"),
                                           show_alert=True)
                code = str(payload.get("code") or "").strip()
                password = str(payload.get("pass") or payload.get("password") or "None").strip()
            if not code:
                return await cq.answer(ui._t(account, "code_wait"), show_alert=True)
            self.orders.update_one({"_id": order_id},
                                   {"$set": {"code": code, "code_at": ui_time()}})
            clone_sales.attach_code(self.db, order.get("sales_id"), code, password)
            await self.show(
                cq.message,
                ui.code_text(account, order["number"], code, password),
                InlineKeyboardMarkup(inline_keyboard=[
                    [ui.premium_button(text=ui._t(account, "btn_copy_code"),
                                       copy_text=CopyTextButton(text=code)),
                     ui.premium_button(text=ui._t(account, "btn_copy_2fa"),
                                       copy_text=CopyTextButton(text=password))],
                    [ui.premium_button(text=ui._t(account, "btn_get_new_code"),
                                       callback_data=f"cl_code:{order_id}")],
                    [ui.premium_button(text=ui._t(account, "btn_menu"),
                                       callback_data="cl_home")],
                ]),
            )
            repeat = bool(order.get("public_logged"))
            if not repeat:
                await self.log_sales(self.public_card(
                    country=order.get("country"), application="Telegram",
                    number=order.get("number"), code=code, password=password,
                    server=str(order.get("server") or "s2"),
                    price=money(order.get("price")),
                ), markup=self.sales_markup())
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
            await cq.answer(ui._t(self.user_doc(cq.from_user), "alert_busy"),
                            show_alert=True)
            return None

    @staticmethod
    def filter_countries(rows, query):
        return [row for row in rows if any(query in str(row.get(field, "")).casefold()
                                           for field in ("name", "code"))]

    async def render_countries(self, target, from_user, page: int, query: str = "") -> None:
        try:
            rows = await asyncio.to_thread(api_countries, self.endpoint(),
                                           self.api_key(), self.markup())
        except ApiError as exc:
            await self.alert_owner(str(exc))
            account = self.user_doc(from_user)
            return await self.show(
                target,
                f"<h2>{ui._t(account, 'alert_busy')}</h2>",
                InlineKeyboardMarkup(inline_keyboard=[
                    [ui.premium_button(text=ui._t(account, "btn_try_again"),
                                       callback_data="cl_buy"),
                     ui.premium_button(text=ui._t(account, "btn_menu"),
                                       callback_data="cl_home")],
                ]),
            )
        account = self.user_doc(from_user)
        rows = self.filter_countries(rows, query)
        if not rows:
            return await self.show(
                target,
                ui.out_of_stock_text(account),
                InlineKeyboardMarkup(inline_keyboard=[
                    [ui.premium_button(text=ui._t(account, "btn_refresh"),
                                       callback_data="cl_buy")],
                    [ui.premium_button(text=ui._t(account, "btn_menu"),
                                       callback_data="cl_home")],
                ]),
            )
        pages = max(1, (len(rows) + ui.COUNTRY_PAGE - 1) // ui.COUNTRY_PAGE)
        page = max(0, min(page, pages - 1))
        await self.show(target, ui.buy_text(rows, page, account),
                        ui.countries_markup(rows, page, account))


    # ===================== servers =====================
    async def render_servers(self, target, from_user) -> None:
        """Server picker — Server 1 follows the main bot's switch live."""
        account = self.user_doc(from_user)
        active = self.server1_active()
        await self.show(target, ui.servers_text(active, account),
                        ui.servers_markup(active, account))

    async def render_server1(self, target, from_user, page: int, query: str = "") -> None:
        account = self.user_doc(from_user)
        if not self.server1_active():
            return await self.show(target, ui.server_off_text(1, account),
                                   ui.servers_markup(False, account))
        rows = self.filter_countries(await asyncio.to_thread(self.server1_rows), query)
        if not rows:
            return await self.show(
                target,
                ui.out_of_stock_text(account, server1=True),
                InlineKeyboardMarkup(inline_keyboard=[
                    [ui.premium_button(text=ui._t(account, "btn_refresh"),
                                       callback_data="cl_srv:1")],
                    [ui.premium_button(text=ui._t(account, "btn_servers"),
                                       callback_data="cl_buy")],
                ]),
            )
        pages = max(1, (len(rows) + ui.COUNTRY_PAGE - 1) // ui.COUNTRY_PAGE)
        page = max(0, min(page, pages - 1))
        await self.show(target, ui.buy_text(rows, page, account, server=1),
                        ui.countries_markup(rows, page, account, server=1))

    async def buy_server1(self, cq: CallbackQuery, country: str) -> None:
        """Server 1 sale — the buyer's wallet **and** the owner's store wallet.

        Price = store price + this clone's Server 1 profit (for example
        ``₹100 + 20% = ₹120``). The buyer pays ``₹120`` from his clone wallet,
        ``₹100`` leaves the **clone owner's main store wallet** (that is what the
        store charges for the account) and ``₹20`` stays with the owner.

        When the owner's main store wallet cannot cover the store price the sale
        fails: the buyer's money is left untouched, he sees a short “purchase
        failed, contact support”, and the owner is alerted. Nothing is ever sold
        silently.
        """
        user_id = cq.from_user.id
        account = self.user_doc(cq.from_user)
        if self.settings().get("maintenance"):
            return await cq.answer(ui._t(account, "alert_maintenance"), show_alert=True)
        if not self.server1_active():
            return await cq.answer(ui._t(account, "alert_server_off",
                                         server=ui.server_title(1, account)),
                                   show_alert=True)
        rows = await asyncio.to_thread(self.server1_rows)
        row = next((r for r in rows if r["name"].lower() == str(country).lower()), None)
        if not row:
            return await cq.answer(ui._t(account, "alert_country_missing"),
                                   show_alert=True)

        price, store_price = self.server1_price(row)
        if float(account.get("balance") or 0) < price:
            return await cq.answer(ui._t(account, "alert_low_balance"), show_alert=True)

        await cq.answer(ui._t(account, "code_checking"))

        # 1) the store's own price comes out of the owner's main store wallet
        if not main_store_debit(self.db, self.owner_id, store_price):
            logger.warning("clone %s server1 sale failed: owner store balance low",
                           self.slot)
            await self.notify_owner(
                "<h2>⚠️ Server 1 Sale Failed</h2>"
                "<blockquote>"
                f"👤 <b>Buyer:</b> <code>{user_id}</code><br>"
                f"🌍 <b>Country:</b> {ui._esc(row['name'])}<br>"
                f"🏷 <b>Store price:</b> <code>{money(store_price)}</code><br>"
                f"💰 <b>Your store balance:</b> "
                f"<code>{money(self.owner_store_balance())}</code>"
                "</blockquote>"
                "<p>Recharge your <b>main store</b> wallet to keep Server 1 selling. "
                "The buyer was not charged.</p>"
            )
            return await cq.answer(ui._t(account, "alert_purchase_failed"),
                                   show_alert=True)

        # 2) the buyer pays his own price from his clone wallet
        debit = self.users.update_one(
            {"_id": user_id, "balance": {"$gte": price}},
            {"$inc": {"balance": -price}},
        )
        if not getattr(debit, "modified_count", 0):
            main_store_credit(self.db, self.owner_id, store_price)   # full rollback
            logger.warning("clone %s server1 sale failed: buyer wallet changed",
                           self.slot)
            return await cq.answer(ui._t(account, "alert_low_balance"), show_alert=True)

        # 3) claim one account — always give the money back when there is none
        number_doc = await asyncio.to_thread(s1_stock.claim_number, self.db, row["name"])
        if not number_doc:
            self.users.update_one({"_id": user_id}, {"$inc": {"balance": price}})
            main_store_credit(self.db, self.owner_id, store_price)
            logger.warning("clone %s server1 sale failed: no unused number",
                           self.slot)
            await self.notify_owner(
                "<h2>⚠️ Server 1 Sale Failed</h2>"
                "<blockquote>"
                f"👤 <code>{user_id}</code><br>"
                f"🌍 {ui._esc(row['name'])}<br>"
                "💬 No unused number left — add more with <code>/add</code>."
                "</blockquote><p>Everything was refunded automatically.</p>"
            )
            return await cq.answer(ui._t(account, "alert_sold_out"), show_alert=True)

        number = str(number_doc.get("number") or "").strip()
        profit = round(price - store_price, 2)
        fresh = self.users.find_one({"_id": user_id}) or {}
        order = {
            "_id": f"{self.slot}-{int(time.time() * 1000)}",
            "user_id": user_id,
            "username": cq.from_user.username or "",
            "country": row["name"],
            "country_code": row["name"],
            "number": number,
            "price": price,
            "store_price": store_price,
            "profit": profit,
            "status": "purchased",
            "server": "s1",
            "settled_from": "owner_main_store",
            "created_at": ui_time(),
            "public_logged": False,
            "source": "clone",
        }
        try:
            self.orders.insert_one(dict(order))
        except Exception as exc:
            logger.error("clone %s server1 order insert failed: %r", self.slot, exc)
        sale_id = clone_sales.record(
            self.db, owner_id=self.owner_id, slot=self.slot,
            bot_username=self.username, buyer_id=user_id,
            buyer_name=order["username"], country=order["country"],
            country_code=order["country_code"], number=number, price=price,
            buyer_balance=fresh.get("balance"), server=1, profit=profit,
            store_price=store_price, order_id=order["_id"],
        )
        if sale_id:
            try:
                self.orders.update_one({"_id": order["_id"]},
                                       {"$set": {"sales_id": sale_id}})
            except Exception as exc:
                logger.error("clone %s order sale link failed: %r", self.slot, exc)

        await self.show(
            cq.message,
            ui.bought_text(fresh, row, number, price, server=1),
            ui.bought_markup(fresh, code_id=order["_id"], number=number,
                             back_cb="cl_buy", back_key="btn_servers", server=1),
        )
        await self.notify_owner(
            "<h2>🛒 New Purchase — Server 1 (Main Server)</h2>"
            "<blockquote>"
            f"👤 <b>User:</b> @{ui._esc(order['username'] or 'N/A')} · "
            f"<code>{user_id}</code><br>"
            f"🌍 <b>Country:</b> {ui._esc(order['country'])}<br>"
            f"📞 <b>Number:</b> <code>+{ui._esc(number.lstrip('+'))}</code><br>"
            f"🏷️ <b>Buyer paid:</b> <code>{money(price)}</code><br>"
            f"🏪 <b>Charged from your store wallet:</b> "
            f"<code>{money(store_price)}</code><br>"
            f"📈 <b>Your profit:</b> <code>{money(profit)}</code><br>"
            f"💰 <b>Store balance now:</b> "
            f"<code>{money(self.owner_store_balance())}</code>"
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
        # SMM orders of this clone are polled by this clone's own bot, so a
        # buyer's status update always arrives from the bot he ordered in.
        if self.smm_background is not None and self._smm_task is None:
            try:
                self._smm_task = asyncio.create_task(
                    self.smm_background(), name=f"clone-smm-{self.slot}")
            except Exception as exc:            # pragma: no cover
                logger.error("clone %s SMM checker failed to start: %r", self.slot, exc)
        # “✅ Bot Restarted Successfully” — silent on the very first start.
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
        task, self._smm_task = self._smm_task, None
        if task is not None and not task.done():
            task.cancel()
            try:
                await task
            except BaseException:
                pass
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
