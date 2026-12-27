"""Clone store screens — every text and keyboard, in English.

The clone mirrors the main bot 1:1: the same Rich-HTML blocks (``<h2>``,
``<blockquote>``, ``<p>``), the same Premium emoji buttons, the same
language/currency preferences (``i18n``), and the same sectioned admin panel.

User side::

    ✈️ Buy Telegram Account
    🚀 Social Media Services      (directly under Buy Telegram, real orders)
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

import clone_i18n
import country_flags
import developer_api
import i18n
from clone_core import (
    COUNTRY_PAGE,
    DEFAULT_MIN_DEPOSIT,
    DEFAULT_REFERRAL_PERCENT,
    effective_profit,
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
    """Translated menu label with a clean English fallback."""
    try:
        return i18n.tr(user, key)
    except Exception:                        # pragma: no cover
        return key


def _t(user: dict | None, key: str, **kwargs) -> str:
    """Clone screen text in the user's own language (English is the fallback)."""
    try:
        return clone_i18n.t(user, key, **kwargs)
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
        # Social Media Services sits directly under Buy Telegram (owner request).
        [premium_button(text="🚀 Social Media Services", callback_data="smm_open")],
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


def language_markup(current: str | None, *, back: bool = True,
                    user: dict | None = None) -> InlineKeyboardMarkup:
    rows = []
    for code, (_flag, name) in i18n.LANGUAGES.items():
        mark = "• " if code == (current or "en") else ""
        rows.append([premium_button(text=f"{mark}{name}", callback_data=f"cl_lang:{code}")])
    if back:
        rows.append([premium_button(text=_t(user, 'btn_menu'),
                                    callback_data="cl_settings")])
    return InlineKeyboardMarkup(inline_keyboard=rows)


def currency_markup(current: str | None, *, back: bool = True,
                    user: dict | None = None) -> InlineKeyboardMarkup:
    rows = []
    for code, (symbol, name) in i18n.CURRENCIES.items():
        mark = "• " if code == (current or "INR") else ""
        rows.append([premium_button(text=f"{mark}{symbol} {name}",
                                    callback_data=f"cl_cur:{code}")])
    if back:
        rows.append([premium_button(text=_t(user, 'btn_menu'),
                                    callback_data="cl_settings")])
    return InlineKeyboardMarkup(inline_keyboard=rows)


def _grid(buttons: list[InlineKeyboardButton]) -> list[list[InlineKeyboardButton]]:
    """Two columns: the first half on the left, the second half on the right."""
    if len(buttons) < 2:
        return [[b] for b in buttons]
    half = (len(buttons) + 1) // 2
    left, right = buttons[:half], buttons[half:]
    rows = []
    for index, button in enumerate(left):
        row = [button]
        if index < len(right):
            row.append(right[index])
        rows.append(row)
    return rows


def countries_markup(rows: list[dict], page: int, user: dict | None = None,
                     *, server: int = 2) -> InlineKeyboardMarkup:
    """Country grid — ``COUNTRY_PAGE`` (20) per page in **two columns of 10**."""
    pick, pager = ("cl_s1c", "cl_s1p") if int(server) == 1 else ("cl_c", "cl_cp")
    start = page * COUNTRY_PAGE
    buttons: list[InlineKeyboardButton] = []
    for row in rows[start:start + COUNTRY_PAGE]:
        from rich_messages import RESTRICTED_FLAG_EMOJI_IDS
        flag_id = RESTRICTED_FLAG_EMOJI_IDS.get(country_flags.alpha2_for(row["name"], row["code"]))
        flag = row["name"] if flag_id else country_flags.label(row["name"], row["code"])
        buttons.append(premium_button(
            text=f"{flag} — {display_money(user, row['price'])}",
            callback_data=f"{pick}:{row['code']}", icon_custom_emoji_id=flag_id,
        ))
    kb_rows: list[list[InlineKeyboardButton]] = _grid(buttons)
    kb_rows.append([premium_button(text="🔎 Search country", callback_data=f"cl_search:{int(server)}")])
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
            text=(_t(user, "btn_buy_now", price=display_money(user, price)) if enough
                  else _t(user, "btn_recharge_first")),
            callback_data=f"{buy}:{code}" if enough else "cl_recharge",
        )],
        [premium_button(text=f"⬅️ {label(user, 'back')}", callback_data="cl_buy")],
    ])


# ===================== user texts =====================
SERVER_TITLES = {
    1: "Server 1 (Main Server)",
    2: "Server 2 (Good Quality)",
}


def server_title(server: int, user: dict | None = None) -> str:
    """Localised server name (English keeps the store wording)."""
    key = "srv_s1" if int(server) == 1 else "srv_s2"
    return _t(user, key)


def dashboard_text(user: dict, bot_name: str, *, account: dict | None = None) -> str:
    """Dashboard: the *clone bot's own name* + the user's real name."""
    data = account or {}
    name = user_name(data, _t(data, "dash_friend"))
    return (
        f"<h2>✈️ {_esc(bot_name or BRAND)}</h2>"
        f"<blockquote>{_t(data, 'dash_welcome', name=_esc(name))}<br>"
        f"{_t(data, 'dash_id')} <code>{data.get('_id', '—')}</code><br>"
        f"{_t(data, 'dash_balance')} <code>{display_money(data, data.get('balance'))}</code>"
        "</blockquote>"
        f"<p>{_t(data, 'dash_choose')}</p>"
    )


def servers_text(s1_active: bool, user: dict | None = None) -> str:
    """Server picker: Server 1 (store stock) · Server 2 (stock API)."""
    user = user or {}
    s1 = ("🟢 <code>%s</code>" % _t(user, "srv_active") if s1_active
          else "🛠 <code>%s</code>" % _t(user, "srv_maint"))
    return (
        # ``srv_title`` already carries its own ✈️ — one icon per screen.
        f"<h2>{_t(user, 'srv_title')}</h2>"
        "<blockquote>"
        f"{_t(user, 'dash_balance')} <code>{display_money(user, user.get('balance'))}</code>"
        "</blockquote>"
        "<blockquote>"
        f"✈️ <b>{_t(user, 'srv_s1')}:</b> {s1}<br>"
        f"✈️ <b>{_t(user, 'srv_s2')}:</b> 🟢 <code>{_t(user, 'srv_active')}</code>"
        "</blockquote>"
        f"<p>👇 <i>{_t(user, 'srv_pick')}</i></p>"
    )


def servers_markup(s1_active: bool, user: dict | None = None) -> InlineKeyboardMarkup:
    user = user or {}
    rows = []
    if s1_active:
        rows.append([premium_button(text=f"✈️ {_t(user, 'srv_s1')}",
                                    callback_data="cl_srv:1",
                                    icon_custom_emoji_id=TELEGRAM_EMOJI_ID)])
    else:
        rows.append([premium_button(text=f"🛠 {_t(user, 'srv_s1')} — OFF",
                                    callback_data="cl_srv_off:1")])
    rows.append([premium_button(text=f"✈️ {_t(user, 'srv_s2')}",
                                callback_data="cl_srv:2",
                                icon_custom_emoji_id=TELEGRAM_EMOJI_ID)])
    rows.append([premium_button(text=f"⬅️ {label(user, 'back')}", callback_data="cl_home")])
    return InlineKeyboardMarkup(inline_keyboard=rows)


def server_off_text(server: int = 1, user: dict | None = None) -> str:
    return (
        f"<h2>{_t(user, 'srv_off_title', server=_esc(server_title(server, user)))}</h2>"
        f"<blockquote>{_t(user, 'srv_off_body')}</blockquote>"
        f"<p>👇 <i>{_t(user, 'srv_off_hint')}</i></p>"
    )


def buy_text(rows: list[dict], page: int, user: dict | None = None,
             *, server: int = 2) -> str:
    pages = max(1, (len(rows) + COUNTRY_PAGE - 1) // COUNTRY_PAGE)
    title = _esc(server_title(server, user))
    return (
        f"<h2>{_t(user, 'buy_title', server=title)}</h2>"
        "<blockquote>"
        f"{_t(user, 'buy_lines', count=f'{len(rows):,}')}<br>"
        f"{_t(user, 'buy_page', page=page + 1, pages=pages)}<br>"
        f"{_t(user, 'buy_note')}"
        "</blockquote>"
        f"<p>👇 <i>{_t(user, 'buy_tap')}</i></p>"
    )


def out_of_stock_text(user: dict | None = None, *, server1: bool = False) -> str:
    body = _t(user, "buy_empty_body")
    if server1:
        body = f"{_t(user, 'srv_s1')} · {_t(user, 'buy_empty_body')}"
    return (f"<h2>{_t(user, 'buy_empty_title')}</h2>"
            f"<blockquote>{body}</blockquote>")


def confirm_text(row: dict, user: dict | None = None, *, server: int = 2) -> str:
    title = _esc(server_title(server, user))
    return (
        f"<h2>{_t(user, 'confirm_title')}</h2>"
        "<blockquote>"
        f"{_t(user, 'confirm_service', server=title)}<br>"
        f"{_t(user, 'lbl_country')} {country_flags.label(row['name'])}<br>"
        f"{_t(user, 'lbl_price')} <code>{display_money(user, row['price'])}</code><br>"
        f"{_t(user, 'lbl_stock')} <code>{int(row.get('qty') or 0):,}</code>"
        "</blockquote>"
        f"<blockquote>{_t(user, 'rules_title')}<br>"
        f"• {_t(user, 'rule_wallet')}<br>"
        f"• {_t(user, 'rule_keep')}<br>"
        f"• {_t(user, 'rule_refund')}</blockquote>"
        f"<p>👇 <i>{_t(user, 'confirm_hint')}</i></p>"
    )


def bot_link(handle: str, start: str | None = None) -> str:
    """``https://t.me/<clone>?start=starting`` — the clone's own deep link.

    The main bot's successful-purchase card always ends with ``• Buy Now •``
    that opens the shop again; a clone uses **its own** username here, never
    the main bot's.
    """
    name = str(handle or "").strip().lstrip("@")
    if not name:
        return ""
    link = f"https://t.me/{name}"
    return f"{link}?start={start}" if start else link


def bought_text(account: dict, row: dict, number: str, price: float, *,
                server: int = 2) -> str:
    """“Number purchased” card, with this clone's own server wording."""
    title = (_t(account, "bought_title_s1") if int(server) == 1
             else _t(account, "bought_title"))
    return (
        f"<h2>{title}</h2>"
        "<blockquote>"
        f"{_t(account, 'lbl_country')} {_esc(row.get('name') or '')}<br>"
        f"{_t(account, 'lbl_number')} <code>+{_esc(str(number).lstrip('+'))}</code><br>"
        f"{_t(account, 'lbl_price_paid')} <code>{display_money(account, price)}</code><br>"
        f"{_t(account, 'lbl_balance')} "
        f"<code>{display_money(account, account.get('balance'))}</code>"
        "</blockquote>"
        f"<p>👇 <i>{_t(account, 'bought_hint')}</i></p>"
    )


def bought_markup(account: dict, *, code_id: str, number: str,
                  back_cb: str = "cl_home", back_key: str = "btn_menu",
                  server: int = 2):
    """Keyboard of the “number purchased” card — buyer side.

    The buyer is already inside the shop, so no Buy Now here: ``• Buy Now •``
    belongs to the **sales-log** post (see :func:`sales_log_markup`), exactly
    like the main bot's channel card.
    """
    reverse = "⬅️ " if not _t(account, back_key).startswith("⬅️") else ""
    return InlineKeyboardMarkup(inline_keyboard=[
        [premium_button(text=_t(account, "btn_get_code"),
                        callback_data=f"cl_code:{code_id}"),
         premium_button(text=_t(account, "btn_copy_number"),
                        copy_text=CopyTextButton(text=f"+{str(number).lstrip('+')}"))],
        [premium_button(text=f"{reverse}{_t(account, back_key)}",
                        callback_data=back_cb)],
    ])


def sales_log_markup(handle: str):
    """``• Buy Now •`` for the clone's own sales channel post.

    Opens **this clone's** deep link (``?start=starting``) — the same button the
    main bot puts under its sales-log cards. ``None`` when the bot has no
    username yet, so a card can never carry a broken link.
    """
    link = bot_link(handle, "starting")
    if not link:
        return None
    return InlineKeyboardMarkup(inline_keyboard=[
        [premium_button(text="• Buy Now •", url=link)]
    ])


def code_text(account: dict, number: str, code: str, password: str) -> str:
    return (
        f"<h2>{_t(account, 'code_title')}</h2>"
        "<blockquote>"
        f"{_t(account, 'lbl_number')} <code>+{_esc(str(number).lstrip('+'))}</code><br>"
        f"{_t(account, 'lbl_code')} <code>{_esc(code)}</code><br>"
        f"{_t(account, 'lbl_2fa')} <code>{_esc(password)}</code>"
        "</blockquote>"
    )


def account_text(account: dict, orders_count: int) -> str:
    joined = account.get("joined_at")
    joined_txt = joined.strftime("%d %b %Y") if hasattr(joined, "strftime") else "—"
    return (
        f"<h2>{_t(account, 'account_title')}</h2>"
        "<blockquote>"
        f"{_t(account, 'lbl_user_id')} <code>{account.get('_id')}</code><br>"
        f"{_t(account, 'lbl_username')} @{_esc(account.get('username') or 'N/A')}<br>"
        f"{_t(account, 'lbl_balance')} <code>{display_money(account, account.get('balance'))}</code><br>"
        f"{_t(account, 'lbl_orders')} <code>{orders_count}</code><br>"
        f"{_t(account, 'lbl_joined')} <code>{joined_txt}</code>"
        "</blockquote>"
    )


def more_text(user: dict | None = None) -> str:
    return (f"<h2>{_t(user, 'more_title')}</h2>"
            f"<blockquote>{_t(user, 'more_body')}</blockquote>")


def balance_text(account: dict) -> str:
    return (
        f"<h2>{_t(account, 'balance_title')}</h2>"
        "<blockquote>"
        f"{_t(account, 'lbl_available')} "
        f"<code>{display_money(account, account.get('balance'))}</code><br>"
        f"{_t(account, 'lbl_earned')} "
        f"<code>{display_money(account, account.get('earned'))}</code><br>"
        f"{_t(account, 'lbl_referrals')} <code>{int(account.get('referrals') or 0)}</code>"
        "</blockquote>"
        f"<p>👇 <i>{_t(account, 'balance_hint')}</i></p>"
    )


def refer_text(account: dict, bot_username: str, percent: float,
               user: dict | None = None) -> str:
    handle = (bot_username or "").lstrip("@") or "your_bot"
    link = f"https://t.me/{handle}?start=ref_{account.get('_id')}"
    user = user or account
    return (
        f"<h2>{_t(user, 'refer_title')}</h2>"
        "<blockquote>"
        f"{_t(user, 'lbl_commission')} "
        f"<code>{_t(user, 'refer_commission', percent=f'{float(percent):g}')}</code><br>"
        f"{_t(user, 'lbl_your_referrals')} "
        f"<code>{int(account.get('referrals') or 0)}</code><br>"
        f"{_t(user, 'lbl_earned_so_far')} "
        f"<code>{display_money(user, account.get('earned'))}</code>"
        "</blockquote>"
        f"<blockquote>{_t(user, 'lbl_your_link')}<br>"
        f"<code>{link}</code></blockquote>"
        f"<p>👇 <i>{_t(user, 'refer_hint')}</i></p>"
    )


def refer_markup(account: dict, bot_username: str,
                 user: dict | None = None) -> InlineKeyboardMarkup:
    handle = (bot_username or "").lstrip("@") or "your_bot"
    link = f"https://t.me/{handle}?start=ref_{account.get('_id')}"
    user = user or account
    return InlineKeyboardMarkup(inline_keyboard=[
        [premium_button(text=_t(user, "btn_copy_invite"),
                        copy_text=CopyTextButton(text=link))],
        [premium_button(text=f"⬅️ {label(user, 'back')}", callback_data="cl_home")],
    ])


def settings_text(account: dict) -> str:
    language = i18n.language_name(account.get("language") or "en")
    code = account.get("currency") or "INR"
    symbol, cur_name = i18n.CURRENCIES.get(code, i18n.CURRENCIES["INR"])
    return (
        f"<h2>{_t(account, 'settings_title')}</h2>"
        "<blockquote>"
        f"{_t(account, 'lbl_language')} <code>{_esc(language)}</code><br>"
        f"{_t(account, 'lbl_currency')} <code>{symbol} {_esc(cur_name)}</code>"
        "</blockquote>"
        f"<p>👇 <i>{_t(account, 'settings_hint')}</i></p>"
    )


def settings_markup(account: dict) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=[
        [premium_button(text=f"🌐 {label(account, 'language')}",
                        callback_data="cl_language")],
        [premium_button(text=f"💱 {label(account, 'currency')}",
                        callback_data="cl_currency")],
        [premium_button(text=f"⬅️ {label(account, 'back')}", callback_data="cl_more")],
    ])


# ===================== recharge texts =====================
def provider_label(user: dict | None, key: str) -> str:
    """Localised provider name (falls back to the English spec title)."""
    spec = PROVIDERS.get(key) or {}
    default = str(spec.get("title") or key)
    text = _t(user, f"pay_name_{key}")
    return default if text == f"pay_name_{key}" else text


def provider_tagline(user: dict | None, key: str) -> str:
    spec = PROVIDERS.get(key) or {}
    default = str(spec.get("tagline") or "")
    text = _t(user, f"pay_tag_{key}")
    return default if text == f"pay_tag_{key}" else text


def recharge_text(cfg: dict, methods: list[str], user: dict | None = None) -> str:
    minimum = float(cfg.get("min_deposit") or DEFAULT_MIN_DEPOSIT)
    lines = []
    for key in methods:
        spec = PROVIDERS[key]
        lines.append(f"{spec['emoji']} <b>{provider_label(user, key)}</b> — "
                     f"{_esc(provider_tagline(user, key))}")
    if not lines:
        lines = [_t(user, "recharge_none")]
    return (
        f"<h2>{_t(user, 'recharge_title')}</h2>"
        "<blockquote>"
        f"{_t(user, 'lbl_min_deposit')} <code>{display_money(user, minimum)}</code><br>"
        f"{_t(user, 'lbl_rate')} <code>1 USDT = ₹{i18n.USD_RATE:,.0f}</code><br>"
        f"{_t(user, 'lbl_credit')}"
        "</blockquote>"
        "<blockquote>" + "<br>".join(lines) + "</blockquote>"
        f"<p>👇 <i>{_t(user, 'recharge_choose')}</i></p>"
    )


def recharge_markup(methods: list[str], user: dict | None = None) -> InlineKeyboardMarkup:
    rows = []
    for key in methods:
        spec = PROVIDERS[key]
        rows.append([premium_button(text=f"{spec['emoji']} {provider_label(user, key)}",
                                    callback_data=f"cl_pay:{key}")])
    rows.append([premium_button(text=f"⬅️ {label(user, 'back')}", callback_data="cl_home")])
    return InlineKeyboardMarkup(inline_keyboard=rows)


def fampay_pay_text(cfg: dict, user: dict | None = None) -> str:
    upi = cfg.get("fampay_upi") or "—"
    payee = cfg.get("fampay_name") or "—"
    return (
        f"<h2>{_t(user, 'pay_upi_title')}</h2>"
        "<blockquote>"
        f"{_t(user, 'lbl_upi')} <code>{_esc(upi)}</code><br>"
        f"{_t(user, 'lbl_payee')} <code>{_esc(payee)}</code><br>"
        f"{_t(user, 'lbl_minimum')} <code>{display_money(user, 10)}</code>"
        "</blockquote>"
        f"<blockquote>{_t(user, 'pay_upi_steps')}</blockquote>"
    )


def binance_pay_text(cfg: dict, user: dict | None = None) -> str:
    return (
        f"<h2>{_t(user, 'pay_binance_title')}</h2>"
        f"<blockquote>{_t(user, 'pay_binance_steps', rate=f'{i18n.USD_RATE:,.0f}')}"
        "</blockquote>"
        "<blockquote>"
        f"{_t(user, 'lbl_rate')} <code>1 USDT = ₹{i18n.USD_RATE:,.0f}</code><br>"
        f"{_t(user, 'lbl_minimum')} <code>{MIN_USDT} USDT</code>"
        "</blockquote>"
    )


def manual_pay_text(cfg: dict, user: dict | None = None) -> str:
    return (
        f"<h2>{_t(user, 'pay_manual_title')}</h2>"
        "<blockquote>"
        f"{_t(user, 'lbl_upi')} <code>{_esc(cfg.get('manual_upi_id') or '—')}</code><br>"
        f"{_t(user, 'lbl_payee')} <code>{_esc(cfg.get('manual_upi_name') or '—')}</code>"
        "</blockquote>"
        f"<blockquote>{_t(user, 'pay_manual_steps')}</blockquote>"
    )


def invoice_text(amount: float, user: dict | None = None) -> str:
    return (
        f"<h2>{_t(user, 'invoice_title')}</h2>"
        "<blockquote>"
        f"{_t(user, 'lbl_amount')} <code>{display_money(user, amount)}</code><br>"
        f"{_t(user, 'lbl_credit_usdt')} <code>{amount / i18n.USD_RATE:,.2f} USDT</code><br>"
        f"{_t(user, 'lbl_coins')} USDT, BTC, ETH, TRX, LTC<br>"
        f"{_t(user, 'lbl_valid')} <code>30</code>"
        "</blockquote>"
        f"<p>👇 <i>{_t(user, 'invoice_hint')}</i></p>"
    )


def pay_amount_text(cfg: dict, user: dict | None = None) -> str:
    minimum = money(cfg.get("min_deposit") or DEFAULT_MIN_DEPOSIT)
    return (
        f"<h2>{_t(user, 'lbl_amount')}</h2>"
        f"<blockquote>{_t(user, 'pay_amount_prompt', minimum=minimum)}</blockquote>"
        "<blockquote>"
        f"{_t(user, 'lbl_rate')} <code>1 USDT = ₹{i18n.USD_RATE:,.0f}</code>"
        "</blockquote>"
    )


def verified_text(account: dict, amount: float) -> str:
    return (
        f"<h2>{_t(account, 'pay_verified_title')}</h2>"
        f"<blockquote>{_t(account, 'pay_verified_body', amount=money(amount), balance=display_money(account, account.get('balance')))}"
        "</blockquote>"
    )


def support_text(user: dict | None = None, handle: str = "") -> str:
    return (
        f"<h2>{_t(user, 'support_title')}</h2>"
        "<blockquote>"
        f"{_t(user, 'support_body')}<br>@{_esc(handle)}"
        "</blockquote>"
    )


def ask_amount_markup(back_callback: str = "cl_recharge",
                      user: dict | None = None) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=[
        [premium_button(text=_t(user, "btn_cancel"), callback_data=back_callback)],
    ])


def amount_entry_markup(callback: str, user: dict | None = None) -> InlineKeyboardMarkup:
    """One “Cancel” under an amount prompt."""
    return InlineKeyboardMarkup(inline_keyboard=[
        [premium_button(text=_t(user, "btn_cancel"), callback_data=callback)],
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
        f"🏷 <b>Profit S1:</b> <code>{profit_percent(cfg, server=1):g}%</code> · "
        f"<b>S2:</b> <code>{profit_percent(cfg, server=2):g}%</code><br>"
        f"💰 <b>Min deposit:</b> "
        f"<code>{money(cfg.get('min_deposit') or DEFAULT_MIN_DEPOSIT)}</code>"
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


def profit_percent(cfg: dict, fallback: float = 0.0, *, server: int = 2) -> float:
    """Profit % for one server (Server 1 and Server 2 are set separately)."""
    return effective_profit(cfg, server, fallback)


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
            f"🔗 <b>Connection:</b> <code>secured default</code><br>"
            f"📡 <b>Status:</b> {api_status_line(cfg)}"
            "</blockquote>"
            f"<blockquote>{stock_summary(cfg)}</blockquote>"
            "<blockquote>The connection is fixed and secured by the store — nothing to "
            "set here and nothing to share.</blockquote>"
            "<p>👇 <i>Tap <b>Check Stock &amp; Balance</b> to test the key against the "
            "store right now.</i></p>"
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
            f"📈 <b>Profit · Server 1 (Main Server):</b> "
            f"<code>{profit_percent(cfg, server=1):g}%</code><br>"
            f"📈 <b>Profit · Server 2 (Good Quality):</b> "
            f"<code>{profit_percent(cfg, server=2):g}%</code><br>"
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
            "<b>➕ Add Balance</b> — put money into a user's wallet (a manual payment, "
            "a goodwill credit, a refund you handled yourself).<br>"
            "<b>✂️ Cut Balance</b> — take money back from a user's wallet (a charge, "
            "a mistake, a refund you handled yourself).<br>"
            "The user is notified, the new balance is logged for you, and a cut wallet "
            "can never go below zero."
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
            f"🔑 <b>Codes delivered:</b> <code>{stats.get('codes', 0):,}</code><br>"
            f"🚀 <b>SMM orders:</b> <code>{stats.get('smm_orders', 0):,}</code> · "
            f"<code>{money(stats.get('smm_sales'))}</code>"
            "</blockquote>"
            "<p>👇 <i>Live numbers from your own database.</i></p>"
        )
    return "<h2>Admin</h2>"


def _ago(value) -> str:
    """``2 min ago`` for a stored check timestamp (datetime or epoch float)."""
    moment = value
    if moment in (None, ""):
        return "never"
    try:
        if hasattr(moment, "timestamp") and not isinstance(moment, (int, float)):
            stamp = float(moment.timestamp())
        else:
            stamp = float(moment)
    except (TypeError, ValueError):
        return "never"
    import time as _time

    delta = max(0.0, _time.time() - stamp)
    if delta < 60:
        return "just now"
    if delta < 3600:
        return f"{int(delta // 60)} min ago"
    if delta < 86400:
        return f"{int(delta // 3600)} h ago"
    return f"{int(delta // 86400)} d ago"


def api_status_line(cfg: dict) -> str:
    """Verified / failed / not checked — from the stored stock-API probe."""
    if not str(cfg.get("api_key") or "").strip():
        return "⚪ <code>no key yet</code>"
    status = str(cfg.get("api_key_status") or "").strip()
    checked = _ago(cfg.get("api_key_checked_at"))
    if status == "ok":
        balance = cfg.get("api_key_balance")
        money_bit = ""
        try:
            if balance is not None:
                money_bit = f" · 💰 <code>{money(float(balance))}</code>"
        except (TypeError, ValueError):
            money_bit = ""
        return f"✅ <code>verified</code>{money_bit} · 🕒 <code>{_esc(checked)}</code>"
    if status:
        return (f"⚠️ <code>{_esc(_short(status, 60))}</code> · "
                f"🕒 <code>{_esc(checked)}</code>")
    return "🟡 <code>saved · not checked yet</code>"


def stock_summary(cfg: dict) -> str:
    """Compact sentence about the last stock scan the owner (or bot) ran."""
    info = cfg.get("api_key_stock") or {}
    if not isinstance(info, dict) or not info:
        return ("📦 <b>Stock:</b> <code>not scanned</code><br>"
                "Tap <b>Check Stock &amp; Balance</b> to load your live shelf.")
    countries = info.get("countries") or 0
    numbers = info.get("numbers") or 0
    try:
        countries = int(countries)
        numbers = int(numbers)
    except (TypeError, ValueError):
        countries, numbers = 0, 0
    return (
        f"📦 <b>Stock:</b> <code>{countries:,}</code> countries · "
        f"<code>{numbers:,}</code> numbers<br>"
        f"🕒 <b>Scanned:</b> <code>{_esc(_ago(info.get('at')))}</code>"
    )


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
            [premium_button(text="📦 Check Stock & Balance", callback_data="cl_stock")],
            [premium_button(text="🔍 Test Connection", callback_data="cl_apitest"),
             premium_button(text="🗑 Remove Key", callback_data="cl_apiclear")],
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
            [premium_button(
                text=f"📈 Server 1 Profit: {profit_percent(cfg, server=1):g}%",
                callback_data="cl_set:profit_s1")],
            [premium_button(
                text=f"📈 Server 2 Profit: {profit_percent(cfg, server=2):g}%",
                callback_data="cl_set:profit_s2")],
            [premium_button(text=f"SMM Profit: {float(cfg.get('profit_smm') or 0):g}%",
                            callback_data="cl_set:profit_smm")],
            [premium_button(
                text=f"💰 Min Deposit: {money(cfg.get('min_deposit') or DEFAULT_MIN_DEPOSIT)}",
                callback_data="cl_set:min_deposit")],
            [premium_button(
                text=f"🎁 Referral: {float(cfg.get('referral_percent') or DEFAULT_REFERRAL_PERCENT):g}%",
                callback_data="cl_set:referral_percent")],
        ]
    elif section == "users":
        rows = [
            [premium_button(text="➕ Add Balance", callback_data="cl_addbal")],
            [premium_button(text="✂️ Cut Balance", callback_data="cl_cutbal")],
        ]
    elif section == "stats":
        rows = [
            [premium_button(text="🚀 SMM Orders · History",
                            callback_data="cl_smm_all:0")],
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
