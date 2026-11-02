"""Professional startup / restart report for the bot administrators.

Every time the process boots, ``main()`` builds one of these reports and sends
it to the admins plus the admin log channel, so a deploy/restart is never
silent.  The report is deliberately written in a formal operations style:

* status + restart time + boot time + session number
* version / build (git commit) / runtime / host
* one line per service (online or disabled)
* how many admins received the report

The module has no Mongo/Telegram/config dependency, which keeps it unit
testable without the production environment.
"""

from __future__ import annotations

import os
import platform
from datetime import datetime, timezone
from html import escape
from typing import Iterable, Mapping, Sequence


def _aware_utc(value: datetime | None) -> datetime | None:
    """Normalise Mongo datetimes (often naive) to timezone-aware UTC."""
    if not isinstance(value, datetime):
        return None
    if value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc)


def seconds_between(start: datetime | None, end: datetime | None) -> float | None:
    """Seconds between two datetimes, tolerating naive/aware mixes."""
    start_utc, end_utc = _aware_utc(start), _aware_utc(end)
    if start_utc is None or end_utc is None:
        return None
    return max(0.0, (end_utc - start_utc).total_seconds())


def format_duration(seconds: float | None) -> str:
    """``7325`` -> ``"2h 2m 5s"``; unknown values render as an em dash."""
    if seconds is None:
        return "—"
    total = max(0, int(seconds))
    days, remainder = divmod(total, 86400)
    hours, remainder = divmod(remainder, 3600)
    minutes, secs = divmod(remainder, 60)
    if days:
        return f"{days}d {hours}h {minutes}m"
    if hours:
        return f"{hours}h {minutes}m {secs}s"
    if minutes:
        return f"{minutes}m {secs}s"
    return f"{secs}s"


def detect_host() -> str:
    """Human name of the platform this process is running on."""
    if (os.getenv("RENDER") or "").strip():
        return "Render"
    if (os.getenv("RAILWAY_ENVIRONMENT") or "").strip():
        return "Railway"
    if (os.getenv("HEROKU_APP_NAME") or "").strip():
        return "Heroku"
    if (os.getenv("FLY_APP_NAME") or "").strip():
        return "Fly.io"
    if (os.getenv("K_SERVICE") or "").strip():
        return "Google Cloud Run"
    return "Local / VPS"


def git_commit_short() -> str:
    """Short git commit of this build (env first, then a local ``.git`` read)."""
    for env_name in (
        "BOT_COMMIT",
        "RENDER_GIT_COMMIT",
        "GIT_COMMIT",
        "SOURCE_VERSION",
        "HEROKU_SLUG_COMMIT",
        "VERCEL_GIT_COMMIT_SHA",
        "RAILWAY_GIT_COMMIT_SHA",
    ):
        value = (os.getenv(env_name) or "").strip()
        if value:
            return value[:7]
    try:
        git_dir = os.path.join(os.path.dirname(os.path.abspath(__file__)), ".git")
        with open(os.path.join(git_dir, "HEAD"), encoding="utf-8") as handle:
            head = handle.read().strip()
        if head.startswith("ref:"):
            ref = head.split(" ", 1)[1].strip()
            ref_path = os.path.join(git_dir, *ref.split("/"))
            if os.path.exists(ref_path):
                with open(ref_path, encoding="utf-8") as handle:
                    return handle.read().strip()[:7]
            packed_path = os.path.join(git_dir, "packed-refs")
            if os.path.exists(packed_path):
                with open(packed_path, encoding="utf-8") as handle:
                    for line in handle:
                        parts = line.strip().split()
                        if len(parts) == 2 and parts[1] == ref:
                            return parts[0][:7]
        elif head:
            return head[:7]
    except OSError:
        pass
    return ""


def _service_line(service: Mapping[str, object]) -> str:
    online = bool(service.get("online", True))
    dot = "🟢" if online else "🔴"
    name = escape(str(service.get("name") or "Service"))
    detail = escape(str(service.get("detail") or ""))
    state = "Online" if online else "Disabled"
    tail = f" — {detail}" if detail else ""
    return f"{dot} <b>{name}</b>{tail} · <i>{state}</i>"


def build_restart_report(
    *,
    restart_time: datetime | None = None,
    boot_seconds: float | None = None,
    uptime_seconds: float | None = None,
    session: int = 1,
    previous_seconds: float | None = None,
    pid: int | None = None,
    version: str = "",
    commit: str = "",
    runtime: str = "",
    host: str = "",
    services: Sequence[Mapping[str, object]] | Iterable[Mapping[str, object]] = (),
    recipients: int = 0,
    bot_username: str = "",
) -> str:
    """Render the admin restart report as Telegram Rich/HTML text."""
    now = _aware_utc(restart_time) or datetime.now(timezone.utc)
    service_lines = [_service_line(svc) for svc in services]
    online = sum(1 for svc in services if bool(svc.get("online", True)))
    total = len(service_lines)

    version = (version or "").strip() or "—"
    commit = (commit or "").strip() or "—"
    host = (host or "").strip() or detect_host()
    runtime = (runtime or "").strip() or f"Python {platform.python_version()}"
    handle = f"@{bot_username.lstrip('@')}" if bot_username else "—"

    lines = [
        "<h2>🤖 Bot Restarted Successfully</h2>",
        "<p>Deployment completed — the bot is live and serving users.</p>",
        "<blockquote>",
        "🟢 <b>Status:</b> <code>ONLINE</code> · <b>Health:</b> <code>HEALTHY</code><br>",
        f"🕒 <b>Restart time:</b> <code>{now.strftime('%d %b %Y · %H:%M:%S UTC')}</code><br>",
        f"⏱️ <b>Boot time:</b> <code>{format_duration(boot_seconds)}</code><br>",
        f"🔁 <b>Session:</b> <code>#{session}</code> · "
        f"<b>Previous session:</b> <code>{format_duration(previous_seconds)}</code><br>",
        f"🆔 <b>Process ID:</b> <code>{pid if pid is not None else '—'}</code> · "
        f"<b>Handle:</b> <code>{escape(handle)}</code>",
        "</blockquote>",
        "<blockquote>",
        f"🏷️ <b>Version:</b> <code>{escape('v' + version.lstrip('v'))}</code> · "
        f"<b>Build:</b> <code>{escape(commit)}</code><br>",
        f"🐍 <b>Runtime:</b> <code>{escape(runtime)}</code> · "
        f"<b>Host:</b> <code>{escape(host)}</code><br>",
        f"🛰️ <b>Uptime now:</b> "
        f"<code>{format_duration(boot_seconds if uptime_seconds is None else uptime_seconds)}</code>",
        "</blockquote>",
    ]

    if service_lines:
        lines.append("<h3>📡 Service Status</h3>")
        lines.append("<blockquote>")
        lines.append("<br>".join(service_lines))
        lines.append("</blockquote>")

    lines.append(
        f"<p>📊 <b>Services online:</b> <code>{online}/{total or 0}</code> · "
        f"<b>Recipients:</b> <code>{recipients}</code></p>"
    )
    lines.append("<p>ℹ️ <i>Automated startup report — no action required.</i></p>")
    return "".join(lines)


async def send_restart_report(bot, chat_ids: Iterable[object], text: str) -> int:
    """Send the report to every unique chat id; return how many were delivered.

    A single unreachable admin must never abort the startup sequence, so every
    send is isolated and failures are logged to stdout only.
    """
    delivered = 0
    seen: set[object] = set()
    for chat_id in chat_ids:
        if chat_id is None or chat_id in seen:
            continue
        seen.add(chat_id)
        try:
            await bot.send_message(chat_id, text, parse_mode="HTML")
            delivered += 1
        except Exception as exc:  # pragma: no cover - network/Telegram failures
            print(f"[startup] restart report to {chat_id} failed: {exc!r}", flush=True)
    return delivered
