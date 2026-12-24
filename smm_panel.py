"""Helpers for SMM provider-panel settings and service descriptions."""

from __future__ import annotations

import re
from html import escape
from typing import Any

INR_CURRENCIES = {"INR", "RS", "RUPEE", "RUPEES", "₹"}
USD_CURRENCIES = {"USD", "US$", "DOLLAR", "DOLLARS", "$"}


def normalize_currency(currency: Any, default: str = "USD") -> str:
    """Normalize the rate currency reported by a panel's balance endpoint."""
    value = str(currency or "").strip().upper()
    compact = re.sub(r"\s+", "", value)
    if compact in INR_CURRENCIES or "INR" in compact or "RUPEE" in compact or "₹" in compact:
        return "INR"
    if compact in USD_CURRENCIES or "USD" in compact or "DOLLAR" in compact:
        return "USD"
    return "INR" if str(default).upper() == "INR" else "USD"


def render_description_block(description: Any, name: Any = "") -> str:
    """Render an admin-written service description as a safe HTML blockquote.

    The text is treated as plain text: HTML is escaped and line breaks are
    preserved. An empty description, or one that only repeats the service
    name, renders nothing.
    """
    text = str(description or "").strip()
    if not text or text.casefold() == str(name or "").strip().casefold():
        return ""
    lines = "\n".join(escape(line) for line in text.splitlines())
    if not lines:
        lines = escape(text)
    return f"<blockquote>📝 <b>Service description</b>\n{lines}</blockquote>"


def catalog_services(rows, currency):
    """Yield validated rows for the storefront's quantity + link order flow."""
    from decimal import Decimal, InvalidOperation, ROUND_UP

    for row in rows:
        if not isinstance(row, dict) or str(row.get('type', '')).strip().casefold() != 'default':
            continue
        category = ' '.join(str(row.get('category') or '').split())[:240]
        name = ' '.join(str(row.get('name') or '').split())[:180]
        platforms = ('telegram', 'instagram', 'youtube')
        # Prefer the category; a named service may mention another platform.
        def matches(text):
            return [p for p in platforms if re.search(rf'\b{p}\b', text.casefold())]
        found = matches(category) or matches(name)
        if len(found) != 1 or not name:
            continue
        try:
            sid, minimum, maximum = (int(str(row[field])) for field in ('service', 'min', 'max'))
            rate = Decimal(str(row['rate']))
            if not rate.is_finite() or not 0 < rate <= 1_000_000 or not 0 < minimum <= maximum <= 2**31 - 1 or not 0 < sid < 2**63:
                continue
            cost = (rate * (100 if currency == 'USD' else 1)).quantize(Decimal('.01'), rounding=ROUND_UP)
        except (KeyError, ValueError, InvalidOperation):
            continue
        yield found[0], dict(provider_service_id=sid, name=name,
                             category=category or 'Other', min=minimum, max=maximum,
                             provider_cost_per_1000=float(cost))
