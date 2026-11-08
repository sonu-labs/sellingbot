"""Clone store payments — every gateway is the clone owner's **own** account.

When a clone is created the owner opens ``/admin → 💳 Payments`` inside his own
bot and adds his credentials. Each provider screen carries a short English guide
so no outside help is needed:

============  ===========================================================
FamPay        static UPI QR + API key from fampay.rulebreaker.cc; the buyer
              pays and submits the UTR / transaction id, the bot verifies it
              automatically — exactly like the main bot.
UPI Gateway   payment-link gateway (jackdev.tech style): the bot creates an
              order, shows the QR, and verifies the order id automatically.
Binance Pay   Binance Pay API key + HMAC secret; the buyer sends the order
              id, the bot looks it up in the last 7 days of transactions.
Cwallet       Cwallet merchant API key; the buyer sends the USDT txid.
OxaPay        all-crypto invoices; the buyer pays the generated invoice.
Manual UPI    no API at all — the owner approves every payment by hand.
============  ===========================================================

Verification always happens through the same battle-tested helpers the main
bot uses (``auto_pay`` / ``oxapay``); only the credentials differ.
"""

from __future__ import annotations

import time

import auto_pay
import oxapay
from clone_core import (
    INR_PER_USD,
    clone_settings,
    money,
    update_clone_settings,
    usdt_to_inr,
)

MIN_USDT = 0.1
UPI_INVOICE_EXPIRY_MIN = 60

# field → (label, hint, secret)
FIELD_META: dict[str, tuple[str, str, bool]] = {
    "fampay_key": ("🔑 FamPay API Key",
                   "The API key of your FamPay verification account. It is stored "
                   "masked and never shown again in full.", True),
    "fampay_upi": ("🏦 UPI ID",
                   "The UPI id that receives the money (for example name@fam).", False),
    "fampay_name": ("👤 Payee Name", "Name that appears in the buyer's UPI app.", False),
    "fampay_qr_file_id": ("🖼 Payment QR",
                          "Send the QR image as a photo — buyers scan it to pay.", False),
    "upi_gateway_key": ("🔑 Gateway API Key",
                        "API key of the automatic UPI payment-link gateway.", True),
    "upi_gateway_url": ("🌐 Gateway URL",
                        "Full endpoint of the gateway, for example "
                        "https://bot.jackdev.tech/paymentlinkbot/api.php", False),
    "binance_key": ("🔑 Binance API Key", "Binance Pay / Spot API key.", True),
    "binance_secret": ("🔐 Binance Secret", "HMAC secret used to sign the request.", True),
    "cwallet_key": ("🔑 Cwallet API Key", "Cwallet merchant API key (Bearer token).", True),
    "cwallet_url": ("🌐 Cwallet URL", "Cwallet base URL, for example "
                                     "https://cwallet.rulebreaker.cc", False),
    "oxapay_key": ("🔑 OxaPay API Key", "Merchant API key from oxapay.com.", True),
    "manual_upi_id": ("🏦 UPI ID", "UPI id you check yourself before approving.", False),
    "manual_upi_name": ("👤 Payee Name", "Payee name shown to the buyer.", False),
    "manual_upi_qr": ("🖼 Payment QR", "Send the QR image as a photo.", False),
}

PROVIDERS: dict[str, dict] = {
    "fampay": {
        "title": "FamPay UPI (Auto)",
        "emoji": "🏦",
        "tagline": "Fixed UPI QR · UTR is verified automatically",
        "fields": ["fampay_key", "fampay_upi", "fampay_name", "fampay_qr_file_id"],
        "required": ["fampay_key", "fampay_upi"],
        "min": 10.0,
        "guide": (
            "<h2>🏦 FamPay UPI — Setup Guide</h2>"
            "<blockquote>"
            "<b>Step 1 —</b> Open your FamPay verification panel at "
            "<code>fampay.rulebreaker.cc</code> and copy the <b>API key</b> "
            "(the same key the main bot uses).<br>"
            "<b>Step 2 —</b> Add it here as <b>FamPay API Key</b>.<br>"
            "<b>Step 3 —</b> Add the <b>UPI ID</b> that receives your money "
            "(for example <code>yourname@fam</code>) and the <b>payee name</b>.<br>"
            "<b>Step 4 —</b> Upload your UPI <b>QR image</b> (screenshot of the QR "
            "from your UPI app).<br>"
            "<b>Step 5 —</b> Done. Buyers pay, send the UTR / transaction id, and the "
            "bot verifies it with FamPay and credits the wallet instantly."
            "</blockquote>"
            "<blockquote>"
            "⚡ <b>Automatic</b> — no manual approval needed.<br>"
            f"💵 <b>Minimum:</b> <code>{money(10)}</code> · "
            "🕒 <b>Currency:</b> INR<br>"
            "🔒 <b>Safety:</b> one UTR can be claimed only once."
            "</blockquote>"
            "<p>👇 <i>Set every field below:</i></p>"
        ),
    },
    "upi_gateway": {
        "title": "UPI Gateway (Auto)",
        "emoji": "⚡",
        "tagline": "Payment-link gateway · order id is verified automatically",
        "fields": ["upi_gateway_key", "upi_gateway_url"],
        "required": ["upi_gateway_key", "upi_gateway_url"],
        "min": 10.0,
        "guide": (
            "<h2>⚡ UPI Gateway — Setup Guide</h2>"
            "<blockquote>"
            "<b>Step 1 —</b> Buy a UPI payment-link gateway (jackdev.tech style) and "
            "open its dashboard.<br>"
            "<b>Step 2 —</b> Copy the <b>API key</b> and paste it here.<br>"
            "<b>Step 3 —</b> Paste the gateway <b>endpoint URL</b> — the bot POSTs "
            "<code>{api_key, action:create, amount}</code> to it.<br>"
            "<b>Step 4 —</b> Done. The bot creates the order, shows the QR and verifies "
            "the order id automatically."
            "</blockquote>"
            "<blockquote>"
            "⚡ <b>Automatic</b> — wallet is credited as soon as the order is paid.<br>"
            f"💵 <b>Minimum:</b> <code>{money(10)}</code> · 🕒 <b>Currency:</b> INR"
            "</blockquote>"
            "<p>👇 <i>Set every field below:</i></p>"
        ),
    },
    "binance": {
        "title": "Binance Pay (Auto)",
        "emoji": "🟡",
        "tagline": "Binance Pay · order id is checked in your last 7 days",
        "fields": ["binance_key", "binance_secret"],
        "required": ["binance_key", "binance_secret"],
        "min": 10.0,
        "guide": (
            "<h2>🟡 Binance Pay — Setup Guide</h2>"
            "<blockquote>"
            "<b>Step 1 —</b> Binance → <b>Profile → API Management → Create API</b>, "
            "enable <b>Enable Reading</b> and (for Pay) keep the key restricted.<br>"
            "<b>Step 2 —</b> Copy the <b>API key</b> and the <b>Secret key</b>.<br>"
            "<b>Step 3 —</b> Paste both here. The bot signs "
            "<code>/sapi/v1/pay/transactions</code> with your secret.<br>"
            "<b>Step 4 —</b> Done. The buyer pays with Binance Pay and submits the "
            "<b>order id</b>; the bot finds it and credits the wallet."
            "</blockquote>"
            "<blockquote>"
            "⚡ <b>Automatic</b> · 🪙 <b>Currency:</b> USDT (1 USDT = "
            f"₹{INR_PER_USD:.0f})<br>"
            "🔒 <b>Tip:</b> never enable withdrawal permission on this key."
            "</blockquote>"
            "<p>👇 <i>Set every field below:</i></p>"
        ),
    },
    "cwallet": {
        "title": "Cwallet USDT (Auto)",
        "emoji": "🪙",
        "tagline": "Cwallet merchant API · txid is verified automatically",
        "fields": ["cwallet_key", "cwallet_url"],
        "required": ["cwallet_key"],
        "min": 10.0,
        "guide": (
            "<h2>🪙 Cwallet USDT — Setup Guide</h2>"
            "<blockquote>"
            "<b>Step 1 —</b> Open your Cwallet merchant panel "
            "(default <code>cwallet.rulebreaker.cc</code>).<br>"
            "<b>Step 2 —</b> Copy the <b>merchant API key</b>.<br>"
            "<b>Step 3 —</b> Paste the key here; the URL is already filled, change it "
            "only if your provider gave you another host.<br>"
            "<b>Step 4 —</b> Done. The buyer sends USDT and submits the "
            "<b>transaction id</b>; the bot verifies it and credits the wallet."
            "</blockquote>"
            "<blockquote>"
            "⚡ <b>Automatic</b> · 🪙 <b>Currency:</b> USDT "
            f"(1 USDT = ₹{INR_PER_USD:.0f})<br>"
            f"💵 <b>Minimum:</b> <code>{MIN_USDT} USDT</code>"
            "</blockquote>"
            "<p>👇 <i>Set every field below:</i></p>"
        ),
    },
    "oxapay": {
        "title": "Crypto — OxaPay (Auto)",
        "emoji": "🌐",
        "tagline": "All coins · invoice is checked automatically",
        "fields": ["oxapay_key"],
        "required": ["oxapay_key"],
        "min": 10.0,
        "guide": (
            "<h2>🌐 OxaPay — Setup Guide</h2>"
            "<blockquote>"
            "<b>Step 1 —</b> Sign up at <code>oxapay.com</code> and open "
            "<b>Dashboard → Merchant → API keys</b>.<br>"
            "<b>Step 2 —</b> Create a merchant API key and copy it.<br>"
            "<b>Step 3 —</b> Paste it here.<br>"
            "<b>Step 4 —</b> Done. The bot creates an invoice for the amount, the buyer "
            "pays with any coin, and the wallet is credited automatically."
            "</blockquote>"
            "<blockquote>"
            "⚡ <b>Automatic</b> · 🌐 <b>Coins:</b> USDT, BTC, ETH, TRX, LTC …<br>"
            f"💱 <b>Rate:</b> <code>1 USDT = ₹{INR_PER_USD:.0f}</code>"
            "</blockquote>"
            "<p>👇 <i>Set the field below:</i></p>"
        ),
    },
    "manual_upi": {
        "title": "Manual UPI (Approval)",
        "emoji": "📝",
        "tagline": "No API · you approve every payment yourself",
        "fields": ["manual_upi_id", "manual_upi_name", "manual_upi_qr"],
        "required": ["manual_upi_id"],
        "min": 10.0,
        "guide": (
            "<h2>📝 Manual UPI — Setup Guide</h2>"
            "<blockquote>"
            "<b>Step 1 —</b> Add the <b>UPI ID</b> and <b>payee name</b> buyers should "
            "pay to.<br>"
            "<b>Step 2 —</b> Upload your <b>QR image</b> (optional but recommended).<br>"
            "<b>Step 3 —</b> Done. The buyer pays, sends the amount + UTR, and you get an "
            "Approve / Reject card in this chat."
            "</blockquote>"
            "<blockquote>"
            "🕒 <b>Manual</b> — credit happens the moment you approve.<br>"
            "✅ <b>Best when</b> you do not have an automatic gateway yet."
            "</blockquote>"
            "<p>👇 <i>Set every field below:</i></p>"
        ),
    },
}

PROVIDER_ORDER = ["fampay", "upi_gateway", "binance", "cwallet", "oxapay", "manual_upi"]


# ===================== config helpers =====================
def payment_config(col) -> dict:
    return clone_settings(col)


def set_payment_field(col, field: str, value) -> str | None:
    """Validate and store one payment field. ``None`` clears it."""
    if field not in FIELD_META:
        raise ValueError("Unknown payment field.")
    raw = "" if value is None else str(value).strip()
    if field in {"fampay_upi", "manual_upi_id"}:
        if raw and (" " in raw or "@" not in raw):
            raise ValueError("That does not look like a UPI ID (for example name@fam).")
    if field in {"upi_gateway_url", "cwallet_url"}:
        if raw and not raw.startswith(("http://", "https://")):
            raise ValueError("Send the full URL, starting with https://.")
        raw = raw.rstrip("/")
    if field in {"fampay_key", "upi_gateway_key", "binance_key", "binance_secret",
                 "cwallet_key", "oxapay_key"}:
        if raw and (len(raw) < 6 or any(ch.isspace() for ch in raw)):
            raise ValueError("That key looks wrong (too short or contains spaces).")
    if field == "fampay_qr_file_id" and raw and not raw.isdigit():
        raise ValueError("Send the QR as a photo.")
    update_clone_settings(col, **{field: raw or None})
    return raw or None


def provider_ready(cfg: dict, provider: str) -> bool:
    spec = PROVIDERS.get(provider)
    if not spec:
        return False
    return all(str(cfg.get(field) or "").strip() for field in spec["required"])


def available_methods(cfg: dict) -> list[str]:
    """Providers the owner finished configuring, in a stable order."""
    return [key for key in PROVIDER_ORDER if provider_ready(cfg, key)]


def field_value(cfg: dict, field: str) -> str:
    value = cfg.get(field)
    if value is None or value == "":
        return "Not set"
    if FIELD_META[field][2]:
        try:
            import developer_api
            return developer_api.mask_key(str(value))
        except Exception:                       # pragma: no cover
            return "••••"
    return str(value)


def provider_status_line(cfg: dict, provider: str) -> str:
    spec = PROVIDERS[provider]
    ready = provider_ready(cfg, provider)
    done = sum(1 for f in spec["fields"] if str(cfg.get(f) or "").strip())
    dot = "🟢" if ready else ("🟡" if done else "⚪")
    return f"{dot} {spec['title']}"


# ===================== verification (auto_pay / oxapay) =====================
def verify_fampay(cfg: dict, reference: str) -> dict:
    key = str(cfg.get("fampay_key") or "").strip()
    if not key:
        return {"success": False, "message": "FamPay is not configured"}
    return auto_pay.verify_fampay_invoice(reference, api_key=key)


def create_upi_order(cfg: dict, amount_inr: float) -> dict:
    return auto_pay.create_upi_invoice(
        float(amount_inr),
        api_key=str(cfg.get("upi_gateway_key") or "").strip() or None,
        api_url=str(cfg.get("upi_gateway_url") or "").strip() or None,
    )


def verify_upi_order(cfg: dict, order_id: str) -> bool:
    return auto_pay.verify_upi_invoice(
        str(order_id),
        api_key=str(cfg.get("upi_gateway_key") or "").strip() or None,
        api_url=str(cfg.get("upi_gateway_url") or "").strip() or None,
    )


def verify_binance(cfg: dict, order_id: str) -> dict:
    return auto_pay.verify_binance_order(
        str(order_id).strip(),
        api_key=str(cfg.get("binance_key") or "").strip() or None,
        api_secret=str(cfg.get("binance_secret") or "").strip() or None,
    )


def verify_cwallet(cfg: dict, txid: str, *, expected_amount: float | None = None) -> dict:
    return auto_pay.verify_cwallet_payment(
        str(txid).strip(),
        expected_amount=expected_amount,
        api_key=str(cfg.get("cwallet_key") or "").strip() or None,
        api_url=str(cfg.get("cwallet_url") or "").strip() or None,
    )


def create_oxapay(cfg: dict, amount_inr: float, order_id: str) -> dict:
    usd = round(float(amount_inr) / INR_PER_USD, 2)
    return oxapay.create_invoice(usd, order_id,
                                 api_key=str(cfg.get("oxapay_key") or "").strip() or None)


def check_oxapay(cfg: dict, track_id: str) -> dict:
    """Normalised OxaPay status: ``{"paid": bool, "amount_usd": float}``."""
    raw = oxapay.check_invoice(
        str(track_id),
        api_key=str(cfg.get("oxapay_key") or "").strip() or None,
    )
    data = raw.get("data") if isinstance(raw, dict) else None
    if not isinstance(data, dict):
        data = raw if isinstance(raw, dict) else {}
    status = str(data.get("status") or raw.get("message") or "").lower()
    paid = status in {"paid", "complete", "completed", "finished"}
    try:
        amount = float(data.get("amount") or 0)
    except (TypeError, ValueError):
        amount = 0.0
    return {"paid": paid, "amount_usd": amount, "raw": raw}


# ===================== deposit ledger =====================
def reference_used(deposits, reference: str) -> bool:
    """A UTR / txid / order id can only ever credit one deposit."""
    ref = str(reference or "").strip()
    if not ref:
        return False
    try:
        if deposits.find_one({"reference": ref, "status": "approved"}):
            return True
    except Exception:
        return False
    return False


def record_deposit(deposits, *, user_id: int, username: str, amount: float,
                   method: str, reference: str, status: str = "pending",
                   extra: dict | None = None) -> dict:
    doc = {
        "_id": f"{method}-{user_id}-{int(time.time() * 1000)}",
        "user_id": int(user_id),
        "username": str(username or ""),
        "amount": round(float(amount), 2),
        "method": str(method),
        "reference": str(reference or ""),
        "status": status,
        "created_at": time.time(),
    }
    if extra:
        doc.update(extra)
    try:
        deposits.insert_one(dict(doc))
    except Exception:
        pass
    return doc


def set_deposit_status(deposits, deposit_id, status: str) -> None:
    try:
        deposits.update_one({"_id": deposit_id},
                            {"$set": {"status": status, "updated_at": time.time()}})
    except Exception:
        pass


def deposit_amount_from_usdt(amount_usdt) -> float:
    return usdt_to_inr(amount_usdt)
