#---------- Auto Payment Helpers: UPI Gateway / FamPay / Binance Pay / Cwallet ----------
import hashlib
import hmac
import logging
import os
import time

import requests

from config import (
    UPI_API_KEY, UPI_API_URL,
    FAMPAY_VERIFY_API_URL,
    BINANCE_API_KEY, BINANCE_SECRET,
)
import fampay_settings
import gateway_settings

try:
    import config as _config
except Exception:  # pragma: no cover - the normal deployment always has config.py
    _config = None


# Cwallet's API key is a secret and should be supplied through config.py or an
# environment variable.  Keeping the URL configurable is useful for staging,
# while the production URL from the API documentation remains the default.
CWALLET_API_KEY = (
    getattr(_config, "CWALLET_API_KEY", None) if _config else None
) or os.getenv("CWALLET_API_KEY", "")
CWALLET_API_URL = (
    getattr(_config, "CWALLET_API_URL", None) if _config else None
) or os.getenv("CWALLET_API_URL", "https://cwallet.rulebreaker.cc")
CWALLET_API_URL = str(CWALLET_API_URL).rstrip("/")

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger("AutoPay")


# ================= UPI Gateway (jackdev.tech) =================
def upi_credentials():
    """Current ``(api_key, api_url)`` — admin panel first, env fallback."""
    try:
        return gateway_settings.resolve_credentials("upi_api_key", "upi_api_url")
    except Exception:  # pragma: no cover - never break a deposit here
        return str(UPI_API_KEY or ""), str(UPI_API_URL or "")


def cwallet_credentials():
    """Current ``(api_key, api_url)`` for the Cwallet USDT gateway."""
    try:
        return gateway_settings.resolve_credentials("cwallet_api_key", "cwallet_api_url")
    except Exception:  # pragma: no cover
        return str(CWALLET_API_KEY or ""), str(CWALLET_API_URL or "")


def binance_credentials():
    """Current ``(api_key, secret)`` — admin panel first, env fallback."""
    try:
        return gateway_settings.resolve_credentials("binance_api_key", "binance_secret")
    except Exception:  # pragma: no cover
        return str(BINANCE_API_KEY or ""), str(BINANCE_SECRET or "")


def create_upi_invoice(amount: float, *, api_key: str | None = None,
                       api_url: str | None = None):
    """Create a UPI order. Returns dict with success/order_id/qr_url or error.

    ``api_key`` / ``api_url`` let a cloned store use its own gateway account;
    when they are omitted the main bot's panel credentials are used.
    """
    if not api_key:
        api_key, default_url = upi_credentials()
        api_url = api_url or default_url
    if not api_key:
        logger.error("UPI gateway key is not set (admin panel / env)")
        return {"success": False, "error": "UPI gateway is temporarily unavailable"}
    payload = {"api_key": api_key, "action": "create", "amount": amount}
    try:
        res = requests.post(api_url, json=payload, timeout=20).json()
        order_id = res.get("order_id")
        qr_url = res.get("qr_url")
        if not order_id or not qr_url:
            return {"success": False, "error": res.get("message", "Invalid response from UPI gateway")}
        return {"success": True, "order_id": order_id, "qr_url": qr_url}
    except Exception as e:
        logger.error(f"UPI create_invoice error: {e}")
        return {"success": False, "error": str(e)}


def verify_upi_invoice(order_id: str, *, api_key: str | None = None,
                       api_url: str | None = None):
    """Verify a UPI order. Returns True if paid."""
    if not api_key:
        api_key, default_url = upi_credentials()
        api_url = api_url or default_url
    if not api_key:
        logger.error("UPI gateway key is not set (admin panel / env)")
        return False
    payload = {"api_key": api_key, "action": "verify", "order_id": order_id}
    try:
        res = requests.post(api_url, json=payload, timeout=20).json()
        return bool(res.get("status") == "success" or res.get("paid") is True)
    except Exception as e:
        logger.error(f"UPI verify error: {e}")
        return False


# ================= FamPay (UTR / transaction-ID verification) =================
def verify_fampay_invoice(reference: str, api_key: str | None = None):
    """Verify a user-submitted FamPay UTR or transaction ID.

    Numeric references are sent as ``utr``; alphanumeric references are sent
    as ``transaction_id``. The static QR has no fixed amount, so the request
    deliberately omits ``amount`` and returns the actual amount received.
    """
    reference = str(reference or "").strip()
    if not reference or len(reference) > 128 or any(ch.isspace() for ch in reference):
        return {
            "success": False,
            "received": False,
            "already_verified": False,
            "status_code": 400,
            "message": "Invalid UTR or transaction ID",
        }

    # The key comes from the admin panel (fampay_settings) unless the caller
    # passed one explicitly. Nothing is hard-coded any more.
    if api_key is None:
        try:
            api_key, _source = fampay_settings.resolve_api_key()
        except Exception:  # pragma: no cover - never break a purchase here
            api_key = ""
    api_key = str(api_key or "").strip()

    if not api_key:
        # No key set in the admin panel and no env fallback. Never tell the
        # buyer that the integration is misconfigured - report a temporary
        # outage and keep the detail in the logs for the admin.
        logger.error("FamPay API key is not set (admin panel / env)")
        return {
            "success": False,
            "received": False,
            "already_verified": False,
            "status_code": 503,
            "message": "FamPay verification is temporarily unavailable",
        }

    id_field = "utr" if reference.isdigit() else "transaction_id"
    headers = {
        "Authorization": f"Bearer {api_key}",
        "Content-Type": "application/json",
        "Accept": "application/json",
    }

    try:
        response = requests.post(
            FAMPAY_VERIFY_API_URL,
            headers=headers,
            json={id_field: reference},
            timeout=20,
        )
        status_code = getattr(response, "status_code", 500)
        try:
            body = response.json()
        except ValueError:
            body = {}
        if not isinstance(body, dict):
            body = {}

        received = body.get("received") is True
        already_verified = body.get("already_verified") is True
        if (
            status_code != 200
            or body.get("success") is not True
            or not received
            or already_verified
        ):
            return {
                "success": False,
                "received": received,
                "already_verified": already_verified,
                "status_code": status_code,
                "message": body.get("message") or "Payment not verified",
            }

        transaction_id = body.get("transaction_id")
        utr = body.get("utr")
        return {
            "success": True,
            "received": True,
            "already_verified": False,
            "amount": body.get("amount"),
            "currency": body.get("currency"),
            "transaction_id": transaction_id,
            "utr": utr,
            # Keep the older normalized result key for any other callers.
            "txn": transaction_id or utr,
            "sender": body.get("sender_name"),
            "date": body.get("date"),
            "message": body.get("message"),
            "status_code": status_code,
        }
    except Exception as exc:
        logger.exception("FamPay verification request failed")
        return {
            "success": False,
            "received": False,
            "already_verified": False,
            "status_code": 500,
            "message": "FamPay verification is temporarily unavailable",
            "error": str(exc),
        }


# ================= Binance Pay =================
def get_binance_pay_transactions(*, api_key: str | None = None,
                                api_secret: str | None = None):
    """Fetch last 7 days of Binance Pay transactions.

    The key + secret are resolved on every call, so an admin rotation in
    Admin -> Payment Settings applies to the next deposit without a redeploy.
    A cloned store may pass its own key/secret instead.
    """
    if not api_key or not api_secret:
        api_key, api_secret = binance_credentials()
    if not api_key or not api_secret:
        logger.error("Binance API key/secret are not set (admin panel / env)")
        return {"data": []}
    timestamp = int(time.time() * 1000)
    query = f"timestamp={timestamp}&recvWindow=60000&startTime={timestamp - 604800000}&endTime={timestamp}"
    signature = hmac.new(api_secret.encode(), query.encode(), hashlib.sha256).hexdigest()
    url = f"https://api.binance.com/sapi/v1/pay/transactions?{query}&signature={signature}"
    headers = {"X-MBX-APIKEY": api_key}
    try:
        return requests.get(url, headers=headers, timeout=20).json()
    except Exception as e:
        logger.error(f"Binance fetch error: {e}")
        return {"data": []}


def verify_binance_order(order_or_txn_id: str, *, api_key: str | None = None,
                         api_secret: str | None = None):
    """
    Look for a matching Binance Pay transaction by orderId or transactionId.
    Returns dict with success/amount/currency/payer_name, or success=False.
    """
    data = get_binance_pay_transactions(api_key=api_key, api_secret=api_secret)
    for tx in data.get("data", []):
        if str(tx.get("orderId")) == order_or_txn_id or str(tx.get("transactionId")) == order_or_txn_id:
            return {
                "success": True,
                "amount": tx.get("amount"),
                "currency": tx.get("currency"),
                "payer_name": tx.get("payerInfo", {}).get("name", "Anonymous Payer"),
            }
    return {"success": False}


# ================= Cwallet Payment Verification =================
def verify_cwallet_payment(
    transaction_id: str,
    *,
    expected_currency: str = "USDT",
    expected_amount: float | None = None,
    api_key: str | None = None,
    api_url: str | None = None,
):
    """Verify one Cwallet transaction through the merchant API.

    The endpoint returns a successful HTTP response even when a payment was
    not found, so callers must inspect ``received`` rather than only the HTTP
    status.  The returned dictionary always contains the useful normalized
    fields and also preserves the API's message for the UI.
    """
    transaction_id = str(transaction_id or "").strip()
    if not transaction_id:
        return {
            "success": False,
            "received": False,
            "message": "Transaction ID is required",
        }

    cwallet_key, cwallet_url = cwallet_credentials()
    if api_key:
        cwallet_key = api_key
        cwallet_url = api_url or cwallet_url
    if not cwallet_key:
        logger.error("Cwallet API key is not set (admin panel / env)")
        return {
            "success": False,
            "received": False,
            "message": "Cwallet verification is temporarily unavailable",
        }

    payload = {"transaction_id": transaction_id}
    if expected_currency:
        payload["expected_currency"] = expected_currency
    if expected_amount is not None:
        payload["expected_amount"] = expected_amount

    headers = {
        "Authorization": f"Bearer {cwallet_key}",
        "Content-Type": "application/json",
        "Accept": "application/json",
    }
    url = f"{str(cwallet_url).rstrip('/')}/api/v1/payment/verify"

    try:
        response = requests.post(url, headers=headers, json=payload, timeout=20)
        try:
            body = response.json()
        except ValueError:
            body = {}

        if not isinstance(body, dict):
            body = {}

        status_code = getattr(response, "status_code", 200)
        received = body.get("received") is True
        success = body.get("success") is True and status_code < 400
        result = {
            "success": success,
            "received": received,
            "transaction_id": body.get("transaction_id") or transaction_id,
            "amount": body.get("amount"),
            "currency": body.get("currency"),
            "message": body.get("message") or (
                "Payment received successfully" if received else "Payment not found"
            ),
            "status_code": status_code,
        }
        if not success and status_code >= 400:
            result["error"] = result["message"]
        return result
    except Exception as e:
        logger.error(f"Cwallet verify error: {e}")
        return {
            "success": False,
            "received": False,
            "message": "Cwallet verification is temporarily unavailable",
            "error": str(e),
        }


# Descriptive aliases keep integrations that call the operation a transaction
# verification rather than a payment verification compatible.
verify_cwallet_transaction = verify_cwallet_payment
verify_cwallet = verify_cwallet_payment