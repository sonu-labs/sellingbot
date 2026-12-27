"""One sales-log card for every server (S1, S2, S3, All-Apps, Server 4, SMM).

Before this module every flow built its own message, so the public sales-log
channel showed six different layouts (different headers, emoji, masking and
footer).  Everything is now rendered here, in the Server 3 style:

    New Number Purchase Successful
    ┌ 🌍 Country: 🇲🇲 Myanmar
    │ 📲 Application: Telegram
    │ 📞 Number: +95977481****00
    │ 🔑 Code: •••••• (spoiler)
    │ 🌐 Server: (3)
    │ 🔐 Password: •••• (spoiler)
    └ 💰 Price: ₹25.50
    • ✈️ @bot || @updates

Rules kept in one place:

* the word **Code** is used everywhere, never the old three-letter label;
* the tick is the owner-supplied Premium custom emoji ``4913490501279154993``;
* numbers are masked the same way in every server (first part visible, last two
  digits visible, the middle hidden);
* the footer always carries the bot username **and** the updates channel;
* no unverified app-specific custom-emoji ids are used for the application row
  (they render as random artwork), only the pack-verified 📲.
"""

from __future__ import annotations

import re
from html import escape

# Owner-supplied Premium custom emoji for the "success" tick in log posts.
TICK_EMOJI_ID = "4913490501279154993"

# Server label shown in the "Server:" row, identical in style everywhere.
SERVER_LABELS = {
    "s1": "(1)",
    "s2": "(2)",
    "s3": "(3)",
    "s4": "(4)",
    "allapps": "All Apps",
    "smm": "SMM",
}

APP_ICON = "📲"

# Placeholder shown in the public sales channel instead of the real code.
MASKED_CODE = "••••••"


def tick() -> str:
    """Premium ✅ used in every log header."""
    return f'<tg-emoji emoji-id="{TICK_EMOJI_ID}">✅</tg-emoji>'


def server_label(server) -> str:
    key = str(server or "").strip()
    return SERVER_LABELS.get(key.lower(), key or SERVER_LABELS["s3"])


def mask_number(number) -> str:
    """Mask a phone number the same way in every log: ``+95977481****00``.

    The first part stays visible for identification, the last two digits stay
    visible so a buyer can match their order, and the middle is replaced.
    """
    raw = str(number or "").strip()
    if not raw or raw.lower() in {"unknown", "hidden", "none", "n/a"}:
        return "Hidden"
    digits = re.sub(r"\D", "", raw)
    if not digits:
        return escape(raw)
    if len(digits) <= 6:
        return f"+{digits[:2]}****"
    return f"+{digits[:-4]}****{digits[-2:]}"


def _country(value) -> str:
    if not value:
        return ""
    try:
        import country_flags

        return country_flags.label(value)
    except Exception:  # pragma: no cover - country_flags is always available
        return escape(str(value))


def _row(icon: str, label: str, value: str, *, plain: bool = False) -> str:
    body = value if plain else value
    return f"{icon} <b>{label}:</b> {body}"


def _app_row(application, icon: str = APP_ICON) -> str:
    """``📲 Application: Telegram`` — the icon is always the verified 📲.

    App-specific custom-emoji ids from the owner's notes turned out to render
    as unrelated artwork (random faces) in the log channel, so the log
    card uses the pack-verified 📲 that every client renders correctly.
    """
    if not application:
        return ""
    return f"{icon} <b>Application:</b> {escape(str(application))}"


def card(
    *,
    country=None,
    application=None,
    number=None,
    code=None,
    password=None,
    server=None,
    price=None,
    route=None,
    buyer=None,
    user_id=None,
    balance=None,
    profit=None,
    header: str = "New Number Purchase Successful",
    code_hidden: bool = True,
    footer: str | None = None,
    via_clone=None,
) -> str:
    """Build the shared card. Public and admin logs differ only by the extra rows."""
    rows: list[str] = []
    country_text = _country(country)
    if country_text:
        rows.append(_row("🌍", "Country", country_text))
    app_text = _app_row(application)
    if app_text:
        rows.append(app_text)
    if route:
        rows.append(_row("🌐", "Route", f"<code>{escape(str(route))}</code>"))
    if number:
        rows.append(_row("📞", "Number", f"<code>{mask_number(number)}</code>"))
    if code:
        safe_code = escape(str(code))
        if code_hidden:
            rows.append(_row("🔑", "Code", f"<span class='tg-spoiler'>{safe_code}</span>"))
        else:
            rows.append(_row("🔑", "Code", f"<code>{safe_code}</code>"))
    if server:
        rows.append(_row("🌐", "Server", escape(server_label(server))))
    if password:
        rows.append(
            _row("🔐", "Password", f"<span class='tg-spoiler'>{escape(str(password))}</span>")
        )
    if price is not None and str(price) != "":
        rows.append(_row("💰", "Price", f"<code>{escape(str(price))}</code>"))
    if buyer:
        rows.append(_row("👤", "Buyer", buyer))
    if user_id:
        rows.append(_row("🆔", "User ID", f"<code>{escape(str(user_id))}</code>"))
    if balance is not None and str(balance) != "":
        rows.append(_row("💳", "Balance", f"<code>{escape(str(balance))}</code>"))
    if profit is not None and str(profit) != "":
        rows.append(_row("📈", "Profit", f"<code>{escape(str(profit))}</code>"))
    if via_clone:
        # A clone bot sold it: the very same card plus one line *inside* the
        # blockquote. Only the text is shown — never the clone's username.
        rows.append(f"🛒 <b>{escape(str(via_clone))}</b>")

    body = "\n".join(rows)
    text = f"<h2>{tick()} {escape(header)}</h2><blockquote>{body}</blockquote>"
    if footer is not None:
        text += f"<p>{footer}</p>"
    return text


def log_footer(bot_username: str | None = None, channel: str | None = None) -> str:
    """Standard Premium footer — bot username **and** updates channel."""
    try:
        from branding import log_footer as _brand_footer

        return _brand_footer(bot_username, channel)
    except Exception:  # pragma: no cover - branding is always importable
        return ""


def public_card(**kwargs) -> str:
    """Sales-channel card: same rows as the admin one, no buyer details.

    The activation code is always masked here, even when a caller passes the
    real one: the sales channel is public, so the layout stays identical to the
    admin card while the secret never leaves the buyer's chat and the admin log.
    """
    kwargs.setdefault("footer", log_footer())
    if kwargs.get("code"):
        kwargs["code"] = MASKED_CODE
    kwargs.setdefault("code_hidden", False)
    kwargs.pop("buyer", None)
    kwargs.pop("user_id", None)
    kwargs.pop("balance", None)
    kwargs.pop("profit", None)
    # ``via_clone`` stays: a clone sale is announced on the store's own channel.
    return card(**kwargs)


def admin_card(**kwargs) -> str:
    """Admin-log card: identical layout with the buyer rows and the real code."""
    kwargs.setdefault("footer", None)
    kwargs.setdefault("code_hidden", False)
    return card(**kwargs)


def smm_card(*, platform=None, service=None, quantity=None, price=None, link_label=None,
             extras: tuple = (), footer: str | None = None, via_clone=None) -> str:
    """SMM order post in exactly the same card style."""
    rows: list[str] = []
    if platform:
        rows.append(_row("🚀", "Platform", escape(str(platform))))
    if service:
        rows.append(_row("🎯", "Service", escape(str(service))))
    if quantity is not None:
        rows.append(_row("🔢", "Quantity", f"<code>{escape(str(quantity))}</code>"))
    if price is not None:
        rows.append(_row("💵", "Price", f"<code>{escape(str(price))}</code>"))
    if link_label:
        rows.append(_row("🔗", "Link", escape(str(link_label))))
    rows.extend(extras)
    if via_clone:
        # Same line as a clone number sale: the card is the store's own, plus
        # one row that says a clone bot sold it.
        rows.append(f"🛒 <b>{escape(str(via_clone))}</b>")
    body = "\n".join(rows)
    text = f"<h2>{tick()} New SMM Order Placed</h2><blockquote>{body}</blockquote>"
    if footer is not None:
        text += f"<p>{footer}</p>"
    return text
