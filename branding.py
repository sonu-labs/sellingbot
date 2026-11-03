"""Shared runtime bot & channel branding for TGA Store | API.

Bot username
------------
The admin sets ``BOT_USERNAME`` in the environment.  When it is left empty,
the bot resolves its own username from Telegram (``get_me``) once at startup
via :func:`resolve_bot_username`; every module afterwards reads the cached
value through :func:`get_bot_username`, so all log messages, footers and deep
links show the same username everywhere.

Channel usernames
-----------------
``UPDATES_CHANNEL`` / ``SALES_LOG_CHANNEL`` always come from the same
env-backed config values, so the channel shown in every log message stays
identical across the whole bot.

Premium emoji
-------------
:func:`log_footer` embeds the branded Premium Telegram-plane custom emoji so
every log-channel post carries Premium emoji styling as well.
"""

from __future__ import annotations

import os
from html import escape
from typing import Any

try:
    # config is the single source of truth, but it requires the main env vars
    # (BOT_TOKEN, ADMIN_IDS, MONGO_URI) at import time — fall back to direct
    # env reads when imported standalone (tooling, tests, partial setups).
    from config import (
        BOT_USERNAME as _CFG_BOT_USERNAME,
        UPDATES_CHANNEL as _CFG_UPDATES_CHANNEL,
        SALES_LOG_CHANNEL as _CFG_SALES_LOG_CHANNEL,
    )
except Exception:  # pragma: no cover - standalone/partial env only
    _CFG_BOT_USERNAME = os.getenv("BOT_USERNAME", "")
    _CFG_UPDATES_CHANNEL = os.getenv("UPDATES_CHANNEL", "TGAForu")
    _CFG_SALES_LOG_CHANNEL = os.getenv("SALES_LOG_CHANNEL", "twalllogs")

# The admin-set env username wins; when empty this cache is filled from get_me.
_RUNTIME_BOT_USERNAME = (_CFG_BOT_USERNAME or "").lstrip("@")


def get_bot_username() -> str:
    """Return the admin-set env username, or the get_me-resolved username."""
    return _RUNTIME_BOT_USERNAME


async def resolve_bot_username(bot: Any) -> str:
    """Resolve the live bot username from Telegram when env did not set one.

    Called once from ``main()`` at startup; safe to call again — an env-set or
    already-resolved value is returned without another API round-trip.
    """
    global _RUNTIME_BOT_USERNAME
    if _RUNTIME_BOT_USERNAME:
        return _RUNTIME_BOT_USERNAME
    try:
        me = await bot.get_me()
    except Exception:
        return _RUNTIME_BOT_USERNAME
    username = (getattr(me, "username", "") or "").lstrip("@")
    if username:
        _RUNTIME_BOT_USERNAME = username
    return _RUNTIME_BOT_USERNAME


# The public name shown to buyers. Provider / panel names (TGPVA, TG-Lion,
# TemporaSMS, LZT Market, SMM panels, ...) are internal and must never appear
# on a user-side screen: every "where did this number come from" line shows
# this label instead.
PROVIDER_LABEL = "TGA Store"


def provider_label() -> str:
    """Public label for anything the user would otherwise read as a supplier."""
    return PROVIDER_LABEL


def updates_channel() -> str:
    """Updates channel username — the same env-backed value everywhere."""
    return (_CFG_UPDATES_CHANNEL or "").lstrip("@")


def sales_log_channel() -> str:
    """Sales-log channel username — the same env-backed value everywhere."""
    return (_CFG_SALES_LOG_CHANNEL or "").lstrip("@")


def bot_deep_link(start: str | None = None) -> str:
    """Return the t.me link to the bot with an optional ``?start=`` payload."""
    username = get_bot_username()
    link = f"https://t.me/{username}" if username else "https://t.me/"
    return f"{link}?start={start}" if start else link


def log_footer(bot_username: str | None = None, channel: str | None = None) -> str:
    """Standard Premium footer for every log-channel post.

    ``• ✈️ @bot_username || @updates_channel`` — the plane is the branded
    Premium custom emoji; both handles come from the single runtime/env source
    so they are identical in every log message.
    """
    from rich_messages import tg_icon  # local import: rich_messages needs aiogram

    username = get_bot_username() if bot_username is None else (bot_username or "")
    chan = updates_channel() if channel is None else (channel or "")
    parts = []
    if username:
        parts.append(f"@{escape(username)}")
    if chan:
        parts.append(f"@{escape(chan)}")
    tail = " || ".join(parts)
    return f"<b>• {tg_icon()} {tail}</b>" if tail else f"<b>• {tg_icon()}</b>"
