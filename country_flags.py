"""Plain Unicode country flags for buttons and message text.

Why plain and not Premium?  The flag pack (``EMOJI_IDS/RestrictedEmoji.txt``)
is *restricted* custom emoji: Telegram accepts the id but never renders it on
bot messages, so a flag wrapped in ``<tg-emoji emoji-id=…>`` (or sent as
``icon_custom_emoji_id``) simply disappears — which is exactly why country
lists looked flag-less.  A plain Unicode flag renders on every client, inside
message text and inside inline-button text, so country lists use that.

Everything else in the bot keeps its Premium emoji; only flags stay plain.
"""

from __future__ import annotations

import re
import unicodedata

from rich_messages import strip_plain_emoji

# Flags built from two regional-indicator symbols (🇮🇳 = I + N).
_REGIONAL = re.compile(r"[\U0001F1E6-\U0001F1FF]")

# England / Scotland / Wales are tag-sequence flags, not regional indicators.
SUBDIVISION_FLAGS = {
    "england": "\U0001F3F4\U000E0067\U000E0062\U000E0065\U000E006E\U000E0067\U000E007F",
    "scotland": "\U0001F3F4\U000E0067\U000E0062\U000E0073\U000E0063\U000E0074\U000E007F",
    "wales": "\U0001F3F4\U000E0067\U000E0062\U000E0077\U000E006C\U000E0073\U000E007F",
}

# Names the provider maps spell differently from the ISO names used elsewhere.
EXTRA_ALIASES = {
    "united states of america": "US",
    "united states": "US",
    "usa": "US",
    "america": "US",
    "united kingdom": "GB",
    "great britain": "GB",
    "uk": "GB",
    "england": "GB",
    "united arab emirates": "AE",
    "uae": "AE",
    "emirates": "AE",
    "south korea": "KR",
    "korea south": "KR",
    "north korea": "KP",
    "korea north": "KP",
    "republic of korea": "KR",
    "russia": "RU",
    "russian federation": "RU",
    "czech republic": "CZ",
    "czechia": "CZ",
    "ivory coast": "CI",
    "cote d ivoire": "CI",
    "cote divoire": "CI",
    "korea republic of": "KR",
    "korea democratic peoples republic of": "KP",
    "iran islamic republic of": "IR",
    "syrian arab republic": "SY",
    "russian federation": "RU",
    "viet nam": "VN",
    "bolivia plurinational state of": "BO",
    "venezuela bolivarian republic of": "VE",
    "tanzania united republic of": "TZ",
    "moldova republic of": "MD",
    "lao peoples democratic republic": "LA",
    "brunei darussalam": "BN",
    "hong kong sar": "HK",
    "macao sar": "MO",
    "taiwan province of china": "TW",
    "palestine state of": "PS",
    "czechia czech republic": "CZ",
    "turkiye turkey": "TR",
    "congo": "CG",
    "republic of the congo": "CG",
    "dr congo": "CD",
    "democratic republic of the congo": "CD",
    "drc": "CD",
    "macedonia": "MK",
    "north macedonia": "MK",
    "swaziland": "SZ",
    "eswatini": "SZ",
    "cape verde": "CV",
    "cabo verde": "CV",
    "burma": "MM",
    "myanmar": "MM",
    "laos": "LA",
    "moldova": "MD",
    "turkey": "TR",
    "turkiye": "TR",
    "vatican": "VA",
    "vatican city": "VA",
    "palestine": "PS",
    "taiwan": "TW",
    "hong kong": "HK",
    "macau": "MO",
    "macao": "MO",
    "brunei": "BN",
    "syria": "SY",
    "iran": "IR",
    "bolivia": "BO",
    "venezuela": "VE",
    "tanzania": "TZ",
    "vietnam": "VN",
    "viet nam": "VN",
    "guinea bissau": "GW",
    "timor leste": "TL",
    "east timor": "TL",
    "sao tome": "ST",
    "sao tome and principe": "ST",
    "st kitts": "KN",
    "st lucia": "LC",
    "st vincent": "VC",
    "reunion": "RE",
    "curacao": "CW",
    "saint barthelemy": "BL",
    "ussr": "RU",
}

_NAME_TO_ALPHA2: dict[str, str] = {}
_ALPHA3_TO_ALPHA2: dict[str, str] = {}


def _fold(text: str) -> str:
    """Lower-case and strip accents (Côte d'Ivoire → cote d ivoire)."""
    decomposed = unicodedata.normalize("NFKD", text)
    return "".join(ch for ch in decomposed if not unicodedata.combining(ch)).lower()


def _norm(name: object) -> str:
    """Loose country-name key: no emoji, punctuation, accents or spacing noise."""
    text = _fold(strip_plain_emoji(str(name or "")))
    text = text.replace("&", " and ")
    text = re.sub(r"[^a-z0-9]+", " ", text)
    return re.sub(r"\s+", " ", text).strip()


def _build_maps() -> None:
    if _NAME_TO_ALPHA2:
        return
    for name, a2 in EXTRA_ALIASES.items():
        _NAME_TO_ALPHA2.setdefault(_norm(name), a2)
    for name in SUBDIVISION_FLAGS:
        _NAME_TO_ALPHA2.setdefault(name, name)

    # Server 3 owns the master (alpha-3 → alpha-2, name) table for the bot.
    try:  # imported lazily: server3 imports rich_messages and this module is tiny
        from server3 import LZT_COUNTRY_MAP  # noqa: WPS433 (runtime import on purpose)

        for a3, (a2, name) in LZT_COUNTRY_MAP.items():
            key = _norm(name)
            if key and a2:
                _NAME_TO_ALPHA2.setdefault(key, a2.upper())
            if a3 and a2:
                _ALPHA3_TO_ALPHA2.setdefault(a3.upper(), a2.upper())
    except Exception:  # pragma: no cover - only when server3 is unavailable
        pass


def is_flag(text: str) -> bool:
    """True when ``text`` contains a (regional-indicator or subdivision) flag."""
    raw = str(text or "")
    if raw and any(raw.strip() == flag for flag in SUBDIVISION_FLAGS.values()):
        return True
    return bool(_REGIONAL.search(raw))


def alpha2_for(name: object) -> str:
    """Best-effort ISO alpha-2 code for a country name/code, else ``""``."""
    _build_maps()
    key = _norm(name)
    if not key:
        return ""
    if key in SUBDIVISION_FLAGS:
        return key
    found = _NAME_TO_ALPHA2.get(key)
    if found:
        return found
    if len(key) == 2 and key.isalpha():
        return key.upper()
    return _ALPHA3_TO_ALPHA2.get(key.upper(), "")


def _from_alpha2(a2: str) -> str:
    a2 = str(a2 or "").strip()
    if not a2:
        return ""
    if a2.lower() in SUBDIVISION_FLAGS:
        return SUBDIVISION_FLAGS[a2.lower()]
    if len(a2) == 2 and a2.isalpha():
        return "".join(chr(0x1F1E6 + ord(ch.upper()) - ord("A")) for ch in a2)
    return ""


def flag(name: object) -> str:
    """Plain Unicode flag for a country (``""`` when the name is unknown)."""
    return _from_alpha2(alpha2_for(name))


def label(name: object) -> str:
    """``"🇮🇳 India"`` for a country-list row; the bare name when unknown."""
    clean = re.sub(r"\s+", " ", strip_plain_emoji(str(name or ""))).strip(" ·-")
    emoji = flag(name) or flag(clean)
    if not emoji:
        return clean or "Country"
    return f"{emoji} {clean}" if clean else emoji


def strip_flags(text: str) -> str:
    """Remove plain flags (for surfaces that cannot render emoji at all)."""
    out = str(text or "")
    for flag_text in SUBDIVISION_FLAGS.values():
        out = out.replace(flag_text, "")
    return _REGIONAL.sub("", out)
