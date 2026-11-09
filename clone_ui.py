"""Clone store screens — every text and keyboard, in English.

The clone mirrors the main bot 1:1: the same Rich-HTML blocks (``<h2>``,
``<blockquote>``, ``<p>``), the same Premium emoji buttons, the same
language/currency preferences (``i18n``), and the same sectioned admin panel.

User side::

    ✈️ Buy Telegram Account
    💳 Recharge      | 👤 Account
    🎁 Refer & Earn  | ➕ More
    👨‍💻 Support

    More → 💸 Balance | 🔁 Transfer Balance
           🎟 Redeem  | 📑 History
           ⚙️ Settings

Owner side (``/admin`` inside the clone) is split into the same sections the
main bot uses: Business · API & Stock · Payments · Pricing · Settings ·
Statistics — each one a separate screen with its own buttons.
"""

from __future__ import annotations

import country_flags
import developer_api
import i18n
from clone_core import (
    COUNTRY_PAGE,
    DEFAULT_MIN_DEPOSIT,
    DEFAULT_REFERRAL_PERCENT,
    money,
)
from clone_pay import (
    FIELD_META,
    MIN_USDT,
    PROVIDER_ORDER,
    PROVIDERS,
    field_value,
    provider_ready,
)
from rich_messages import (
    API_DOCS_EMOJI_ID,
    NEXT_ARROW_EMOJI_ID,
    PREV_ARROW_EMOJI_ID,
    TELEGRAM_EMOJI_ID,
    UPI_EMOJI_ID,
    premium_button,
    safe_edit_or_send,  # noqa: F401  (re-exported for clone.py)
)
from aiogram.types import CopyTextButton, InlineKeyboardButton, InlineKeyboardMarkup

BRAND = "Store"


# ===================== labels =====================
def label(user: dict | None, key: str) -> str:
    """Translated label with a clean English fallback."""
    try:
        return i18n.tr(user, key)
    except Exception:                        # pragma: no cover
        return key


def display_money(user: dict | None, amount) -> str:
    try:
        return i18n.format_balance(user or {}, float(amount or 0))
    except Exception:                        # pragma: no cover
        return money(amount)


def user_name(user: dict | None, fallback: str = "there") -> str:
    data = user or {}
    name = str(data.get("first_name") or "").strip()
    if not name:
        handle = str(data.get("username") or "").strip()
        name = f"@{handle}" if handle else fallback
    return name


# ===================== user keyboards =====================
def main_menu_markup(user: dict | None = None) -> InlineKeyboardMarkup:
    user = user or {}
    rows = [
        [premium_button(text=f"✈️ {label(user, 'buy_tg')}", callback_data="cl_buy",
                        icon_custom_emoji_id=TELEGRAM_EMOJI_ID)],
        [
            premium_button(text=f"💳 {label(user, 'recharge')}", callback_data="cl_recharge",
                           icon_custom_emoji_id=UPI_EMOJI_ID),
            premium_button(text=f"👤 {label(user, 'account')}", callback_data="cl_account"),
        ],
        [
            premium_button(text=f"🎁 {label(user, 'refer')}", callback_data="cl_refer"),
            premium_button(text=f"➕ {label(user, 'more')}", callback_data="cl_more"),
        ],
        [premium_button(text=f"👨‍💻 {label(user, 'support')}", callback_data="cl_support")],
    ]
    return InlineKeyboardMarkup(inline_keyboard=rows)


def more_markup(user: dict | None = None) -> InlineKeyboardMarkup:
    user = user or {}
    rows = [
        [
            premium_button(text=f"💸 {label(user, 'balance')}", callback_data="cl_balance"),
            premium_button(text=f"🔁 {label(user, 'transfer')}", callback_data="cl_transfer"),
        ],
        [
            premium_button(text=f"🎟 {label(user, 'redeem')}", callback_data="cl_redeem"),
            premium_button(text=f"📑 {label(user, 'history')}", callback_data="cl_history"),
        ],
        [premium_button(text=f"⚙️ {label(user, 'settings')}", callback_data="cl_settings")],
        [premium_button(text=f"⬅️ {label(user, 'back')}", callback_data="cl_home")],
    ]
    return InlineKeyboardMarkup(inline_keyboard=rows)


def language_markup(current: str | None, *, back: bool = True) -> InlineKeyboardMarkup:
    rows = []
    for code, (_flag, name) in i18n.LANGUAGES.items():
        mark = "• " if code == (current or "en") else ""
        rows.append([premium_button(text=f"{mark}{name}", callback_data=f"cl_lang:{code}")])
    if back:
        rows.append([premium_button(text="⬅️ Back", callback_data="cl_settings")])
    return InlineKeyboardMarkup(inline_keyboard=rows)


def currency_markup(current: str | None, *, back: bool = True) -> InlineKeyboardMarkup:
    rows = []
    for code, (symbol, name) in i18n.CURRENCIES.items():
        mark = "• " if code == (current or "INR") else ""
        rows.append([premium_button(text=f"{mark}{symbol} {name}",
                                    callback_data=f"cl_cur:{code}")])
    if back:
        rows.append([premium_button(text="⬅️ Back", callback_data="cl_settings")])
    return InlineKeyboardMarkup(inline_keyboard=rows)


def countries_markup(rows: list[dict], page: int, user: dict | None = None,
                     *, server: int = 2) -> InlineKeyboardMarkup:
    """Country grid. ``server=1`` uses the Server 1 callback namespace."""
    pick, pager = ("cl_s1c", "cl_s1p") if int(server) == 1 else ("cl_c", "cl_cp")
    kb_rows: list[list[InlineKeyboardButton]] = []
    start = page * COUNTRY_PAGE
    for row in rows[start:start + COUNTRY_PAGE]:
        flag = country_flags.label(row["name"])
        kb_rows.append([premium_button(
            text=f"{flag} — {display_money(user, row['price'])}",
            callback_data=f"{pick}:{row['code']}",
        )])
    pages = max(1, (len(rows) + COUNTRY_PAGE - 1) // COUNTRY_PAGE)
    if pages > 1:
        nav: list[InlineKeyboardButton] = []
        if page > 0:
            nav.append(premium_button(text="‹", callback_data=f"{pager}:{page - 1}",
                                      icon_custom_emoji_id=PREV_ARROW_EMOJI_ID))
        for idx in range(pages):
            if pages > 6 and abs(idx - page) > 2 and idx not in (0, pages - 1):
                continue
            nav.append(premium_button(
                text=f"• {idx + 1} •" if idx == page else str(idx + 1),
                callback_data=f"{pager}:{idx}",
            ))
        if page < pages - 1:
            nav.append(premium_button(text="›", callback_data=f"{pager}:{page + 1}",
                                      icon_custom_emoji_id=NEXT_ARROW_EMOJI_ID))
        kb_rows.append(nav)
    back = "cl_buy" if int(server) == 1 else "cl_home"
    kb_rows.append([premium_button(text=f"⬅️ {label(user, 'back')}", callback_data=back)])
    return InlineKeyboardMarkup(inline_keyboard=kb_rows)


def confirm_markup(code: str, price: float, enough: bool, user: dict | None = None,
                   *, server: int = 2):
    buy = "cl_s1go" if int(server) == 1 else "cl_go"
    return InlineKeyboardMarkup(inline_keyboard=[
        [premium_button(
            text=(f"✅ Buy Now — {display_money(user, price)}" if enough
                  else "💳 Recharge First"),
            callback_data=f"{buy}:{code}" if enough else "cl_recharge",
        )],
        [premium_button(text="⬅️ Back", callback_data="cl_buy")],
    ])


# ===================== user texts =====================
def dashboard_text(user: dict, bot_name: str, *, account: dict | None = None) -> str:
    """Dashboard: the *clone bot's own name* + the user's real name."""
    data = account or {}
    name = user_name(data, "there")
    return (
        f"<h2>✈️ {_esc(bot_name or BRAND)}</h2>"
        f"<blockquote>👋 <b>Welcome, {_esc(name)}!</b><br>"
        f"🆔 <b>Your ID:</b> <code>{data.get('_id', '—')}</code><br>"
        f"💰 <b>Balance:</b> <code>{display_money(data, data.get('balance'))}</code>"
        "</blockquote>"
        "<p>✨ <i>Choose an option below:</i></p>"
    )


SERVER_TITLES = {
    1: "Server 1 (Main Server)",
    2: "Server 2 (Good Quality)",
}


def servers_text(s1_active: bool, user: dict | None = None) -> str:
    """Server picker: Server 1 (store stock) · Server 2 (stock API)."""
    s1 = ("🟢 <code>ACTIVE</code>" if s1_active else "🛠 <code>MAINTENANCE</code>")
    return (
        "<h2>✈️ Buy Telegram Account</h2>"
        "<blockquote>"
        f"💰 <b>Balance:</b> <code>{display_money(user, (user or {}).get('balance'))}</code>"
        "</blockquote>"
        "<blockquote>"
        f"✈️ <b>Server 1 (Main Server):</b> {s1}<br>"
        "📦 Store accounts · instant login code<br>"
        "✈️ <b>Server 2 (Good Quality):</b> 🟢 <code>ACTIVE</code><br>"
        "⚡ Live numbers from the stock API"
        "</blockquote>"
        "<p>👇 <i>Pick a server:</i></p>"
    )


def servers_markup(s1_active: bool) -> InlineKeyboardMarkup:
    rows = []
    if s1_active:
        rows.append([premium_button(text="✈️ Server 1 (Main Server)",
                                    callback_data="cl_srv:1",
                                    icon_custom_emoji_id=TELEGRAM_EMOJI_ID)])
    else:
        rows.append([premium_button(text="🛠 Server 1 (Main Server) — OFF",
                                    callback_data="cl_srv_off:1")])
    rows.append([premium_button(text="✈️ Server 2 (Good Quality)",
                                callback_data="cl_srv:2",
                                icon_custom_emoji_id=TELEGRAM_EMOJI_ID)])
    rows.append([premium_button(text="⬅️ Menu", callback_data="cl_home")])
    return InlineKeyboardMarkup(inline_keyboard=rows)


def server_off_text(server: int = 1) -> str:
    title = SERVER_TITLES.get(int(server), SERVER_TITLES[1])
    return (
        f"<h2>🛠 {title} — Maintenance</h2>"
        "<blockquote>"
        "This server is temporarily disabled by the store admin.<br>"
        "Your wallet balance and orders are <b>100% safe</b>."
        "</blockquote>"
        "<p>👇 <i>Pick another server:</i></p>"
    )


def buy_text(rows: list[dict], page: int, user: dict | None = None,
             *, server: int = 2) -> str:
    pages = max(1, (len(rows) + COUNTRY_PAGE - 1) // COUNTRY_PAGE)
    title = SERVER_TITLES.get(int(server), SERVER_TITLES[2])
    return (
        f"<h2>🌍 Telegram — {title}</h2>"
        "<blockquote>"
        f"📦 <b>Stock lines:</b> <code>{len(rows):,}</code><br>"
        f"📄 <b>Page:</b> <code>{page + 1} / {pages}</code><br>"
        "⚡ Cheapest first · instant delivery"
        "</blockquote>"
        "<p>👇 <i>Tap a country to see the price and buy:</i></p>"
    )


def confirm_text(row: dict, user: dict | None = None, *, server: int = 2) -> str:
    title = SERVER_TITLES.get(int(server), SERVER_TITLES[2])
    return (
        "<h2>🛒 Order Confirmation</h2>"
        "<blockquote>"
        f"✈️ <b>Service:</b> Telegram — {title}<br>"
        f"🌍 <b>Country:</b> {country_flags.label(row['name'])}<br>"
        f"🏷️ <b>Price:</b> <code>{display_money(user, row['price'])}</code><br>"
        f"📦 <b>Stock:</b> <code>{row['qty']:,}</code>"
        "</blockquote>"
        "<blockquote>📌 <b>Rules</b><br>"
        "• The number is charged from your wallet balance<br>"
        "• Keep using this number until the code arrives<br>"
        "• Refunds are handled by the store owner</blockquote>"
        "<p>👇 <i>Confirm to get your number:</i></p>"
    )


def account_text(account: dict, orders_count: int) -> str:
    joined = account.get("joined_at")
    joined_txt = joined.strftime("%d %b %Y") if hasattr(joined, "strftime") else "—"
    return (
        "<h2>👤 My Account</h2>"
        "<blockquote>"
        f"🆔 <b>User ID:</b> <code>{account.get('_id')}</code><br>"
        f"👤 <b>Username:</b> @{_esc(account.get('username') or 'N/A')}<br>"
        f"💰 <b>Balance:</b> <code>{display_money(account, account.get('balance'))}</code><br>"
        f"📦 <b>Orders:</b> <code>{orders_count}</code><br>"
        f"🗓 <b>Joined:</b> <code>{joined_txt}</code>"
        "</blockquote>"
    )


def more_text(user: dict | None = None) -> str:
    return (
        "<h2>➕ Wallet, Activity &amp; Tools</h2>"
        "<blockquote>💼 <b>Quick Access Center</b><br>"
        "Check your balance, transfer money, redeem a gift code, browse your "
        "history and change language or currency.</blockquote>"
    )


def balance_text(account: dict) -> str:
    return (
        "<h2>💸 Wallet Balance</h2>"
        "<blockquote>"
        f"💰 <b>Available:</b> <code>{display_money(account, account.get('balance'))}</code><br>"
        f"🎁 <b>Referral earnings:</b> "
        f"<code>{display_money(account, account.get('earned'))}</code><br>"
        f"👥 <b>Referrals:</b> <code>{int(account.get('referrals') or 0)}</code>"
        "</blockquote>"
        "<p>👇 <i>Add money or send it to another user:</i></p>"
    )


def refer_text(account: dict, bot_username: str, percent: float,
               user: dict | None = None) -> str:
    handle = (bot_username or "").lstrip("@") or "your_bot"
    link = f"https://t.me/{handle}?start=ref_{account.get('_id')}"
    return (
        "<h2>🎁 Refer &amp; Earn</h2>"
        "<blockquote>"
        f"💸 <b>Commission:</b> <code>{percent:g}%</code> of every recharge<br>"
        f"👥 <b>Your referrals:</b> <code>{int(account.get('referrals') or 0)}</code><br>"
        f"💰 <b>Earned so far:</b> "
        f"<code>{display_money(user, account.get('earned'))}</code>"
        "</blockquote>"
        "<blockquote>🔗 <b>Your link:</b><br>"
        f"<code>{link}</code></blockquote>"
        "<p>👇 <i>Share the link — commission is credited automatically:</i></p>"
    )


def refer_markup(account: dict, bot_username: str) -> InlineKeyboardMarkup:
    handle = (bot_username or "").lstrip("@") or "your_bot"
    link = f"https://t.me/{handle}?start=ref_{account.get('_id')}"
    return InlineKeyboardMarkup(inline_keyboard=[
        [premium_button(text="📋 Copy Invite Link", copy_text=CopyTextButton(text=link))],
        [premium_button(text="⬅️ Back", callback_data="cl_home")],
    ])


def settings_text(account: dict) -> str:
    language = i18n.language_name(account.get("language") or "en")
    code = account.get("currency") or "INR"
    symbol, cur_name = i18n.CURRENCIES.get(code, i18n.CURRENCIES["INR"])
    return (
        "<h2>⚙️ Preferences &amp; Settings</h2>"
        "<blockquote>"
        f"🌐 <b>Language:</b> <code>{_esc(language)}</code><br>"
        f"💱 <b>Display Currency:</b> <code>{symbol} {_esc(cur_name)}</code>"
        "</blockquote>"
        "<p>👇 <i>Tap an option to change it:</i></p>"
    )


def settings_markup(account: dict) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=[
        [premium_button(text=f"🌐 {label(account, 'language')}", callback_data="cl_language")],
        [premium_button(text=f"💱 {label(account, 'currency')}", callback_data="cl_currency")],
        [premium_button(text=f"⬅️ {label(account, 'back')}", callback_data="cl_more")],
    ])


# ===================== recharge texts =====================
def recharge_text(cfg: dict, methods: list[str], user: dict | None = None) -> str:
    minimum = float(cfg.get("min_deposit") or DEFAULT_MIN_DEPOSIT)
    lines = []
    for key in methods:
        spec = PROVIDERS[key]
        lines.append(f"{spec['emoji']} <b>{spec['title']}</b> — {spec['tagline']}")
    if not lines:
        lines = ["⚠️ No payment method is enabled yet. Please contact support."]
    return (
        "<h2>💳 Recharge Wallet</h2>"
        "<blockquote>"
        f"💰 <b>Minimum deposit:</b> <code>{display_money(user, minimum)}</code><br>"
        f"💱 <b>Rate:</b> <code>1 USDT = ₹{i18n.USD_RATE:,.0f}</code><br>"
        "⚡ <b>Credit:</b> automatic where possible, manual otherwise"
        "</blockquote>"
        "<blockquote>" + "<br>".join(lines) + "</blockquote>"
        "<p>👇 <i>Choose a payment method:</i></p>"
    )


def recharge_markup(methods: list[str]) -> InlineKeyboardMarkup:
    rows = []
    for key in methods:
        spec = PROVIDERS[key]
        rows.append([premium_button(text=f"{spec['emoji']} {spec['title']}",
                                    callback_data=f"cl_pay:{key}")])
    rows.append([premium_button(text="⬅️ Back", callback_data="cl_home")])
    return InlineKeyboardMarkup(inline_keyboard=rows)


def fampay_pay_text(cfg: dict, user: dict | None = None) -> str:
    upi = cfg.get("fampay_upi") or "—"
    payee = cfg.get("fampay_name") or "—"
    return (
        "<h2>🏦 Pay with UPI</h2>"
        "<blockquote>"
        f"🔗 <b>UPI ID:</b> <code>{_esc(upi)}</code><br>"
        f"👤 <b>Payee:</b> <code>{_esc(payee)}</code><br>"
        f"💵 <b>Minimum:</b> <code>{display_money(user, 10)}</code>"
        "</blockquote>"
        "<blockquote>📌 <b>How it works</b><br>"
        "1. Scan the QR above (or pay to the UPI ID)<br>"
        "2. Send the <b>UTR / transaction ID</b> here<br>"
        "3. The bot verifies it and adds the exact amount instantly</blockquote>"
    )


def upi_gateway_text(amount_inr: float, user: dict | None = None) -> str:
    return (
        "<h2>⚡ Automatic UPI Payment</h2>"
        "<blockquote>"
        f"💵 <b>Amount:</b> <code>{display_money(user, amount_inr)}</code><br>"
        f"🕒 <b>Valid for:</b> <code>{60} minutes</code>"
        "</blockquote>"
        "<blockquote>Scan the QR / open the payment link, pay the exact amount, then "
        "come back and tap <b>I have paid</b>.</blockquote>"
    )


def binance_pay_text(cfg: dict, user: dict | None = None) -> str:
    return (
        "<h2>🟡 Pay with Binance Pay</h2>"
        "<blockquote>"
        "1. Send the amount with <b>Binance Pay</b><br>"
        "2. Copy the <b>Order ID</b> from the payment receipt<br>"
        "3. Send the Order ID here — the bot verifies and credits automatically"
        "</blockquote>"
        "<blockquote>"
        f"💱 <b>Rate:</b> <code>1 USDT = ₹{i18n.USD_RATE:,.0f}</code><br>"
        f"💵 <b>Minimum:</b> <code>{MIN_USDT} USDT</code>"
        "</blockquote>"
    )


def manual_pay_text(cfg: dict, user: dict | None = None) -> str:
    return (
        "<h2>📝 Pay with UPI (Manual)</h2>"
        "<blockquote>"
        f"🔗 <b>UPI ID:</b> <code>{_esc(cfg.get('manual_upi_id') or '—')}</code><br>"
        f"👤 <b>Payee:</b> <code>{_esc(cfg.get('manual_upi_name') or '—')}</code>"
        "</blockquote>"
        "<blockquote>Pay first, then send <b>amount and UTR</b> here "
        "(for example <code>500 123456789012</code>). The owner approves it.</blockquote>"
    )


def ask_amount_markup(back_callback: str = "cl_recharge") -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=[
        [premium_button(text="❌ Cancel", callback_data=back_callback)],
    ])


# ===================== owner panel (sections, like the main bot) =====================
ADMIN_SECTIONS = {
    "business": ("💼 Business", "Bot name, support, channels"),
    "api": ("🔑 API &amp; Stock", "Main bot API key + endpoint"),
    "payments": ("💳 Payments", "Your own gateways"),
    "pricing": ("🏷 Pricing", "Profit, minimum deposit, referral"),
    "users": ("👥 Users", "Wallet control — cut balance"),
    "settings": ("⚙️ Settings", "Maintenance & test log"),
    "stats": ("📊 Statistics", "Users, orders, sales"),
}


def admin_home_text(cfg: dict, stats: dict, *, bot_username: str = "") -> str:
    status = "🚧 <code>MAINTENANCE</code>" if cfg.get("maintenance") else "🟢 <code>LIVE</code>"
    key_set = bool(str(cfg.get("api_key") or "").strip())
    pay_ready = sum(1 for p in PROVIDER_ORDER if provider_ready(cfg, p))
    handle = f"@{bot_username}" if bot_username else "—"
    return (
        "<h2>✈️ Admin Control Panel</h2>"
        "<blockquote>"
        f"📡 <b>Status:</b> {status} · 🤖 <b>Bot:</b> <code>{_esc(handle)}</code><br>"
        f"👥 <b>Users:</b> <code>{stats.get('users', 0):,}</code> · "
        f"📦 <b>Orders:</b> <code>{stats.get('orders', 0):,}</code><br>"
        f"💰 <b>Sales:</b> <code>{money(stats.get('sales'))}</code> · "
        f"💳 <b>Recharges:</b> <code>{money(stats.get('deposits'))}</code>"
        "</blockquote>"
        "<blockquote>"
        f"🔑 <b>Stock API key:</b> <code>{'set' if key_set else 'not set'}</code> · "
        f"💳 <b>Payment methods:</b> <code>{pay_ready}/{len(PROVIDER_ORDER)}</code><br>"
        f"🏷 <b>Profit:</b> <code>{profit_percent(cfg):g}%</code> · "
        f"💰 <b>Min deposit:</b> <code>{money(cfg.get('min_deposit') or DEFAULT_MIN_DEPOSIT)}</code>"
        "</blockquote>"
        "<p>👇 <i>Everything is organised in sections — pick one:</i></p>"
    )


def admin_home_markup(cfg: dict) -> InlineKeyboardMarkup:
    rows = [
        [premium_button(text="💼 Business", callback_data="cl_adm:business"),
         premium_button(text="🔑 API & Stock", callback_data="cl_adm:api",
                        icon_custom_emoji_id=API_DOCS_EMOJI_ID)],
        [premium_button(text="💳 Payments", callback_data="cl_adm:payments",
                        icon_custom_emoji_id=UPI_EMOJI_ID),
         premium_button(text="🏷 Pricing", callback_data="cl_adm:pricing")],
        [premium_button(text="👥 Users", callback_data="cl_adm:users"),
         premium_button(text="📊 Statistics", callback_data="cl_adm:stats")],
        [premium_button(text="⚙️ Settings", callback_data="cl_adm:settings")],
        [premium_button(text="📢 Send Test Log", callback_data="cl_adm:test")],
        [premium_button(text="🔄 Refresh", callback_data="cl_admin"),
         premium_button(text="⬅️ Menu", callback_data="cl_home")],
    ]
    return InlineKeyboardMarkup(inline_keyboard=rows)


def profit_percent(cfg: dict, fallback: float = 0.0) -> float:
    value = cfg.get("markup")
    try:
        return float(fallback if value is None else value)
    except (TypeError, ValueError):
        return float(fallback or 0.0)


def admin_section_text(section: str, cfg: dict, stats: dict | None = None,
                       *, bot_username: str = "") -> str:
    stats = stats or {}
    if section == "business":
        return (
            "<h2>💼 Business Profile</h2>"
            "<blockquote>"
            "Your store's name, support contact and log channels. The name is shown on "
            "the dashboard and on every card."
            "</blockquote>"
            "<blockquote>"
            f"🏪 <b>Bot name:</b> <code>{_esc(cfg.get('bot_name') or 'bot default')}</code><br>"
            f"👨‍💻 <b>Support:</b> <code>{_esc(cfg.get('support') or 'not set')}</code><br>"
            f"📢 <b>Sales channel:</b> <code>{_esc(cfg.get('sales_channel') or 'not set')}</code><br>"
            f"🛠 <b>Admin channel:</b> <code>{_esc(cfg.get('admin_channel') or 'not set')}</code><br>"
            f"✈️ <b>Updates channel:</b> "
            f"<code>{_esc(cfg.get('updates_channel') or 'not set')}</code>"
            "</blockquote>"
            "<blockquote>The <b>updates channel</b> handle is printed on every public "
            "card. Leave it empty and the card shows your bot's name instead."
            "</blockquote>"
            "<p>👇 <i>Tap a field to change it:</i></p>"
        )
    if section == "api":
        key = str(cfg.get("api_key") or "").strip()
        masked = field_value({"api_key": key}, "api_key") if key else "Not set"
        return (
            "<h2>🔑 API &amp; Stock</h2>"
            "<blockquote>"
            "Stock is bought from the main store API with <b>your own</b> API key. "
            "Create it on the website (API Docs → Create API Key) or ask the main "
            "store owner, then paste it here."
            "</blockquote>"
            "<blockquote>"
            f"🔑 <b>API key:</b> <code>{_esc(masked)}</code><br>"
            "🔗 <b>Connection:</b> <code>secured default</code>"
            "</blockquote>"
            "<blockquote>The connection is fixed and secured by the store — nothing to "
            "set here and nothing to share.</blockquote>"
            "<p>👇 <i>Without a key the shop shows “Service busy”.</i></p>"
        )
    if section == "payments":
        lines = []
        for key in PROVIDER_ORDER:
            lines.append(provider_status( cfg, key))
        return (
            "<h2>💳 Payments</h2>"
            "<blockquote>"
            "Every gateway below is <b>your own account</b> — the money goes straight to "
            "you. Open a provider to see its setup guide and fields."
            "</blockquote>"
            "<blockquote>" + "<br>".join(lines) + "</blockquote>"
            "<p>👇 <i>Pick a provider:</i></p>"
        )
    if section == "pricing":
        return (
            "<h2>🏷 Pricing &amp; Earnings</h2>"
            "<blockquote>"
            f"📈 <b>Profit:</b> <code>{profit_percent(cfg):g}%</code><br>"
            f"💰 <b>Minimum deposit:</b> "
            f"<code>{money(cfg.get('min_deposit') or DEFAULT_MIN_DEPOSIT)}</code><br>"
            f"🎁 <b>Referral commission:</b> "
            f"<code>{float(cfg.get('referral_percent') or DEFAULT_REFERRAL_PERCENT):g}%</code>"
            "</blockquote>"
            "<blockquote>Profit is added on top of the main store price, so every sale "
            "earns you that percentage.</blockquote>"
            "<p>👇 <i>Tap a value to change it:</i></p>"
        )
    if section == "users":
        return (
            "<h2>👥 Users &amp; Wallet</h2>"
            "<blockquote>"
            f"👥 <b>Users:</b> <code>{stats.get('users', 0):,}</code><br>"
            f"💰 <b>Wallet money held:</b> <code>{money(stats.get('balances'))}</code>"
            "</blockquote>"
            "<blockquote>"
            "<b>✂️ Cut Balance</b> — take money back from a user's wallet (a charge, "
            "a mistake, a refund you handled yourself).<br>"
            "The user is notified, the new balance is logged for you, and a wallet can "
            "never go below zero."
            "</blockquote>"
            "<p>👇 <i>Pick an action:</i></p>"
        )
    if section == "settings":
        return (
            "<h2>⚙️ Settings</h2>"
            "<blockquote>"
            f"🛠 <b>Maintenance mode:</b> "
            f"<code>{'ON' if cfg.get('maintenance') else 'OFF'}</code><br>"
            "📢 <b>Test log:</b> sends a sample sales card to your channels"
            "</blockquote>"
            "<p>👇 <i>Maintenance hides the shop from buyers.</i></p>"
        )
    if section == "stats":
        return (
            "<h2>📊 Statistics</h2>"
            "<blockquote>"
            f"👥 <b>Users:</b> <code>{stats.get('users', 0):,}</code><br>"
            f"📦 <b>Orders:</b> <code>{stats.get('orders', 0):,}</code><br>"
            f"💰 <b>Sales:</b> <code>{money(stats.get('sales'))}</code><br>"
            f"💳 <b>Recharges:</b> <code>{money(stats.get('deposits'))}</code><br>"
            f"⏳ <b>Pending deposits:</b> <code>{stats.get('pending_deposits', 0):,}</code><br>"
            f"🔑 <b>Codes delivered:</b> <code>{stats.get('codes', 0):,}</code>"
            "</blockquote>"
            "<p>👇 <i>Live numbers from your own database.</i></p>"
        )
    return "<h2>Admin</h2>"


def provider_status(cfg: dict, provider: str) -> str:
    spec = PROVIDERS[provider]
    ready = provider_ready(cfg, provider)
    done = sum(1 for f in spec["fields"] if str(cfg.get(f) or "").strip())
    dot = "🟢" if ready else ("🟡" if done else "⚪")
    state = "ready" if ready else (f"{done}/{len(spec['fields'])} set" if done else "not set")
    return f"{dot} <b>{spec['title']}</b> — <code>{state}</code>"


def admin_section_markup(section: str, cfg: dict) -> InlineKeyboardMarkup:
    if section == "business":
        rows = [
            [premium_button(text=f"🏪 Bot Name: {_short(cfg.get('bot_name') or 'bot default')}",
                            callback_data="cl_set:bot_name")],
            [premium_button(text=f"👨‍💻 Support: {_short(cfg.get('support'))}",
                            callback_data="cl_set:support")],
            [premium_button(text=f"📢 Sales Channel: {_short(cfg.get('sales_channel'))}",
                            callback_data="cl_set:sales_channel")],
            [premium_button(text=f"🛠 Admin Channel: {_short(cfg.get('admin_channel'))}",
                            callback_data="cl_set:admin_channel")],
            [premium_button(text=f"✈️ Updates Channel: {_short(cfg.get('updates_channel'))}",
                            callback_data="cl_set:updates_channel")],
        ]
    elif section == "api":
        rows = [
            [premium_button(text="🔑 Set / Replace API Key", callback_data="cl_set:api_key",
                            icon_custom_emoji_id=API_DOCS_EMOJI_ID)],
        ]
    elif section == "payments":
        rows = []
        for key in PROVIDER_ORDER:
            spec = PROVIDERS[key]
            dot = "🟢" if provider_ready(cfg, key) else (
                "🟡" if any(str(cfg.get(f) or "").strip() for f in spec["fields"]) else "⚪")
            rows.append([premium_button(text=f"{dot} {spec['title']}",
                                        callback_data=f"cl_adm:pay:{key}")])
    elif section == "pricing":
        rows = [
            [premium_button(text=f"📈 Profit: {profit_percent(cfg):g}%",
                            callback_data="cl_set:markup")],
            [premium_button(
                text=f"💰 Min Deposit: {money(cfg.get('min_deposit') or DEFAULT_MIN_DEPOSIT)}",
                callback_data="cl_set:min_deposit")],
            [premium_button(
                text=f"🎁 Referral: {float(cfg.get('referral_percent') or DEFAULT_REFERRAL_PERCENT):g}%",
                callback_data="cl_set:referral_percent")],
        ]
    elif section == "users":
        rows = [
            [premium_button(text="✂️ Cut Balance", callback_data="cl_cutbal")],
        ]
    elif section == "settings":
        rows = [
            [premium_button(
                text=f"🛠 Maintenance: {'ON' if cfg.get('maintenance') else 'OFF'}",
                callback_data="cl_toggle:maint")],
            [premium_button(text="🎟 Create Gift Code", callback_data="cl_gift")],
            [premium_button(text="📢 Send Test Log", callback_data="cl_adm:test")],
        ]
    else:
        rows = []
    rows.append([premium_button(text="🔄 Refresh", callback_data=f"cl_adm:{section}"),
                 premium_button(text="⬅️ Panel", callback_data="cl_admin")])
    return InlineKeyboardMarkup(inline_keyboard=rows)


def provider_text(provider: str, cfg: dict) -> str:
    spec = PROVIDERS[provider]
    guide = spec["guide"]
    values = []
    for field in spec["fields"]:
        f_label = FIELD_META[field][0]
        values.append(f"{f_label}: <code>{_esc(field_value(cfg, field))}</code>")
    state = "🟢 ready" if provider_ready(cfg, provider) else "⚪ not ready"
    return (
        guide.replace("<p>👇 <i>Set every field below:</i></p>", "")
        + "<blockquote>"
        + f"📌 <b>Status:</b> {state}<br>"
        + "<br>".join(values)
        + "</blockquote>"
        "<p>👇 <i>Tap a field to set it:</i></p>"
    )


def provider_markup(provider: str, cfg: dict) -> InlineKeyboardMarkup:
    spec = PROVIDERS[provider]
    rows = []
    for field in spec["fields"]:
        label_text = FIELD_META[field][0]
        rows.append([premium_button(text=f"{label_text} · {_short(field_value(cfg, field))}",
                                    callback_data=f"cl_payf:{field}")])
    rows.append([premium_button(text="🔄 Refresh", callback_data=f"cl_adm:pay:{provider}"),
                 premium_button(text="⬅️ Payments", callback_data="cl_adm:payments")])
    return InlineKeyboardMarkup(inline_keyboard=rows)


# ===================== small helpers =====================
def _esc(value) -> str:
    from html import escape as _e
    return _e(str(value if value is not None else ""))


def _short(value, limit: int = 18) -> str:
    text = str(value if value not in (None, "") else "not set")
    return text if len(text) <= limit else text[: limit - 1] + "…"


def start_keyboard_username(bot_username: str) -> str:
    return str(bot_username or "").lstrip("@")


def docs_button() -> InlineKeyboardButton:
    return premium_button(text="📚 API Docs", url=developer_api.docs_url(),
                          icon_custom_emoji_id=API_DOCS_EMOJI_ID)
