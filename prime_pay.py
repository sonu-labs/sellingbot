"""Prime Pay Static Crypto address provisioning and signed settlement."""
import asyncio
from datetime import datetime, timedelta, timezone
from decimal import Decimal
import hmac
import json
import logging
import os
import re
import time
from urllib.parse import urlsplit

import pymongo
import requests
from aiohttp import web
from pymongo.errors import ConfigurationError, DuplicateKeyError, OperationFailure

from config import USD_TO_INR

PATH = '/webhooks/prime-pay'
LABELS = {'bsc': 'BEP20 (BNB Smart Chain)', 'polygon': 'Polygon'}
ADDRESS = re.compile(r'0x[0-9a-fA-F]{40}')
AMOUNT = re.compile(r'[0-9]{1,15}(?:\.[0-9]{1,18})?')
log = logging.getLogger(__name__)


def webhook_url():
    """The public URL the wallet must POST to, or ``''`` when the host is unknown.

    The bot only exposes this route when it also starts its web server (``PORT``
    on Render, or any of the public-URL variables below), so the admin panel can
    print the exact value to paste into Prime Wallet instead of a placeholder.
    """
    for name in ('PUBLIC_URL', 'RENDER_EXTERNAL_URL', 'WEBHOOK_BASE_URL',
                 'BASE_URL', 'SERVICE_URL_0', 'SERVICE_URL'):
        base = (os.getenv(name) or '').strip()
        if base.startswith(('http://', 'https://')):
            return base.rstrip('/') + PATH
    port = (os.getenv('PORT') or '').strip()
    if port.isdigit():
        return f'<your-host>{PATH}'      # served on :PORT, host only the deploy knows
    return ''


def provision(addresses, uid, key):
    saved = addresses.find_one({'_id': uid})
    if saved:
        return saved
    response = requests.post('https://app.erenlabs.xyz/api/v1/static/address',
                             json={'user_ref': str(uid)}, headers={'X-API-Key': key},
                             timeout=8, allow_redirects=False)
    if response.status_code != 200:
        raise ValueError('Address request declined')
    body = response.json()
    user = body['user']
    address = user['address']
    url = urlsplit(user['deposit_url'])
    if (body.get('ok') is not True or user['user_ref'] != str(uid)
            or not ADDRESS.fullmatch(address) or url.scheme != 'https'
            or url.netloc != 'app.erenlabs.xyz'
            or not re.fullmatch(r'/deposit/dt_[A-Za-z0-9_-]+', url.path)):
        raise ValueError('Invalid address response')
    networks = {}
    for item in user['networks']:
        chain = item['chain']
        if (item['currency'] == 'USDT' and isinstance(chain, str)
                and re.fullmatch(r'[a-z0-9_-]{1,32}', chain)):
            if chain == 'bsc':
                networks['bsc'] = chain
            elif item['network'].casefold() == 'polygon':
                networks['polygon'] = chain
    minimum = user['min_deposit']
    if not AMOUNT.fullmatch(minimum) or Decimal(minimum) <= 0 or not networks:
        raise ValueError('Invalid deposit settings')
    doc = {'_id': uid, 'address': address, 'deposit_url': user['deposit_url'],
           'networks': networks, 'minimum': minimum}
    try:
        addresses.insert_one(doc)
    except DuplicateKeyError:
        return addresses.find_one({'_id': uid})
    return doc


def valid_signature(secret, timestamp, signature, raw):
    if not secret or not re.fullmatch(r'[0-9]{1,12}', timestamp):
        return False
    if abs(time.time() - int(timestamp)) > 300 or not re.fullmatch(r'sha256=[0-9a-f]{64}', signature):
        return False
    digest = hmac.digest(secret.encode(), timestamp.encode() + b'.' + raw, 'sha256').hex()
    return hmac.compare_digest(signature, 'sha256=' + digest)


def settle(db, data):
    if not isinstance(data, dict) or data.get('status') != 'received' or data.get('credited') is not True:
        raise ValueError('Invalid settlement status')
    ref, deposit_id, raw_amount, address, chain = (
        data.get(k) for k in ('user_ref', 'deposit_id', 'amount', 'address', 'chain'))
    if not all(isinstance(v, str) for v in (ref, deposit_id, raw_amount, address, chain)):
        raise ValueError('Invalid settlement fields')
    if not re.fullmatch(r'[1-9][0-9]{0,17}', ref) or not re.fullmatch(r'dp_[0-9a-fA-F]{16}', deposit_id):
        raise ValueError('Invalid settlement identifiers')
    if not AMOUNT.fullmatch(raw_amount) or Decimal(raw_amount) <= 0 or not ADDRESS.fullmatch(address):
        raise ValueError('Invalid settlement amount or address')
    uid = int(ref)
    saved = db.prime_pay_addresses.find_one({'_id': uid})
    if not saved or saved['address'].lower() != address.lower():
        raise ValueError('Unrecognized deposit address')
    route = next((k for k, v in saved['networks'].items() if v == chain), None)
    if data.get('currency') != 'USDT' or route not in LABELS:
        return None
    amount = float(Decimal(raw_amount) * Decimal(str(USD_TO_INR)))
    now = datetime.now(timezone.utc)
    tx = {'_id': 'prime_pay:' + deposit_id.lower(), 'user_id': uid, 'method': 'prime_pay',
          'deposit_id': deposit_id, 'network': LABELS[route], 'currency': 'USDT',
          'amount_usdt': raw_amount, 'amount': amount, 'amount_inr': amount,
          'status': 'paid', 'created_at': now, 'settled_at': now}

    def credit(session=None):
        if db.transactions.find_one({'_id': tx['_id']}, session=session):
            return None
        db.transactions.insert_one(tx.copy(), session=session)
        user = db.users.find_one_and_update({'_id': uid}, {'$inc': {'balance': amount}},
                                            session=session, return_document=pymongo.ReturnDocument.AFTER)
        if not user:
            raise ValueError('Deposit user not found')
        referrer = user.get('referred_by')
        if referrer and referrer != uid:
            features = db.settings.find_one({'_id': 'bot_features'}, session=session) or {}
            commission = round(amount * float(features.get('refer_commission_percent', 2)) / 100, 2)
            if commission > 0:
                db.users.update_one({'_id': referrer}, {'$inc': {'balance': commission,
                                    'referral_earnings': commission}}, session=session)
        return tx, user['balance']

    def credit_once():
        """Exactly-once credit without a session, for standalone MongoDB."""
        try:
            return credit()
        except DuplicateKeyError:      # a parallel webhook/poll won the race
            return None

    try:
        session_ctx = db.client.start_session()
    except (OperationFailure, ConfigurationError, AttributeError) as exc:
        log.warning('Prime Pay: no session support (%s) — crediting without a transaction', exc)
        return credit_once()
    with session_ctx as session:
        try:
            return session.with_transaction(credit, write_concern=pymongo.WriteConcern('majority'))
        except DuplicateKeyError:
            if db.transactions.find_one({'_id': tx['_id']}):
                return None
            raise
        except (OperationFailure, ConfigurationError) as exc:
            # MongoDB on a standalone/sharded-without-mongos deployment rejects
            # transactions; the unique ``_id`` on the transaction still keeps a
            # double webhook + manual check from crediting the same deposit twice.
            if not _transactions_unsupported(exc):
                raise
            log.warning('Prime Pay: transactions unsupported (%s) — idempotent fallback', exc)
            return credit_once()


def _transactions_unsupported(exc) -> bool:
    text = str(exc).lower()
    return (getattr(exc, 'code', None) in (20, 251, 263)
            or 'replica set' in text or 'mongos' in text or 'transaction' in text)



class CheckUnavailable(Exception):
    """Address missing or per-user manual check cooldown not elapsed."""


def check_deposits(db, uid, key, *, stamp='last_manual_check', cooldown=30):
    """Check the requesting user's deposits and reuse webhook settlement.

    ``stamp``/``cooldown`` let the background poller keep its own, slower
    throttle (``last_auto_check``) so a poll never blocks the buyer's own
    ✅ Check Payment button.
    """
    now = datetime.now(timezone.utc)
    claim = db.prime_pay_addresses.update_one(
        {'_id': uid, '$or': [{stamp: {'$exists': False}},
                              {stamp: {'$lte': now - timedelta(seconds=cooldown)}}]},
        {'$set': {stamp: now}},
    )
    if not claim.modified_count:
        raise CheckUnavailable
    response = requests.post('https://app.erenlabs.xyz/api/v1/static/deposits',
                             json={'user_ref': str(uid), 'limit': 100},
                             headers={'X-API-Key': key}, timeout=8, allow_redirects=False)
    if response.status_code != 200:
        raise ValueError('Deposit check declined')
    body = response.json()
    if not isinstance(body, dict) or body.get('ok') is not True or not isinstance(body.get('deposits'), list):
        raise ValueError('Invalid deposit listing')
    credits = []
    already_received = False
    for data in body['deposits'][:100]:
        if (not isinstance(data, dict) or data.get('user_ref') != str(uid)
                or data.get('status') != 'received' or data.get('currency') != 'USDT'):
            continue
        try:
            with pymongo.timeout(7):
                result = settle(db, data)
        except ValueError:
            log.warning('Ignored an invalid Prime Pay deposit in manual check')
            continue
        if result:
            credits.append(result)
        elif db.transactions.find_one({'_id': 'prime_pay:' + data['deposit_id'].lower(), 'user_id': uid}):
            already_received = True
    return credits, already_received

def register_webhook(app, db, bot):
    async def notify(tx, balance):
        try:
            await bot.send_message(tx['user_id'], '✅ <b>USDT Deposit Credited</b>\n'
                                   f"Network: {tx['network']}\nReceived: {tx['amount_usdt']} USDT\n"
                                   f"Added: ₹{tx['amount']:,.2f}\nBalance: ₹{balance:,.2f}\n"
                                   f"Deposit ID: <code>{tx['deposit_id']}</code>", parse_mode='HTML')
        except Exception:
            log.warning('Prime Pay credit notification failed')

    def process(headers, raw):
        with pymongo.timeout(7):
            settings = db.settings.find_one({'_id': 'gateway_api'}, {'prime_pay_webhook_secret': 1}) or {}
            secret = settings.get('prime_pay_webhook_secret') or os.getenv('PRIME_PAY_WEBHOOK_SECRET', '').strip()
            if not secret:
                return 503, None
            if not valid_signature(secret, headers.get('X-PrimePay-Timestamp', ''),
                                   headers.get('X-PrimePay-Signature', ''), raw):
                return 401, None
            event = json.loads(raw)
            if not isinstance(event, dict):
                raise ValueError('Invalid event')
            return 200, settle(db, event.get('data')) if event.get('event') == 'deposit.received' else None

    tasks = set()

    async def hook(request):
        try:
            raw = await asyncio.wait_for(request.read(), timeout=2)
            status, result = await asyncio.to_thread(process, request.headers, raw)
        except web.HTTPException:
            raise
        except ValueError:
            return web.Response(status=400)
        except Exception:
            log.warning('Prime Pay webhook processing failed; retry required')
            return web.Response(status=503)
        if result:
            task = asyncio.create_task(notify(*result))
            tasks.add(task)
            task.add_done_callback(tasks.discard)
        return web.Response(status=status)

    app.router.add_post(PATH, hook)
