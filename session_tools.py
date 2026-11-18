"""Read a Telegram account's login **Code** and generate sessions — self service.

Both tools live in the main bot's ``➕ More`` menu under
**``🔐 Read & Generate Session``**:

* **Read Code** — the user sends his account's session in any shape
  (``StringSession`` string, ``.session`` file, ``.zip`` holding one, ``.txt``
  with the string). The bot connects with it, reads the newest message of
  Telegram's own service chat and shows the login **Code**, with a button to
  read it again.
* **Generate Session** — the user sends his phone number, Telegram sends a login
  code, he sends that code (plus the two-step password when the account has one)
  and the bot returns the same account in every shape:

  ==================  ==========================================================
  ``StringSession``   the text string, shown in the chat and attached as a file
  ``.session``        the Telethon SQLite session file
  ``.zip``            both files above packed in one archive
  ==================  ==========================================================

Nothing is stored: a session lives in this module's memory only while a "read
again" button is still useful (15 minutes) and every temporary file is removed in
a ``finally`` block. A session string, a login code and a two-step password are
never written to a log, a database or the admin log.

The word "OTP" is deliberately absent from every screen: it is always **Code**.
"""

from __future__ import annotations

import asyncio
import logging
import re
import tempfile
import time
import zipfile
from pathlib import Path

from aiogram import F
from aiogram.filters import Command, StateFilter
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.types import (
    CallbackQuery,
    CopyTextButton,
    FSInputFile,
    InlineKeyboardMarkup,
    Message,
)

from i18n import tr
from rich_messages import premium_button, safe_edit_or_send

logger = logging.getLogger("session_tools")

# Telegram's own service chat: every login code of a user account lands here.
TELEGRAM_SERVICE_CHAT = 777000
# Telegram login codes are 5 digits (older/rare ones 6).
CODE_PATTERN = re.compile(r"\b(\d{5,6})\b")
# One upload may not be bigger than this; a session file is only a few KB.
MAX_UPLOAD_BYTES = 4 * 1024 * 1024
# A connect / sign-in attempt may not hang forever.
NET_TIMEOUT = 60
# How long a read session stays in memory for the "read again" button.
READ_CACHE_TTL = 15 * 60

CALLBACK_MENU = "sess_menu"
CALLBACK_READ = "sess_read"
CALLBACK_AGAIN = "sess_again"
CALLBACK_GENERATE = "sess_gen"
CALLBACK_CANCEL = "sess_cancel"
CALLBACK_DEVICES = "sess_devices"
CALLBACK_KICK = "sess_kick"


class SessionStates(StatesGroup):
    read_source = State()
    phone = State()
    code = State()
    password = State()


# ==========================================================================
#  pure helpers (no network, no aiogram — easy to test)
# ==========================================================================
def service_chat_id() -> int:
    """The chat Telegram itself uses to deliver account login codes."""
    return TELEGRAM_SERVICE_CHAT


def find_code(text) -> str:
    """The login **Code** inside one Telegram message (``""`` when absent)."""
    match = CODE_PATTERN.search(str(text or ""))
    return match.group(1) if match else ""


def looks_like_string_session(value) -> bool:
    """True for a Telethon ``StringSession`` string (one long base64-ish token)."""
    raw = str(value or "").strip()
    if len(raw) < 100 or any(ch.isspace() for ch in raw):
        return False
    return bool(re.fullmatch(r"[A-Za-z0-9_\-+/=]+", raw))


def normalize_phone(value) -> str:
    """``+91 98765 43210`` → ``+919876543210``; ``""`` when it is not a number."""
    raw = str(value or "").strip()
    if not raw:
        return ""
    digits = re.sub(r"\D", "", raw)
    try:
        from telethon.utils import parse_phone

        normalized = parse_phone(raw)
    except Exception:
        normalized = None
    if normalized:
        return f"+{normalized}"
    return f"+{digits}" if len(digits) >= 8 else ""


def mask_phone(phone) -> str:
    """Show only the country part and the last two digits: ``+91***10``."""
    digits = re.sub(r"\D", "", str(phone or ""))
    if len(digits) < 6:
        return "••••••"
    return f"+{digits[:-6]}***{digits[-2:]}"


def safe_extract(zip_path, target_dir) -> list[Path]:
    """Extract a zip into ``target_dir`` without ever leaving it (no zip-slip)."""
    target = Path(target_dir)
    target.mkdir(parents=True, exist_ok=True)
    found: list[Path] = []
    with zipfile.ZipFile(zip_path) as archive:
        for info in archive.infolist():
            if info.is_dir():
                continue
            name = Path(str(info.filename or "").replace("\\", "/")).name
            if not name:
                continue
            destination = target / name
            if destination.resolve().parent != target.resolve():
                continue                               # crafted path — skip it
            with archive.open(info) as source, open(destination, "wb") as out:
                out.write(source.read())
            found.append(destination)
    return found


def find_session_file(paths) -> Path | None:
    """The first ``.session`` file inside an extracted archive."""
    for path in paths:
        if Path(path).suffix.lower() == ".session":
            return Path(path)
    return None


def read_text_session(path) -> str:
    """The StringSession stored in a ``.txt`` / ``.json`` file (``""`` if none)."""
    try:
        text = Path(path).read_text(encoding="utf-8", errors="ignore")
    except OSError:
        return ""
    if looks_like_string_session(text.strip()):
        return text.strip()
    for line in text.splitlines():
        candidate = line.strip().strip('"').strip(",")
        if looks_like_string_session(candidate):
            return candidate
    return ""


def build_zip(paths, zip_path) -> Path:
    """Pack the given files (flat names) into one archive."""
    destination = Path(zip_path)
    with zipfile.ZipFile(destination, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        for path in paths:
            path = Path(path)
            if path.is_file():
                archive.write(path, arcname=path.name)
    return destination


def mask_session(value, keep: int = 10) -> str:
    """A short, safe preview of a session string (never the real thing)."""
    raw = str(value or "")
    if len(raw) <= keep * 2:
        return "•" * 8
    return f"{raw[:keep]}…{raw[-keep:]}"


def api_credentials() -> tuple[int, str]:
    """Telegram application credentials from the environment (``(0, "")`` if unset)."""
    import os

    raw_id = (os.getenv("API_ID") or "").strip()
    api_hash = (os.getenv("API_HASH") or "").strip()
    try:
        api_id = int(raw_id)
    except (TypeError, ValueError):
        return 0, ""
    return (api_id, api_hash) if api_id and api_hash else (0, "")


def _telethon():
    """Import Telethon lazily so a missing dependency never breaks the bot."""
    from telethon import TelegramClient
    from telethon.sessions import SQLiteSession, StringSession

    return TelegramClient, StringSession, SQLiteSession


def describe_error(reason) -> str:
    """Map a technical failure to one of the translated reason lines."""
    word = str(reason or "").lower()
    if "unauth" in word or "authoriz" in word:
        return "sess_reason_unauthorized"
    if "empty" in word or "no_code" in word:
        return "sess_reason_empty"
    if "timeout" in word or "deadline" in word:
        return "sess_reason_timeout"
    return "sess_reason_generic"


# ==========================================================================
#  network helpers
# ==========================================================================
async def read_code(source, *, api_id, api_hash, limit: int = 15) -> dict:
    """Read the newest login code of the account behind ``source``.

    ``source`` is a ``StringSession`` string or the path of a ``.session``
    SQLite file. Returns ``{"code", "at", "error"}`` — never raises.
    """
    TelegramClient, StringSession, _SQLite = _telethon()
    client = None
    try:
        if isinstance(source, Path) or str(source).endswith(".session"):
            # Telethon appends the extension itself when it is missing.
            path = str(source)
            client = TelegramClient(path[: -len(".session")]
                                    if path.endswith(".session") else path,
                                    api_id, api_hash)
        else:
            client = TelegramClient(StringSession(str(source)), api_id, api_hash)
        await asyncio.wait_for(client.connect(), timeout=NET_TIMEOUT)
        if not await client.is_user_authorized():
            return {"code": "", "at": None, "error": "unauthorized"}
        async for message in client.iter_messages(TELEGRAM_SERVICE_CHAT,
                                                  limit=max(1, int(limit))):
            code = find_code(getattr(message, "message", "") or "")
            if code:
                return {"code": code, "at": getattr(message, "date", None), "error": ""}
        return {"code": "", "at": None, "error": "no_code"}
    except asyncio.TimeoutError:
        return {"code": "", "at": None, "error": "timeout"}
    except Exception as exc:
        logger.warning("session read failed: %s", type(exc).__name__)
        return {"code": "", "at": None, "error": type(exc).__name__}
    finally:
        if client is not None:
            try:
                await client.disconnect()
            except Exception:
                pass


def session_string(client) -> str:
    """The ``StringSession`` of a logged-in client (never logged)."""
    _client, StringSession, _SQLite = _telethon()
    return StringSession.save(client.session)


def write_sqlite_session(client, path) -> Path:
    """Write the client's credentials into a Telethon ``.session`` file."""
    _client, _StringSession, SQLiteSession = _telethon()
    destination = Path(path)
    if not destination.name.endswith(".session"):
        destination = destination.with_name(destination.name + ".session")
    session = client.session
    sqlite = SQLiteSession(str(destination)[: -len(".session")])
    try:
        sqlite.set_dc(session.dc_id, session.server_address, session.port)
        sqlite.auth_key = session.auth_key
        sqlite.save()
    finally:
        try:
            sqlite.close()
        except Exception:
            pass
    return destination


async def _open_client(source, api_id, api_hash):
    """Connect a client for the given session source (string or ``Path``)."""
    TelegramClient, StringSession, _SQLite = _telethon()
    if isinstance(source, Path):
        path = str(source)
        return TelegramClient(path[: -len(".session")]
                              if path.endswith(".session") else path,
                              api_id, api_hash)
    return TelegramClient(StringSession(str(source)), api_id, api_hash)


async def list_devices(source, *, api_id, api_hash) -> dict:
    """Every device logged in to the account: name, app, country, last active.

    Returns ``{"account": {...}, "devices": [...], "error": ""}`` — never raises.
    """
    from telethon.tl.functions.account import GetAuthorizationsRequest

    client = None
    try:
        client = await _open_client(source, api_id, api_hash)
        await asyncio.wait_for(client.connect(), timeout=NET_TIMEOUT)
        if not await client.is_user_authorized():
            return {"account": {}, "devices": [], "error": "unauthorized"}
        me = await client.get_me()
        result = await asyncio.wait_for(client(GetAuthorizationsRequest()),
                                        timeout=NET_TIMEOUT)
        devices = []
        for auth in getattr(result, "authorizations", []) or []:
            devices.append({
                "hash": int(getattr(auth, "hash", 0) or 0),
                "name": str(getattr(auth, "device_model", "") or ""),
                "platform": str(getattr(auth, "platform", "") or ""),
                "system": str(getattr(auth, "system_version", "") or ""),
                "app": str(getattr(auth, "app_name", "") or ""),
                "country": str(getattr(auth, "country", "") or ""),
                "ip": str(getattr(auth, "ip", "") or ""),
                "created": getattr(auth, "date_created", None),
                "active": getattr(auth, "date_active", None),
                "current": bool(getattr(auth, "current", False)),
            })
        devices.sort(key=lambda d: (not d["current"], d["name"].lower()))
        account = {
            "id": getattr(me, "id", None),
            "name": " ".join(part for part in (
                getattr(me, "first_name", "") or "",
                getattr(me, "last_name", "") or "") if part) or "—",
            "username": getattr(me, "username", None) or "",
            "phone": str(getattr(me, "phone", "") or ""),
        }
        return {"account": account, "devices": devices, "error": ""}
    except asyncio.TimeoutError:
        return {"account": {}, "devices": [], "error": "timeout"}
    except Exception as exc:
        logger.warning("device list failed: %s", type(exc).__name__)
        return {"account": {}, "devices": [], "error": type(exc).__name__}
    finally:
        if client is not None:
            try:
                await client.disconnect()
            except Exception:
                pass


async def terminate_device(source, auth_hash, *, api_id, api_hash) -> bool:
    """Log one device out of the account (``True`` on success)."""
    from telethon.tl.functions.account import ResetAuthorizationRequest

    client = None
    try:
        client = await _open_client(source, api_id, api_hash)
        await asyncio.wait_for(client.connect(), timeout=NET_TIMEOUT)
        if not await client.is_user_authorized():
            return False
        await asyncio.wait_for(
            client(ResetAuthorizationRequest(hash=int(auth_hash))),
            timeout=NET_TIMEOUT)
        return True
    except Exception as exc:
        logger.warning("device removal failed: %s", type(exc).__name__)
        return False
    finally:
        if client is not None:
            try:
                await client.disconnect()
            except Exception:
                pass


# ==========================================================================
#  texts (all five interface languages, single Premium emoji per place)
# ==========================================================================
def _t(user, key: str, **kwargs) -> str:
    """Translate ``key`` and fill ``{placeholders}`` — never raises."""
    text = tr(user, key)
    if not kwargs:
        return text
    try:
        return text.format(**kwargs)
    except (KeyError, IndexError, ValueError):
        return text


def menu_text(user=None) -> str:
    return _t(user, "sess_title")


def menu_markup(user=None) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=[
        [premium_button(text="📥 " + _t(user, "sess_read_btn"),
                        callback_data=CALLBACK_READ),
         premium_button(text="📤 " + _t(user, "sess_gen_btn"),
                        callback_data=CALLBACK_GENERATE)],
        [premium_button(text="⬅️ " + _t(user, "sess_more_btn"),
                        callback_data="more_menu")],
    ])


def read_prompt_text(user=None) -> str:
    return _t(user, "sess_read_prompt")


def back_markup(user=None) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=[
        [premium_button(text="⬅️ " + _t(user, "sess_tools_btn"),
                        callback_data=CALLBACK_MENU)],
    ])


def code_text(user, code: str, at=None) -> str:
    when = ""
    if at is not None:
        try:
            when = _t(user, "sess_code_when",
                      when=at.strftime("%d %b %Y · %H:%M UTC"))
        except Exception:
            when = ""
    return _t(user, "sess_code_title", code=code, when=when)


def code_markup(user, code: str) -> InlineKeyboardMarkup:
    rows = []
    if code:
        rows.append([
            premium_button(text="📋 " + _t(user, "sess_copy_code"),
                           copy_text=CopyTextButton(text=code)),
            premium_button(text="🔄 " + _t(user, "sess_read_again"),
                           callback_data=CALLBACK_AGAIN),
        ])
    rows.append([premium_button(text="📱 " + _t(user, "sess_dev_btn"),
                                callback_data=CALLBACK_DEVICES)])
    rows.append([premium_button(text="⬅️ " + _t(user, "sess_tools_btn"),
                               callback_data=CALLBACK_MENU)])
    return InlineKeyboardMarkup(inline_keyboard=rows)


def no_code_text(user, reason_key: str) -> str:
    return _t(user, "sess_no_code", reason=_t(user, reason_key))


def read_error_text(user, reason_key: str) -> str:
    return _t(user, "sess_read_error", reason=_t(user, reason_key))


def phone_prompt_text(user=None) -> str:
    return _t(user, "sess_phone_prompt")


def code_prompt_text(user, phone: str) -> str:
    return _t(user, "sess_code_prompt", phone=mask_phone(phone))


def password_prompt_text(user=None) -> str:
    return _t(user, "sess_pass_prompt")


def done_text(user, phone: str, me) -> str:
    """The account card: which number, name, username and ID were logged in."""
    name = " ".join(part for part in (
        getattr(me, "first_name", "") or "",
        getattr(me, "last_name", "") or "",
    ) if part) or "—"
    username = getattr(me, "username", None)
    number = str(getattr(me, "phone", "") or phone or "")
    return _t(user, "sess_done", phone=_show_phone(number), name=name,
              username=f"@{username}" if username else "—",
              userid=getattr(me, "id", "—"))


def string_text(user, value: str) -> str:
    return _t(user, "sess_string_msg", string=value)


def done_markup(user) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=[
        [premium_button(text="📱 " + _t(user, "sess_dev_btn"),
                        callback_data=CALLBACK_DEVICES)],
        [premium_button(text="📤 " + _t(user, "sess_gen_again"),
                        callback_data=CALLBACK_GENERATE)],
        [premium_button(text="⬅️ " + _t(user, "sess_tools_btn"),
                        callback_data=CALLBACK_MENU)],
    ])


def _show_phone(value) -> str:
    """The account's own number, exactly as Telegram reports it (private chat)."""
    raw = str(value or "").strip()
    if not raw:
        return "—"
    return raw if raw.startswith("+") else f"+{raw}"


def _fmt_moment(value) -> str:
    """A device timestamp: full date for creation, relative for last activity."""
    if value is None:
        return "—"
    try:
        stamp = value.timestamp() if hasattr(value, "timestamp") else float(value)
    except (TypeError, ValueError, OSError):
        return "—"
    from datetime import datetime, timezone

    moment = datetime.fromtimestamp(stamp, tz=timezone.utc)
    delta = max(0, int(time.time() - stamp))
    if delta < 90:
        return moment.strftime("%d %b %Y · %H:%M")
    for size, name in ((86400, "d"), (3600, "h"), (60, "m")):
        if delta >= size:
            return f"{moment.strftime('%d %b %Y')} · {delta // size}{name} ago"
    return moment.strftime("%d %b %Y · %H:%M")


def device_name(device: dict) -> str:
    """Human label of one logged-in device, e.g. ``iPhone 14 · iOS``."""
    name = str(device.get("name") or "").strip()
    platform = str(device.get("system") or device.get("platform") or "").strip()
    if not name:
        name = str(device.get("app") or "").strip()
    if not name:
        return ""
    if platform and platform.lower() not in name.lower():
        return f"{name} · {platform}"
    return name


def devices_text(user, devices, account=None, *, limit: int = 8) -> str:
    """The Manage Devices screen: every device that is logged in."""
    account = account or {}
    number = _show_phone(account.get("phone"))
    name = account.get("name") or "—"
    username = account.get("username")
    head = _t(user, "sess_dev_title", phone=number, name=name,
              username=f"@{username}" if username else "—",
              count=len(devices or []))
    if not devices:
        return _t(user, "sess_dev_none")
    blocks = []
    for index, device in enumerate(list(devices)[:limit], start=1):
        label = device_name(device) or _t(user, "sess_dev_unknown")
        row = [f"{index}. <b>{label}</b>"]
        details = [value for value in (
            str(device.get("app") or "").strip(),
            str(device.get("country") or "").strip(),
        ) if value]
        if details:
            row.append(f"🌍 {' · '.join(details)}")
        when = _fmt_moment(device.get("active") or device.get("created"))
        line = f"🕒 {when}"
        if device.get("current"):
            line += f" · {_t(user, 'sess_dev_current')}"
        row.append(line)
        blocks.append("<br>".join(row))
    body = "<br><br>".join(blocks)
    extra = ""
    if len(devices) > limit:
        extra = f"<p>➕ {len(devices) - limit} more</p>"
    return f"{head}<blockquote>{body}</blockquote>{extra}"


def devices_markup(user, devices) -> InlineKeyboardMarkup:
    """A Remove button for every device that is not this one."""
    rows = []
    removable = [d for d in (devices or []) if not d.get("current") and d.get("hash")]
    for index, device in enumerate(removable[:6], start=1):
        label = device_name(device) or _t(user, "sess_dev_unknown")
        # Telegram caps button text; a long device name is shortened.
        label = label if len(label) <= 24 else label[:23] + "…"
        rows.append([premium_button(
            text=f"🚪 {_t(user, 'sess_dev_kick_btn')} {index} · {label}",
            callback_data=f"{CALLBACK_KICK}:{device['hash']}")])
    rows.append([premium_button(text="🔄 " + _t(user, "sess_dev_refresh"),
                                callback_data=CALLBACK_DEVICES)])
    rows.append([premium_button(text="⬅️ " + _t(user, "sess_tools_btn"),
                                callback_data=CALLBACK_MENU)])
    return InlineKeyboardMarkup(inline_keyboard=rows)


# ==========================================================================
#  registration
# ==========================================================================
def register_session_handlers(dp, *, bot, users_col=None) -> None:
    """Wire ``🔐 Read & Generate Session`` into the main bot's dispatcher."""
    # Memory only — nothing is ever persisted. A read source stays just long
    # enough for the "read again" button; a login stays only during its flow.
    reads: dict[int, dict] = {}
    pending: dict[int, dict] = {}

    def _user(uid):
        if users_col is None:
            return {}
        try:
            return users_col.find_one({"_id": int(uid)}) or {}
        except Exception:
            return {}

    def _forget_read(uid) -> None:
        reads.pop(int(uid), None)

    async def _drop_pending(uid) -> None:
        entry = pending.pop(int(uid), None) or {}
        client = entry.get("client")
        if client is not None:
            try:
                await client.disconnect()
            except Exception:
                pass

    async def _send(message: Message, text: str, markup=None):
        return await message.answer(text, parse_mode="HTML", reply_markup=markup)

    async def _show(target, text: str, markup=None):
        return await safe_edit_or_send(bot, target, text, reply_markup=markup)

    # ------------------------------------------------------------------ menu
    @dp.callback_query(F.data == CALLBACK_MENU)
    async def cb_menu(cq: CallbackQuery, state: FSMContext):
        await state.clear()
        await _drop_pending(cq.from_user.id)
        _forget_read(cq.from_user.id)
        user = _user(cq.from_user.id)
        await _show(cq.message, menu_text(user), menu_markup(user))
        await cq.answer()

    @dp.callback_query(F.data == CALLBACK_CANCEL)
    async def cb_cancel(cq: CallbackQuery, state: FSMContext):
        await state.clear()
        await _drop_pending(cq.from_user.id)
        _forget_read(cq.from_user.id)
        user = _user(cq.from_user.id)
        await _show(cq.message, menu_text(user), menu_markup(user))
        await cq.answer(_t(user, "sess_cancelled"))

    @dp.message(Command("cancel"), StateFilter(
        SessionStates.read_source, SessionStates.phone,
        SessionStates.code, SessionStates.password))
    async def on_cancel(message: Message, state: FSMContext):
        await state.clear()
        await _drop_pending(message.from_user.id)
        _forget_read(message.from_user.id)
        user = _user(message.from_user.id)
        await _send(message, menu_text(user), menu_markup(user))

    # -------------------------------------------------------------- devices
    async def _device_source(uid):
        """Materialise the cached session of this user for a device listing."""
        cached = reads.get(int(uid))
        if not cached or time.time() - cached.get("at", 0) > READ_CACHE_TTL:
            return None, None
        workdir = tempfile.mkdtemp(prefix="sess-dev-")
        if cached.get("kind") == "string":
            return str(cached.get("value") or ""), workdir
        path = Path(workdir) / "account.session"
        path.write_bytes(cached.get("value") or b"")
        return path, workdir

    async def _show_devices(target, uid, user, *, edit: bool = True):
        source, workdir = await _device_source(uid)
        if source is None:
            text = _t(user, "sess_expired")
            markup = menu_markup(user)
            if edit:
                return await _show(target, text, markup)
            return await _send(target, text, markup)
        api_id, api_hash = api_credentials()
        try:
            if not api_id:
                payload = {"account": {}, "devices": [], "error": "config"}
            else:
                payload = await list_devices(source, api_id=api_id, api_hash=api_hash)
        finally:
            if workdir:
                _cleanup_dir(workdir)
        if payload.get("error"):
            text = read_error_text(user, describe_error(payload.get("error")))
            markup = menu_markup(user)
        else:
            text = devices_text(user, payload.get("devices"), payload.get("account"))
            markup = devices_markup(user, payload.get("devices"))
        if edit:
            return await _show(target, text, markup)
        return await _send(target, text, markup)

    @dp.callback_query(F.data == CALLBACK_DEVICES)
    async def cb_devices(cq: CallbackQuery, state: FSMContext):
        user = _user(cq.from_user.id)
        await _show_devices(cq.message, cq.from_user.id, user)
        await cq.answer()

    @dp.callback_query(F.data.startswith(CALLBACK_KICK + ":"))
    async def cb_kick(cq: CallbackQuery, state: FSMContext):
        user = _user(cq.from_user.id)
        raw = cq.data.split(":", 1)[1] if ":" in cq.data else ""
        try:
            auth_hash = int(raw)
        except (TypeError, ValueError):
            return await cq.answer(_t(user, "sess_dev_kick_fail"), show_alert=True)
        source, workdir = await _device_source(cq.from_user.id)
        if source is None:
            return await cq.answer(_t(user, "sess_expired"), show_alert=True)
        api_id, api_hash = api_credentials()
        try:
            ok = bool(api_id) and await terminate_device(
                source, auth_hash, api_id=api_id, api_hash=api_hash)
        finally:
            if workdir:
                _cleanup_dir(workdir)
        await cq.answer(_t(user, "sess_dev_kicked" if ok else "sess_dev_kick_fail"),
                        show_alert=not ok)
        await _show_devices(cq.message, cq.from_user.id, user)

    # ------------------------------------------------------------------ read
    async def _read_and_reply(message: Message, source, user) -> None:
        api_id, api_hash = api_credentials()
        if not api_id:
            return await _send(message, _t(user, "sess_busy"),
                               back_markup(user))
        workdir = tempfile.mkdtemp(prefix="sess-read-")
        local = source
        try:
            if isinstance(source, bytes):
                local = Path(workdir) / "account.session"
                local.write_bytes(source)
            result = await read_code(local, api_id=api_id, api_hash=api_hash)
        finally:
            _cleanup_dir(workdir)
        if result.get("code"):
            return await _send(message, code_text(user, result["code"],
                                                  result.get("at")),
                               code_markup(user, result["code"]))
        if str(result.get("error")) == "no_code":
            return await _send(message, no_code_text(user, "sess_reason_empty"),
                               code_markup(user, ""))
        return await _send(message,
                           read_error_text(user,
                                           describe_error(result.get("error"))),
                           back_markup(user))

    @dp.callback_query(F.data == CALLBACK_READ)
    async def cb_read(cq: CallbackQuery, state: FSMContext):
        user = _user(cq.from_user.id)
        await state.set_state(SessionStates.read_source)
        await _show(cq.message, read_prompt_text(user), back_markup(user))
        await cq.answer()

    @dp.callback_query(F.data == CALLBACK_AGAIN)
    async def cb_again(cq: CallbackQuery, state: FSMContext):
        user = _user(cq.from_user.id)
        cached = reads.get(int(cq.from_user.id))
        if not cached or time.time() - cached.get("at", 0) > READ_CACHE_TTL:
            await state.set_state(SessionStates.read_source)
            await _show(cq.message, read_prompt_text(user), back_markup(user))
            return await cq.answer(_t(user, "sess_reason_generic"))
        await cq.answer()
        await _read_and_reply(cq.message, cached.get("value"), user)
        await state.set_state(SessionStates.read_source)

    @dp.message(StateFilter(SessionStates.read_source), F.document)
    async def on_read_document(message: Message, state: FSMContext):
        user = _user(message.from_user.id)
        document = message.document
        if int(getattr(document, "file_size", 0) or 0) > MAX_UPLOAD_BYTES:
            return await _send(message, _t(user, "sess_file_big"),
                               back_markup(user))
        workdir = tempfile.mkdtemp(prefix="sess-upload-")
        try:
            name = str(getattr(document, "file_name", "") or "session.session")
            suffix = Path(name).suffix.lower() or ".session"
            local = Path(workdir) / f"upload{suffix}"
            await bot.download(document, destination=str(local))
            source = None
            if suffix == ".session":
                source = {"kind": "file", "value": local.read_bytes()}
            elif suffix == ".zip":
                extracted = safe_extract(local, Path(workdir) / "unzipped")
                session_file = find_session_file(extracted)
                if session_file is not None:
                    source = {"kind": "file", "value": session_file.read_bytes()}
                else:
                    for path in extracted:
                        text = read_text_session(path)
                        if text:
                            source = {"kind": "string", "value": text}
                            break
            else:
                text = read_text_session(local)
                if text:
                    source = {"kind": "string", "value": text}
            if source is None:
                return await _send(message, _t(user, "sess_file_bad"),
                                   back_markup(user))
            reads[int(message.from_user.id)] = dict(source, at=time.time())
            await _read_and_reply(message, source["value"], user)
        finally:
            _cleanup_dir(workdir)

    @dp.message(StateFilter(SessionStates.read_source))
    async def on_read_text(message: Message, state: FSMContext):
        user = _user(message.from_user.id)
        raw = (message.text or "").strip()
        if not raw:
            return await _send(message, _t(user, "sess_text_bad"),
                               back_markup(user))
        reads[int(message.from_user.id)] = {"kind": "string", "value": raw,
                                            "at": time.time()}
        await _read_and_reply(message, raw, user)

    # -------------------------------------------------------------- generate
    @dp.callback_query(F.data == CALLBACK_GENERATE)
    async def cb_generate(cq: CallbackQuery, state: FSMContext):
        user = _user(cq.from_user.id)
        await _drop_pending(cq.from_user.id)
        api_id, _api_hash = api_credentials()
        if not api_id:
            alert = re.sub(r"<[^>]+>", " ", _t(user, "sess_busy"))
            return await cq.answer(" ".join(alert.split())[:180],
                                   show_alert=True)
        await state.set_state(SessionStates.phone)
        await _show(cq.message, phone_prompt_text(user), back_markup(user))
        await cq.answer()

    @dp.message(StateFilter(SessionStates.phone))
    async def on_phone(message: Message, state: FSMContext):
        user = _user(message.from_user.id)
        phone = normalize_phone(message.text)
        if not phone:
            return await _send(message, _t(user, "sess_phone_bad"),
                               back_markup(user))
        api_id, api_hash = api_credentials()
        if not api_id:
            await state.clear()
            return await _send(message, _t(user, "sess_busy"))
        TelegramClient, StringSession, _SQLite = _telethon()
        client = TelegramClient(StringSession(), api_id, api_hash)
        try:
            await asyncio.wait_for(client.connect(), timeout=NET_TIMEOUT)
            sent = await asyncio.wait_for(client.send_code_request(phone),
                                          timeout=NET_TIMEOUT)
        except Exception as exc:
            logger.warning("session send code failed: %s", type(exc).__name__)
            try:
                await client.disconnect()
            except Exception:
                pass
            await state.clear()
            return await _send(message, _t(user, "sess_gen_failed"),
                               back_markup(user))
        pending[int(message.from_user.id)] = {
            "client": client,
            "phone": phone,
            "phone_code_hash": getattr(sent, "phone_code_hash", None),
            "at": time.time(),
        }
        await state.set_state(SessionStates.code)
        await _send(message, code_prompt_text(user, phone), back_markup(user))

    async def _finish(message: Message, state: FSMContext) -> None:
        uid = int(message.from_user.id)
        user = _user(uid)
        entry = pending.pop(uid, None) or {}
        client = entry.get("client")
        phone = entry.get("phone") or ""
        if client is None:
            await state.clear()
            return await _send(message, _t(user, "sess_expired"))
        workdir = tempfile.mkdtemp(prefix="sess-gen-")
        try:
            me = await client.get_me()
            string = session_string(client)
            # Memory only, so "Manage Devices" works right after this screen.
            reads[uid] = {"kind": "string", "value": string, "at": time.time()}
            txt_path = Path(workdir) / "session.txt"
            txt_path.write_text(string + "\n", encoding="utf-8")
            digits = re.sub(r"\D", "", phone) or "account"
            session_path = write_sqlite_session(
                client, Path(workdir) / f"{digits}.session")
            zip_path = build_zip([txt_path, session_path],
                                 Path(workdir) / f"{digits}-session.zip")
            await _send(message, done_text(user, phone, me), done_markup(user))
            await _send(message, string_text(user, string))
            for path, caption_key in (
                (txt_path, "sess_cap_txt"),
                (session_path, "sess_cap_session"),
                (zip_path, "sess_cap_zip"),
            ):
                try:
                    await message.answer_document(
                        FSInputFile(str(path)),
                        caption=f"<b>{_t(user, caption_key)}</b>",
                        parse_mode="HTML",
                    )
                except Exception as exc:      # one bad file never kills the rest
                    logger.warning("session file send failed: %s",
                                   type(exc).__name__)
        except Exception as exc:
            logger.warning("session generate failed: %s", type(exc).__name__)
            await _send(message, _t(user, "sess_gen_failed"), back_markup(user))
        finally:
            _cleanup_dir(workdir)
            try:
                await client.disconnect()
            except Exception:
                pass
            await state.clear()

    @dp.message(StateFilter(SessionStates.code))
    async def on_code(message: Message, state: FSMContext):
        uid = int(message.from_user.id)
        user = _user(uid)
        entry = pending.get(uid) or {}
        client = entry.get("client")
        if client is None:
            await state.clear()
            return await _send(message, _t(user, "sess_expired"))
        code = re.sub(r"\D", "", message.text or "")
        if not code:
            return await _send(message, _t(user, "sess_code_bad"),
                               back_markup(user))
        await _delete_message(message)
        try:
            await client.sign_in(entry.get("phone"), code=code,
                                 phone_code_hash=entry.get("phone_code_hash"))
        except Exception as exc:
            name = type(exc).__name__
            if name == "SessionPasswordNeededError":
                await state.set_state(SessionStates.password)
                return await _send(message, password_prompt_text(user),
                                   back_markup(user))
            logger.warning("session sign in failed: %s", name)
            if name == "PhoneCodeInvalidError":
                return await _send(message, _t(user, "sess_code_bad"),
                                   back_markup(user))
            await _drop_pending(uid)
            await state.clear()
            return await _send(message, _t(user, "sess_gen_failed"),
                               back_markup(user))
        await _finish(message, state)

    @dp.message(StateFilter(SessionStates.password))
    async def on_password(message: Message, state: FSMContext):
        uid = int(message.from_user.id)
        user = _user(uid)
        entry = pending.get(uid) or {}
        client = entry.get("client")
        if client is None:
            await state.clear()
            return await _send(message, _t(user, "sess_expired"))
        password = (message.text or "").strip()
        await _delete_message(message)
        try:
            await client.sign_in(password=password)
        except Exception as exc:
            logger.warning("session two-step failed: %s", type(exc).__name__)
            return await _send(message, _t(user, "sess_pass_bad"),
                               back_markup(user))
        await _finish(message, state)


async def _delete_message(message: Message) -> None:
    """Remove a sensitive message (the login code / the two-step password)."""
    try:
        await message.delete()
    except Exception:
        pass


def _cleanup_dir(path) -> None:
    """Delete a temporary directory and everything inside it."""
    try:
        for child in Path(path).iterdir():
            try:
                child.unlink()
            except OSError:
                pass
        Path(path).rmdir()
    except OSError:
        pass


__all__ = [
    "CALLBACK_AGAIN",
    "CALLBACK_DEVICES",
    "CALLBACK_KICK",
    "CALLBACK_CANCEL",
    "CALLBACK_GENERATE",
    "CALLBACK_MENU",
    "CALLBACK_READ",
    "CODE_PATTERN",
    "MAX_UPLOAD_BYTES",
    "SessionStates",
    "TELEGRAM_SERVICE_CHAT",
    "api_credentials",
    "build_zip",
    "code_markup",
    "code_prompt_text",
    "code_text",
    "describe_error",
    "device_name",
    "devices_markup",
    "devices_text",
    "done_markup",
    "done_text",
    "find_code",
    "find_session_file",
    "list_devices",
    "looks_like_string_session",
    "mask_phone",
    "mask_session",
    "menu_markup",
    "menu_text",
    "normalize_phone",
    "read_code",
    "read_prompt_text",
    "read_text_session",
    "register_session_handlers",
    "safe_extract",
    "service_chat_id",
    "session_string",
    "string_text",
    "terminate_device",
    "write_sqlite_session",
]
