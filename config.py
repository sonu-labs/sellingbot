"""Environment configuration for TGA Store | API.

No credentials are embedded in source. Copy ``example.env`` to ``.env`` for local
use and keep the real file private.
"""

import os
from dotenv import load_dotenv

load_dotenv()


def _getenv(name: str, default: str | None = None, required: bool = False) -> str:
    value = os.getenv(name, default)
    if required and not value:
        raise RuntimeError(f"Missing required environment variable: {name}")
    return value or ""


BOT_TOKEN = _getenv("BOT_TOKEN", required=True)
ADMIN_IDS = [
    int(item) for item in _getenv("ADMIN_IDS", required=True).replace(" ", "").split(",")
    if item
]
MONGO_URI = _getenv("MONGO_URI", required=True)
DATABASE_URL = _getenv("DATABASE_URL", "sqlite:///data.db")

API_ID = int(_getenv("API_ID", "0") or 0)
API_HASH = _getenv("API_HASH")
TEMPORASMS_API_KEY = _getenv("TEMPORASMS_API_KEY")
try:
    OTP_MARKUP_PERCENT = float(
        _getenv("OTP_MARKUP_PERCENT") or _getenv("TEMPORASMS_MARKUP_PCT") or "0"
    )
except ValueError:
    OTP_MARKUP_PERCENT = 0.0
TEMPORASMS_MARKUP_PCT = OTP_MARKUP_PERCENT

# Server 2 providers. These used to be hard-coded API keys in bot.py;
# credentials must only ever come from the environment (see example.env).
TGLION_API_KEY = _getenv("TGLION_API_KEY")
TGLION_ID = _getenv("TGLION_ID")
TGPVA_API_KEY = _getenv("TGPVA_API_KEY")

# One global money rate for the whole bot: $1 = ₹100 (fixed by the owner;
# every module uses this same 100 rate for prices, balances and deposits).
USD_TO_INR = 100.0

# Optional: admin sets the public bot username here (without @). When left
# empty, the running username is resolved from Telegram (get_me) at startup —
# see branding.resolve_bot_username — and used in every log message.
BOT_USERNAME = _getenv("BOT_USERNAME", "").lstrip("@")
SUPPORT_USERNAME = _getenv("SUPPORT_USERNAME", "OfcCuteSmile").lstrip("@")
UPDATES_CHANNEL = _getenv("UPDATES_CHANNEL", "TGAForu").lstrip("@")
SALES_LOG_CHANNEL = _getenv("SALES_LOG_CHANNEL", "twalllogs").lstrip("@")
ADMIN_LOG_ID = _getenv("ADMIN_LOG_ID", "-1003441797589")
SALES_LOG_ID = _getenv("SALES_LOG_ID", "-1002254383562")
MUST_JOIN_CHANNEL = _getenv("MUST_JOIN_CHANNEL", "-1003394213814")

DEFAULT_CURRENCY = _getenv("DEFAULT_CURRENCY", "₹")
MIN_BALANCE_REQUIRED = float(_getenv("MIN_BALANCE_REQUIRED", "0"))

UPI_API_KEY = _getenv("UPI_API_KEY")
UPI_API_URL = _getenv("UPI_API_URL", "https://bot.jackdev.tech/paymentlinkbot/api.php")
# FamPay (INR UTR / transaction verification).
#
# The API key is NOT kept in code any more: an admin sets it from
# Admin -> Payment Settings -> FamPay API Key and it is stored in MongoDB
# (see fampay_settings.py). FAMPAY_API_KEY stays only as an optional env
# fallback for an old deployment; with neither set the panel shows "Not set".
FAMPAY_UPI = _getenv("FAMPAY_UPI", "swatireceiver@fam")
FAMPAY_API_KEY = _getenv("FAMPAY_API_KEY")
FAMPAY_VERIFY_API_URL = _getenv(
    "FAMPAY_VERIFY_API_URL", "https://fampay.rulebreaker.cc/api/v1/payment/verify"
)
# UPI + USDT (Cwallet) gateway keys: primary source is Admin -> 💳 Payment
# Settings (stored in MongoDB, see gateway_settings.py).  These env values are
# only the optional fallback and are applied when the panel has no value.
CWALLET_API_KEY = _getenv("CWALLET_API_KEY")
CWALLET_API_URL = _getenv("CWALLET_API_URL", "https://cwallet.rulebreaker.cc")
OXAPAY_API_KEY = _getenv("OXAPAY_API_KEY")
BINANCE_PAY_ID = _getenv("BINANCE_PAY_ID", "1014266365")
BINANCE_QR_URL = _getenv("BINANCE_QR_URL", "https://files.catbox.moe/w66xsk.jpg")
BINANCE_API_KEY = _getenv("BINANCE_API_KEY")
BINANCE_SECRET = _getenv("BINANCE_SECRET")
