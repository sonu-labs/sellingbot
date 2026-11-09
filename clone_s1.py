"""Server 1 for a clone — the accounts the **store owner** added by hand.

The main bot keeps manually added Telegram accounts in two collections:

``countries``  ``{name, price, stock}``      — the shelf the buyer sees
``numbers``    ``{number, country, used, string_session, password}``

A clone can sell that same shelf:

* it reads the very same collections (nothing is copied, so a number added in
  the main bot shows up in every clone instantly);
* it charges **its own price** — the store price plus the clone owner's profit %;
* it claims one unused number atomically, so the same account can never be sold
  twice (neither by two clones nor by the main bot);
* the login code is read from the stored ``string_session`` exactly like the
  main bot does it (messages from Telegram itself, chat ``777000``).

Server 2 keeps working through the stock API — this module never touches it.

The store's switch wins: when the main bot turns Server 1 off
(``settings._id="server_config"`` → ``s1="maintenance"``) every clone's Server 1
turns off in the same second, and it comes back the moment the store turns it on.
"""

from __future__ import annotations

import logging
import os
import re

logger = logging.getLogger("clone.s1")

SERVER_CONFIG_ID = "server_config"
COUNTRIES_COLLECTION = "countries"
NUMBERS_COLLECTION = "numbers"
TELEGRAM_SERVICE_CHAT = 777000        # Telegram's own "login code" chat
CODE_PATTERN = re.compile(r"\b\d{5}\b")


# ===================== store switches =====================
def server_config(settings_col) -> dict:
    """The main bot's ``server_config`` document (empty when missing)."""
    try:
        return settings_col.find_one({"_id": SERVER_CONFIG_ID}) or {}
    except Exception:
        return {}


def server1_active(settings_col) -> bool:
    """``True`` only while the main bot keeps Server 1 active."""
    return str(server_config(settings_col).get("s1", "active")).lower() == "active"


def server1_state(settings_col) -> str:
    """Human readable state for the clone screens: ``active`` / ``maintenance``."""
    return "active" if server1_active(settings_col) else "maintenance"


# ===================== the shelf =====================
def stock_rows(db, profit: float = 0.0) -> list[dict]:
    """Every country the store owner stocked, cheapest clone price first."""
    rows = []
    try:
        docs = list(db[COUNTRIES_COLLECTION].find({}))
    except Exception as exc:
        logger.error("server 1 stock read failed: %r", exc)
        return rows
    try:
        markup = 1 + (float(profit) / 100.0)
    except (TypeError, ValueError):
        markup = 1.0
    for doc in docs:
        try:
            qty = int(doc.get("stock") or 0)
        except (TypeError, ValueError):
            qty = 0
        try:
            base = float(doc.get("price") or 0)
        except (TypeError, ValueError):
            base = 0.0
        if qty <= 0 or base <= 0:
            continue
        name = str(doc.get("name") or "").strip()
        if not name:
            continue
        rows.append({
            "code": name,                 # the country name is the key, like in the store
            "name": name,
            "qty": qty,
            "price": round(base * markup, 2),
            "store_price": round(base, 2),
        })
    rows.sort(key=lambda r: (r["price"], r["name"]))
    return rows


def find_row(db, country: str, profit: float = 0.0) -> dict | None:
    wanted = str(country or "").strip().lower()
    return next((r for r in stock_rows(db, profit) if r["name"].lower() == wanted), None)


# ===================== buying one account =====================
def claim_number(db, country: str, tries: int = 5) -> dict | None:
    """Take one unused number for ``country`` and drop the store stock by one.

    Follows the main bot's rule: a number is only sold once. The check and the
    ``used`` flip are a single atomic update, so two buyers (or two clones) can
    never receive the same account.
    """
    country = str(country or "").strip()
    if not country:
        return None
    numbers = db[NUMBERS_COLLECTION]
    countries = db[COUNTRIES_COLLECTION]
    for _ in range(max(1, int(tries))):
        try:
            doc = numbers.find_one({"country": country, "used": False})
        except Exception as exc:
            logger.error("server 1 number lookup failed: %r", exc)
            return None
        if not doc:
            # stock counter disagrees with reality — keep the shelf honest
            try:
                countries.update_one({"name": country}, {"$set": {"stock": 0}})
            except Exception:
                pass
            return None
        result = numbers.update_one(
            {"_id": doc["_id"], "used": False},
            {"$set": {"used": True}},
        )
        if not getattr(result, "modified_count", 0):
            continue                       # somebody else took it — try the next one
        try:
            countries.update_one({"name": country}, {"$inc": {"stock": -1}})
        except Exception:
            pass
        return doc
    return None


def release_number(db, country: str, doc: dict | None) -> None:
    """Put a claimed number back (used when the buyer's wallet could not pay)."""
    if not doc:
        return
    try:
        db[NUMBERS_COLLECTION].update_one({"_id": doc.get("_id")}, {"$set": {"used": False}})
        db[COUNTRIES_COLLECTION].update_one({"name": doc.get("country") or country},
                                            {"$inc": {"stock": 1}})
    except Exception as exc:
        logger.error("server 1 rollback failed: %r", exc)


# ===================== login code =====================
async def fetch_code(db, number: str, limit: int = 10) -> dict:
    """Read the newest login code from the stored session.

    Returns ``{"code": str, "password": str, "error": str}`` — ``code`` is empty
    when no code has arrived yet, so the caller can simply ask again.
    """
    raw = str(number or "").strip()
    try:
        doc = db[NUMBERS_COLLECTION].find_one({"number": raw}) or {}
    except Exception as exc:
        logger.error("server 1 session read failed: %r", exc)
        return {"code": "", "password": "", "error": str(exc)}
    password = str(doc.get("password") or "None")
    session = str(doc.get("string_session") or "").strip()
    if not session:
        return {"code": "", "password": password, "error": "This account has no session."}

    api_id = str(os.getenv("API_ID") or "").strip()
    api_hash = str(os.getenv("API_HASH") or "").strip()
    if not api_id or not api_hash:
        return {"code": "", "password": password, "error": "Telegram API is not configured."}

    try:
        from telethon import TelegramClient
        from telethon.sessions import StringSession
    except Exception as exc:                       # pragma: no cover - optional dependency
        return {"code": "", "password": password, "error": f"Telethon missing: {exc}"}

    client = TelegramClient(StringSession(session), int(api_id), api_hash)
    try:
        await client.connect()
        if not await client.is_user_authorized():
            return {"code": "", "password": password, "error": "Session expired."}
        async for msg in client.iter_messages(TELEGRAM_SERVICE_CHAT, limit=limit):
            text = getattr(msg, "message", "") or ""
            match = CODE_PATTERN.search(text)
            if match:
                return {"code": match.group(0), "password": password, "error": ""}
        return {"code": "", "password": password, "error": ""}
    except Exception as exc:
        logger.error("server 1 code fetch failed: %r", exc)
        return {"code": "", "password": password, "error": str(exc)}
    finally:
        try:
            await client.disconnect()
        except Exception:
            pass
