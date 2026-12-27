"""Clone sales → the main store's sales log and the owner's history.

A clone bot sells from its own wallet and its own stock, but the store still
has to see the sale. Two things happen for every clone purchase:

* the **main bot** posts the usual purchase card to its own sales log — same
  rows, same Premium emoji, the whole card inside one ``blockquote``, plus a
  **``Purchased via Clone Bot``** line (the clone's username is never printed)
  and the standard ``• Buy Now •`` button;
* the sale shows up in the clone owner's **purchase history** inside the main
  bot, next to the orders he bought himself.

The clone never calls the main bot. It writes one small, plain document into
the shared ``clone_sales`` collection; the main bot's background task reads
whatever is still unsent, posts it and marks it as sent. Nothing is lost while
the main bot is restarting, and the API-key/HTTP-only relationship between the
clone and the store stays exactly as it was.
"""

from __future__ import annotations

import asyncio
import logging
import time
from datetime import datetime, timezone

import sales_log

logger = logging.getLogger("clone")

COLLECTION = "clone_sales"
SYNC_INTERVAL = 15              # seconds between two scans of unsent sales
BATCH = 20                      # how many cards one pass may post

STATUS_PURCHASED = "purchased"
STATUS_PLACED = "placed"          # SMM order accepted by the provider
TYPE_NUMBER = "clone_sale"
TYPE_SMM = "clone_smm_sale"


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _collection(db):
    return db[COLLECTION]


def _sale_id(slot, buyer_id) -> str:
    """Sortable id: newest sales sort first even as plain strings."""
    return f"cs-{int(time.time() * 1000):013d}-{int(slot)}-{int(buyer_id)}"


def record(db, *, owner_id, slot, bot_username, buyer_id, buyer_name="", country="",
           country_code="", number="", price=0.0, buyer_balance=None, server=2,
           profit=None, store_price=None, code=None, password=None,
           order_id=None) -> str | None:
    """Store one clone sale for the store's log and the owner's history.

    Never raises: a purchase is never held back because a log row failed.
    """
    try:
        sale_id = _sale_id(slot, buyer_id)
        doc = {
            "_id": sale_id,
            "type": TYPE_NUMBER,
            "source": "clone",
            "owner_id": int(owner_id) if owner_id is not None else None,
            "slot": int(slot),
            "bot_username": str(bot_username or ""),
            "buyer_id": int(buyer_id),
            "buyer_name": str(buyer_name or ""),
            "country": str(country or ""),
            "country_code": str(country_code or ""),
            "number": str(number or ""),
            "price": round(float(price or 0), 2),
            "price_inr": round(float(price or 0), 2),
            "buyer_balance": (round(float(buyer_balance), 2)
                              if buyer_balance is not None else None),
            "server": "s1" if int(server) == 1 else "s2",
            "profit": (round(float(profit), 2) if profit is not None else None),
            "store_price": (round(float(store_price), 2)
                            if store_price is not None else None),
            "code": code or None,
            "password": password or None,
            "order_id": order_id,
            "status": STATUS_PURCHASED,
            "created_at": _now(),
            "sales_sent": False,
            "sales_sent_at": None,
        }
        _collection(db).insert_one(doc)
        return sale_id
    except Exception as exc:                      # never break a real sale
        logger.error("clone sale log failed: %r", exc)
        return None


def record_smm(db, *, owner_id, slot, bot_username, buyer_id, buyer_name="",
               platform="", platform_emoji="", service="", quantity=0, price=0.0,
               link_label="", order_id=None) -> str | None:
    """Store one **SMM** sale of a clone for the store's own log.

    Exactly like :func:`record` (the clone never calls the main bot), the card
    only says ``Purchased via Clone Bot`` — the clone's handle stays private.
    """
    try:
        sale_id = _sale_id(slot, buyer_id) + "-smm"
        doc = {
            "_id": sale_id,
            "type": TYPE_SMM,
            "source": "clone",
            "owner_id": int(owner_id) if owner_id is not None else None,
            "slot": int(slot),
            "bot_username": str(bot_username or ""),
            "buyer_id": int(buyer_id),
            "buyer_name": str(buyer_name or ""),
            "platform": str(platform or ""),
            "platform_emoji": str(platform_emoji or ""),
            "service": str(service or ""),
            "quantity": int(quantity or 0),
            "price": round(float(price or 0), 2),
            "price_inr": round(float(price or 0), 2),
            "link_label": str(link_label or ""),
            "smm_order_id": order_id,
            "status": STATUS_PLACED,
            "created_at": _now(),
            "sales_sent": False,
            "sales_sent_at": None,
        }
        _collection(db).insert_one(doc)
        return sale_id
    except Exception as exc:                      # never break a real sale
        logger.error("clone SMM sale log failed: %r", exc)
        return None


def attach_code(db, sale_id, code, password=None) -> bool:
    """Keep the login code with the sale so the admin card can show it."""
    if not sale_id:
        return False
    try:
        _collection(db).update_one(
            {"_id": str(sale_id)},
            {"$set": {"code": str(code or "") or None,
                      "password": str(password or "") or None}},
        )
        return True
    except Exception as exc:
        logger.error("clone sale code update failed: %r", exc)
        return False


# ===================== main-bot side =====================
def pending(db, limit: int = BATCH) -> list[dict]:
    """Sales the main bot has not posted to its own log yet."""
    try:
        docs = list(_collection(db).find({"sales_sent": {"$ne": True}}))
    except Exception as exc:
        logger.error("clone sales read failed: %r", exc)
        return []
    docs.sort(key=lambda d: str(d.get("_id") or ""))
    return docs[:max(1, int(limit))]


def claim(db, sale_id) -> bool:
    """Atomically take one sale — two running bots never post it twice."""
    try:
        result = _collection(db).update_one(
            {"_id": str(sale_id), "sales_sent": {"$ne": True}},
            {"$set": {"sales_sent": True, "sales_sent_at": _now()}},
        )
        return bool(getattr(result, "modified_count", 0))
    except Exception as exc:
        logger.error("clone sale claim failed: %r", exc)
        return False


def release(db, sale_id) -> None:
    """Put a sale back in the queue when posting failed (Telegram hiccup)."""
    try:
        _collection(db).update_one(
            {"_id": str(sale_id)},
            {"$set": {"sales_sent": False, "sales_sent_at": None}},
        )
    except Exception as exc:
        logger.error("clone sale release failed: %r", exc)


def sales_for_owner(db, owner_id) -> list[dict]:
    """Every sale of one clone owner — merged into his main-bot history."""
    try:
        docs = list(_collection(db).find({"owner_id": int(owner_id),
                                          "status": STATUS_PURCHASED}))
    except Exception as exc:
        logger.error("clone history read failed: %r", exc)
        return []
    return docs


def _price_text(doc) -> str:
    try:
        return f"₹{float(doc.get('price') or 0):,.2f}"
    except (TypeError, ValueError):
        return "₹0.00"


# The store log never names the clone bot (its handle is the owner's business);
# it only says where the sale came from.
CLONE_LINE = "Purchased via Clone Bot"


def sales_card(doc) -> str:
    """The very same purchase card the main bot posts — plus the clone line."""
    return sales_log.public_card(
        country=doc.get("country") or "",
        application="Telegram",
        number=doc.get("number") or "",
        code=doc.get("code") or "pending",
        password=doc.get("password") or None,
        server=doc.get("server") or "s2",
        price=_price_text(doc),
        via_clone=CLONE_LINE,
    )


def smm_sales_card(doc) -> str:
    """The store's SMM card for a clone sale — same style, plus the clone line."""
    return sales_log.smm_card(
        platform=doc.get("platform") or "",
        service=doc.get("service") or "",
        quantity=doc.get("quantity"),
        price=_price_text(doc),
        link_label=doc.get("link_label") or None,
        footer=sales_log.log_footer(),
        via_clone=CLONE_LINE,
    )


def card_for(doc) -> str:
    """Pick the right card for one queued clone sale."""
    if str(doc.get("type") or "") == TYPE_SMM:
        return smm_sales_card(doc)
    return sales_card(doc)


def sales_markup():
    """``• Buy Now •`` → the main bot, exactly like a normal store sale."""
    from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup

    from branding import bot_deep_link

    return InlineKeyboardMarkup(inline_keyboard=[[
        InlineKeyboardButton(text="• Buy Now •", url=bot_deep_link("starting"))
    ]])


async def publish(bot, db, sales_chat, *, limit: int = BATCH) -> int:
    """Post every unsent clone sale to the store's sales log. Returns the count."""
    if not sales_chat:
        return 0
    posted = 0
    for doc in pending(db, limit):
        sale_id = doc.get("_id")
        if not claim(db, sale_id):
            continue
        try:
            await bot.send_message(
                sales_chat,
                card_for(doc),
                parse_mode="HTML",
                reply_markup=sales_markup(),
            )
        except Exception as exc:
            release(db, sale_id)
            logger.error("clone sale %s could not be posted: %r", sale_id, exc)
            continue
        posted += 1
    return posted


async def sync_loop(bot, db, sales_chat, *, interval: int = SYNC_INTERVAL) -> None:
    """Background task: the main bot is the one that sends these cards."""
    while True:
        try:
            await publish(bot, db, sales_chat)
        except asyncio.CancelledError:
            raise
        except Exception as exc:                 # the loop must never die
            logger.error("clone sales sync failed: %r", exc)
        await asyncio.sleep(max(3, int(interval)))


__all__ = [
    "CLONE_LINE",
    "COLLECTION",
    "STATUS_PLACED",
    "STATUS_PURCHASED",
    "TYPE_NUMBER",
    "TYPE_SMM",
    "attach_code",
    "card_for",
    "claim",
    "pending",
    "publish",
    "record",
    "record_smm",
    "release",
    "sales_card",
    "sales_for_owner",
    "sales_markup",
    "smm_sales_card",
    "sync_loop",
]
