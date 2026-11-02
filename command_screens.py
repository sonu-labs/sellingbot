"""Reusable bridge between chat commands and the existing callback screens.

Every user screen in this bot is a callback handler (``cq.message.edit_text``),
so a plain ``/command`` had no way to open one. Instead of duplicating ~20 render
functions, a command sends one placeholder message and then runs the *real*
callback handler against it through :class:`ScreenCallback`, which is a tiny
CallbackQuery-shaped adapter:

* ``.message``    → the placeholder (a bot message, so editing is allowed)
* ``.from_user``  → the real user who typed the command
* ``.data``       → the callback data the handler would normally receive
* ``.answer()``   → no toast for commands, but alert texts are shown as a reply
* ``model_copy``  → handlers that rewrite ``.data`` (e.g. WhatsApp → buy_server3)

The placeholder is replaced by the real screen, so the user sees a normal menu.
"""

from __future__ import annotations

import logging
from typing import Any, Awaitable, Callable

logger = logging.getLogger(__name__)

PLACEHOLDER = "⏳ <i>Opening…</i>"
OPENING_SERVICE = "⏳ <i>Loading live data…</i>"


class NoopState:
    """Stand-in FSMContext for handlers that only call ``await state.clear()``."""

    async def clear(self) -> None:  # pragma: no cover - trivially simple
        return None

    async def set_state(self, *_args: Any, **_kwargs: Any) -> None:  # pragma: no cover
        return None

    async def get_data(self) -> dict:  # pragma: no cover
        return {}


NOOP_STATE = NoopState()


class _TrackedMessage:
    """Message proxy that remembers whether the screen was actually rendered.

    Handlers sometimes only ``answer()`` an alert (e.g. "store is disabled") and
    never touch the message. In that case :func:`open_screen` deletes the
    placeholder instead of leaving a "⏳ Opening…" bubble behind.
    """

    def __init__(self, message: Any):
        object.__setattr__(self, "_message", message)
        object.__setattr__(self, "edited", False)

    def _mark(self) -> None:
        object.__setattr__(self, "edited", True)

    async def edit_text(self, *args: Any, **kwargs: Any) -> Any:
        self._mark()
        return await self._message.edit_text(*args, **kwargs)

    async def edit_caption(self, *args: Any, **kwargs: Any) -> Any:
        self._mark()
        return await self._message.edit_caption(*args, **kwargs)

    async def edit_reply_markup(self, *args: Any, **kwargs: Any) -> Any:
        self._mark()
        return await self._message.edit_reply_markup(*args, **kwargs)

    def __getattr__(self, name: str) -> Any:
        return getattr(object.__getattribute__(self, "_message"), name)


class ScreenCallback:
    """CallbackQuery-shaped adapter used to open callback screens from commands."""

    def __init__(self, message: Any, user: Any, data: str = "", bot: Any = None):
        self.message = message
        self.from_user = user
        self.data = data
        self.bot = bot if bot is not None else getattr(message, "bot", None)
        self.id = "command"
        self.chat_instance = "command"
        self.toasts: list[tuple[str | None, bool]] = []

    # -- CallbackQuery API pieces the handlers actually use -------------
    async def answer(self, text: str | None = None, show_alert: bool = False, **_kwargs: Any) -> bool:
        self.toasts.append((text, bool(show_alert)))
        if text and show_alert:
            # Alerts cannot be shown for a command, so deliver the same text.
            try:
                await self.message.answer(str(text), parse_mode="HTML")
            except Exception:
                pass
        return True

    def model_copy(self, update: dict | None = None, **_kwargs: Any) -> "ScreenCallback":
        clone = ScreenCallback(self.message, self.from_user, self.data, self.bot)
        for key, value in (update or {}).items():
            setattr(clone, key, value)
        return clone

    def __repr__(self) -> str:  # pragma: no cover - debugging helper
        return f"ScreenCallback(data={self.data!r})"


async def open_screen(
    msg: Any,
    render: Callable[..., Awaitable[Any]],
    *,
    data: str = "",
    placeholder: str = PLACEHOLDER,
    extra: tuple = (),
) -> Any:
    """Send a placeholder and run ``render`` (a callback handler) against it."""
    screen = await msg.answer(placeholder, parse_mode="HTML")
    tracked = _TrackedMessage(screen)
    callback = ScreenCallback(tracked, getattr(msg, "from_user", None), data, getattr(msg, "bot", None))
    try:
        await render(callback, *extra)
    except Exception as exc:
        # The screen failed to render: never leave the placeholder spinning.
        try:
            await screen.edit_text(
                "<h2>⚠️ Could Not Open</h2>"
                "<blockquote>This screen is temporarily unavailable. "
                "Please try again in a moment or use the main menu.</blockquote>",
                parse_mode="HTML",
            )
        except Exception:
            pass
        # A command is fire-and-forget: log it, but never raise into the poller.
        logger.warning("command screen failed: %r", exc, exc_info=True)
        return None
    if not tracked.edited:
        # The handler answered with an alert/toast only: clean up the placeholder.
        try:
            await screen.delete()
        except Exception:
            pass
        return None
    return screen
