"""Standalone harness: exercise the real admin panel for real.

``bot.py`` builds its Mongo client, dispatcher and handlers at import time, so
the harness stubs ``pymongo.MongoClient`` with an in-memory fake, imports the
real bot module and then feeds real callback/message updates through its
dispatcher.  It is run as a subprocess from
``tests/test_server2_admin_panel.py`` so the stub never leaks into the normal
test process.

Run manually:  BOT_TOKEN=1:x ADMIN_IDS=9999 MONGO_URI=mongodb://x/db \
               python3 -m tests.bot_panel_harness
"""

import asyncio
import copy
import os
import pathlib
import sys
import types

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))

import pymongo  # noqa: E402


class _Cursor(list):
    def sort(self, *a, **k):
        return self

    def limit(self, *a, **k):
        return self


class _Collection:
    def __init__(self):
        self.docs = []

    @staticmethod
    def _match(doc, flt):
        for key, value in (flt or {}).items():
            if key == "$or":
                if not any(_Collection._match(doc, sub) for sub in value):
                    return False
                continue
            if key == "$and":
                if not all(_Collection._match(doc, sub) for sub in value):
                    return False
                continue
            if isinstance(value, dict):
                # comparison operators ($gte / $gt / $lte / $lt / $ne / $in)
                current = doc.get(key)
                for op, expected in value.items():
                    if op == "$gte" and not (current is not None and current >= expected):
                        return False
                    elif op == "$gt" and not (current is not None and current > expected):
                        return False
                    elif op == "$lte" and not (current is not None and current <= expected):
                        return False
                    elif op == "$lt" and not (current is not None and current < expected):
                        return False
                    elif op == "$ne" and current == expected:
                        return False
                    elif op == "$in" and current not in expected:
                        return False
                continue
            if doc.get(key) != value:
                return False
        return True

    def find_one(self, flt=None, proj=None):
        for doc in self.docs:
            if self._match(doc, flt):
                return copy.deepcopy(doc)
        return None

    def find(self, *a, **k):
        return _Cursor(copy.deepcopy(d) for d in self.docs)

    def insert_one(self, doc):
        self.docs.append(copy.deepcopy(doc))
        return types.SimpleNamespace(inserted_id=doc.get("_id"))

    def update_one(self, flt, upd, upsert=False):
        for doc in self.docs:
            if self._match(doc, flt):
                if "$set" in upd:
                    doc.update(copy.deepcopy(upd["$set"]))
                if "$inc" in upd:
                    for key, delta in upd["$inc"].items():
                        doc[key] = round(float(doc.get(key) or 0.0) + float(delta), 2)
                return types.SimpleNamespace(modified_count=1, matched_count=1)
        if upsert:
            base = {k: v for k, v in (flt or {}).items() if not isinstance(v, dict)}
            if "$set" in upd:
                base.update(copy.deepcopy(upd["$set"]))
            self.docs.append(base)
            return types.SimpleNamespace(modified_count=1, matched_count=0)
        return types.SimpleNamespace(modified_count=0, matched_count=0)

    def find_one_and_update(self, flt, upd, **k):
        doc = self.find_one(flt)
        self.update_one(flt, upd, upsert=bool(k.get("upsert")))
        return doc

    def update_many(self, *a, **k):
        return types.SimpleNamespace(modified_count=0)

    def replace_one(self, *a, **k):
        return types.SimpleNamespace(modified_count=0)

    def delete_one(self, *a, **k):
        return types.SimpleNamespace(deleted_count=0)

    def delete_many(self, flt=None, *a, **k):
        before = len(self.docs)
        self.docs = [d for d in self.docs if not self._match(d, flt)]
        return types.SimpleNamespace(deleted_count=before - len(self.docs))

    def count_documents(self, flt=None):
        return sum(1 for d in self.docs if self._match(d, flt))

    def aggregate(self, *a, **k):
        return []

    def create_index(self, *a, **k):
        return "index"

    def bulk_write(self, *a, **k):
        return types.SimpleNamespace()

    def drop(self):
        self.docs = []


class _Database:
    def __init__(self):
        self.cols = {}

    def __getitem__(self, name):
        return self.cols.setdefault(name, _Collection())


class _MongoClient:
    def __init__(self, *a, **k):
        self.dbs = {}

    def __getitem__(self, name):
        return self.dbs.setdefault(name, _Database())

    def get_database(self, name=None, **k):
        return self[name or "bot"]

    def list_database_names(self):
        return ["bot"]

    def drop_database(self, *a, **k):
        pass

    def close(self):
        pass


pymongo.MongoClient = _MongoClient

from aiogram.fsm.context import FSMContext  # noqa: E402
from aiogram.fsm.storage.base import StorageKey  # noqa: E402
from aiogram.fsm.storage.memory import MemoryStorage  # noqa: E402

import bot as bot_module  # noqa: E402
import auto_pay  # noqa: E402
import gateway_settings  # noqa: E402
import developer_api  # noqa: E402
import clone as clone_system  # noqa: E402
import clone_s1 as clone_s1_mod  # noqa: E402
from datetime import datetime, timezone  # noqa: E402
from test_allapps_and_server4 import FakeMessage  # noqa: E402

ADMIN_ID = 9999
STORE = MemoryStorage()


class _Call:
    """Minimal CallbackQuery stand-in that also accepts ``answer()`` kwargs."""

    def __init__(self, data, user_id, message):
        self.id = "cb"
        self.data = data
        self.from_user = types.SimpleNamespace(id=user_id, username="admin", full_name="Admin")
        self.message = message
        self.toasts = []

    async def answer(self, text=None, show_alert=False, **kwargs):
        self.toasts.append((text, show_alert))


def _state(chat_id=ADMIN_ID, user_id=ADMIN_ID):
    return FSMContext(storage=STORE, key=StorageKey(bot_id=7, chat_id=chat_id, user_id=user_id))


async def invoke_callback(data, user_id=ADMIN_ID, message=None):
    call = _Call(data, user_id, message or FakeMessage(chat_id=user_id, user_id=user_id))
    state = _state(user_id=user_id)
    for handler in bot_module.dp.callback_query.handlers:
        matched = True
        for flt in handler.filters:
            try:
                if not await flt.call(call):
                    matched = False
                    break
            except Exception:
                matched = False
                break
        if matched:
            kwargs = {"state": state} if "state" in handler.params else {}
            await handler.call(call, **kwargs)
            return call
    raise AssertionError(f"no callback handler matched {data!r}")


async def _raw_state(user_id):
    """aiogram resolves state filters through the dispatcher's ``raw_state``."""
    data = await STORE.get_data(StorageKey(bot_id=7, chat_id=user_id, user_id=user_id))
    return await STORE.get_state(StorageKey(bot_id=7, chat_id=user_id, user_id=user_id))


async def invoke_message(text, user_id=ADMIN_ID, handler_name=None):
    msg = FakeMessage(chat_id=user_id, user_id=user_id, text=text)
    state = _state(user_id=user_id)
    raw_state = await _raw_state(user_id)
    for handler in bot_module.dp.message.handlers:
        if handler_name and getattr(handler.callback, "__name__", "") != handler_name:
            continue
        matched = True
        for flt in handler.filters:
            try:
                if not await flt.call(msg, raw_state=raw_state):
                    matched = False
                    break
            except TypeError:
                try:
                    if not await flt.call(msg):
                        matched = False
                        break
                except Exception:
                    matched = False
                    break
            except Exception:
                matched = False
                break
        if matched:
            kwargs = {"state": state} if "state" in handler.params else {}
            await handler.call(msg, **kwargs)
            return msg
    raise AssertionError(f"no message handler matched {text!r}")


async def main():
    # No network: the panel only edits/answers messages.
    async def _noop(*a, **k):
        return None

    bot_module.bot.edit_message_text = _noop
    bot_module.bot.send_message = _noop
    bot_module.server2_settings.invalidate()

    # 1. Panel opens and lists all three credentials.
    call = await invoke_callback("s2keys_home")
    assert call.message.text and "Server 2 API Keys" in call.message.text, call.message.text
    labels = [b.text for row in call.message.reply_markup.inline_keyboard for b in row]
    assert any("TG-Lion" in label for label in labels), labels
    assert any("TGPVA" in label for label in labels), labels
    print("PANEL OPEN OK", labels)

    # 2. Admin taps "set TGPVA key" -> prompt -> sends the key.
    prompt = await invoke_callback("s2key:set:tgpva_api_key")
    assert prompt.message.answers, "no prompt sent"
    assert "TGPVA" in prompt.message.answers[-1].text.replace("\u2011", "-")
    saved = await invoke_message("panel-key-9876", handler_name="save_s2_key")
    assert saved.answers, "no confirmation"
    doc = bot_module.settings_col.find_one({"_id": "server2_api"})
    assert doc and doc.get("tgpva_api_key") == "panel-key-9876", doc
    assert bot_module.s2_cred("tgpva_api_key") == "panel-key-9876"
    print("SET OK", bot_module._s2_keys_oneliner())

    # 3. The key is masked in the panel, never printed in full.
    panel = await invoke_callback("s2keys_home")
    assert "9876" in panel.message.text and "panel-key" not in panel.message.text, panel.message.text
    print("MASK OK")

    # 4. Invalid value is rejected and the old key survives.
    await invoke_callback("s2key:set:tglion_id")
    rejected = await invoke_message("not-a-number", handler_name="save_s2_key")
    assert rejected.answers and "number" in rejected.answers[-1].text.lower()
    assert bot_module.s2_cred("tglion_id") == ""
    print("VALIDATION OK")

    # 5. Clearing falls back to the environment value.
    os.environ["TGPVA_API_KEY"] = "env-key-4321"
    bot_module._S2_ENV_KEYS["tgpva_api_key"] = "env-key-4321"
    await invoke_callback("s2key:clear:tgpva_api_key")
    assert bot_module.s2_cred("tgpva_api_key") == "env-key-4321"
    print("CLEAR OK")

    # 6. Non-admins are refused.
    denied = await invoke_callback("s2keys_home", user_id=1234)
    assert denied.toasts and denied.toasts[0][1] is True, denied.toasts
    print("AUTH OK")

    # 7. Dashboard switches: 📚 API Docs ON → button present in the user menu.
    bot_module.invalidate_cache()
    panel = await invoke_callback("admin_refresh")
    admin_labels = [b.text for row in panel.message.reply_markup.inline_keyboard for b in row]
    assert any("API Docs: ON" in label for label in admin_labels), admin_labels
    _text, menu = bot_module.build_main_menu(ADMIN_ID, "Admin")
    menu_labels = [b.text for row in menu.inline_keyboard for b in row]
    assert any("API Docs" in label for label in menu_labels), menu_labels
    print("DOCS ON OK", menu_labels)

    # 7b. 📚 API Docs is never a full-width button: store ON → Store | API Docs,
    #     store OFF → API Docs | More.
    def _row_of(markup, needle):
        return next((row for row in markup.inline_keyboard
                     if any(needle in b.text for b in row)), [])

    docs_row = _row_of(menu, "API Docs")
    assert len(docs_row) == 2, [b.text for b in docs_row]
    assert any("Store" in b.text for b in docs_row), [b.text for b in docs_row]

    await invoke_callback("admin_toggle:store")
    assert bot_module.get_feature_settings()["store_enabled"] is False
    _text, menu_no_store = bot_module.build_main_menu(ADMIN_ID, "Admin")
    docs_row = _row_of(menu_no_store, "API Docs")
    assert len(docs_row) == 2, [b.text for b in docs_row]
    assert any("More" in b.text for b in docs_row), [b.text for b in docs_row]
    await invoke_callback("admin_toggle:store")
    assert bot_module.get_feature_settings()["store_enabled"] is True
    print("DOCS HALF WIDTH OK")

    # 8. Admin turns it OFF → the button disappears and the callback is blocked.
    toggled = await invoke_callback("admin_toggle:api_docs")
    assert bot_module.get_feature_settings()["api_docs_enabled"] is False
    _text, menu_off = bot_module.build_main_menu(ADMIN_ID, "Admin")
    menu_off_labels = [b.text for row in menu_off.inline_keyboard for b in row]
    assert not any("API Docs" in label for label in menu_off_labels), menu_off_labels
    blocked = await invoke_callback("api_docs")
    assert blocked.toasts and "unavailable" in (blocked.toasts[0][0] or "").lower(), blocked.toasts
    assert toggled.toasts and "disabled" in (toggled.toasts[0][0] or "").lower(), toggled.toasts
    print("DOCS OFF OK", menu_off_labels)

    # 9. The dedicated 🎛️ Switches screen toggles and stays on the same screen.
    switches = await invoke_callback("admin_open:switches")
    assert "Dashboard Switches" in switches.message.text, switches.message.text
    sw_labels = [b.text for row in switches.message.reply_markup.inline_keyboard for b in row]
    assert any("API Docs: OFF" in label for label in sw_labels), sw_labels
    again = await invoke_callback("switch_toggle:api_docs", message=switches.message)
    assert "Dashboard Switches" in again.message.text
    assert bot_module.get_feature_settings()["api_docs_enabled"] is True
    _text, menu_on = bot_module.build_main_menu(ADMIN_ID, "Admin")
    assert any("API Docs" in b.text for row in menu_on.inline_keyboard for b in row)
    print("SWITCHES OK")

    # 10. Every paginated list keeps the "• N •" current-page marker after the
    #     keyboard goes through the Premium conversion.
    from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup
    import rich_messages

    markup = InlineKeyboardMarkup(inline_keyboard=[[
        InlineKeyboardButton(text="1", callback_data="p:0"),
        InlineKeyboardButton(text="• 2 •", callback_data="noop"),
        InlineKeyboardButton(text="3", callback_data="p:2"),
    ]])
    converted = [b.text for row in rich_messages.premium_markup(markup).inline_keyboard for b in row]
    assert converted == ["1", "• 2 •", "3"], converted
    print("PAGE MARKER OK", converted)

    # 11. FamPay API key lives only in the admin panel: set → masked → clear.
    import fampay_settings

    fampay_settings.invalidate()
    pset = await invoke_callback("pset_fampay_key")
    assert pset.message.answers, "no FamPay key prompt"
    assert "FamPay API Key" in pset.message.answers[-1].text
    saved_key = await invoke_message("panel-fampay-key-123456", handler_name="admin_fampay_key")
    assert saved_key.answers, "no FamPay key confirmation"
    stored = fampay_settings.get_settings(bot_module.settings_col, use_cache=False)
    assert stored.get("api_key") == "panel-fampay-key-123456", stored
    masked, source_label, is_set = fampay_settings.status(bot_module.settings_col)
    assert is_set and source_label == "panel" and masked.endswith("3456"), (masked, source_label)
    assert "panel-fampay" not in masked
    print("FAMPAY SET OK", masked, source_label)

    cleared = await invoke_callback("pset_fampay_key_clear")
    assert cleared.toasts, "no FamPay clear confirmation"
    assert not fampay_settings.status(bot_module.settings_col)[2]
    print("FAMPAY CLEAR OK")

    # 12. FamPay cannot be activated as the INR gateway with no key set.
    blocked_gw = await invoke_callback("pset_inr:fampay")
    assert blocked_gw.toasts and "api key" in (blocked_gw.toasts[0][0] or "").lower(), blocked_gw.toasts
    print("FAMPAY GUARD OK")

    # 16. UPI + USDT (Cwallet) gateway keys are editable from the payment panel.
    upi_prompt = await invoke_callback("pset_upi_key")
    assert "UPI API Key" in upi_prompt.message.answers[-1].text
    saved_upi = await invoke_message("panel-upi-key-778899", handler_name="admin_upi_key")
    assert saved_upi.answers, "no UPI key confirmation"
    stored = gateway_settings.get_settings(bot_module.settings_col, use_cache=False)
    assert stored.get("upi_api_key") == "panel-upi-key-778899", stored
    masked_upi, src_upi, set_upi = gateway_settings.status("upi_api_key", bot_module.settings_col)
    assert set_upi and src_upi == "panel" and masked_upi.endswith("8899"), (masked_upi, src_upi)
    assert "panel-upi" not in masked_upi
    assert auto_pay.upi_credentials()[0] == "panel-upi-key-778899"
    print("UPI KEY SET OK", masked_upi, src_upi)

    await invoke_callback("pset_upi_url")
    saved_url = await invoke_message("https://upi.example.com/pay", handler_name="admin_upi_url")
    assert saved_url.answers, "no UPI URL confirmation"
    assert auto_pay.upi_credentials()[1] == "https://upi.example.com/pay"
    bad_url = await invoke_callback("pset_cwallet_url")
    rejected_url = await invoke_message("not-a-url", handler_name="admin_cwallet_url")
    assert "❌" in rejected_url.answers[-1].text, rejected_url.answers[-1].text
    print("UPI URL SET OK")

    await invoke_callback("pset_cwallet_key")
    saved_cw = await invoke_message("panel-cwallet-key-4455", handler_name="admin_cwallet_key")
    assert saved_cw.answers, "no Cwallet key confirmation"
    cw_key, cw_url = auto_pay.cwallet_credentials()
    assert cw_key == "panel-cwallet-key-4455", cw_key
    masked_cw = gateway_settings.status("cwallet_api_key", bot_module.settings_col)[0]
    assert masked_cw.endswith("4455") and "panel-cwallet" not in masked_cw
    print("CWALLET KEY SET OK", masked_cw, cw_url)

    # The panel must show the masked values, never the full keys.
    panel = await invoke_callback("pset_back")
    assert "panel-upi-key" not in (panel.message.text or ""), panel.message.text
    assert "panel-cwallet-key" not in (panel.message.text or ""), panel.message.text
    assert "8899" in panel.message.text, panel.message.text
    print("GATEWAY MASK OK")

    await invoke_callback("pset_upi_key")          # re-open the prompt to enter the state
    cleared_upi = await invoke_message("clear", handler_name="admin_upi_key")
    assert cleared_upi.answers, "no UPI clear confirmation"
    assert not gateway_settings.get_settings(bot_module.settings_col, use_cache=False).get("upi_api_key")
    print("GATEWAY CLEAR OK")

    # 18. Binance API key + secret are editable from the same panel.
    await invoke_callback("pset_binance_key")
    saved_bn = await invoke_message("panel-binance-key-1122", handler_name="admin_binance_key")
    assert saved_bn.answers, "no Binance key confirmation"
    await invoke_callback("pset_binance_secret")
    saved_bn_secret = await invoke_message("panel-binance-secret-3344",
                                           handler_name="admin_binance_secret")
    assert saved_bn_secret.answers, "no Binance secret confirmation"
    stored = gateway_settings.get_settings(bot_module.settings_col, use_cache=False)
    assert stored.get("binance_api_key") == "panel-binance-key-1122", stored
    assert stored.get("binance_secret") == "panel-binance-secret-3344", stored
    bn_key, bn_secret = auto_pay.binance_credentials()
    assert (bn_key, bn_secret) == ("panel-binance-key-1122", "panel-binance-secret-3344")
    masked_bn = gateway_settings.status("binance_secret", bot_module.settings_col)[0]
    assert masked_bn.endswith("3344") and "panel-binance" not in masked_bn, masked_bn
    panel = await invoke_callback("pset_back")
    assert "1122" in panel.message.text and "3344" in panel.message.text, panel.message.text
    assert "panel-binance" not in panel.message.text, panel.message.text
    cleared_bn = await invoke_callback("pset_binance_clear")
    assert cleared_bn.toasts, "no Binance clear confirmation"
    stored = gateway_settings.get_settings(bot_module.settings_col, use_cache=False)
    assert not stored.get("binance_api_key") and not stored.get("binance_secret"), stored
    print("BINANCE KEYS OK", bn_key, masked_bn)

    # 19. Developer API: the dashboard screen is live, and a user can create /
    #     reset / revoke a key and read the request log — same store as the
    #     website (api_keys / api_logs), same TGAS2 key format.
    docs = await invoke_callback("api_docs", user_id=ADMIN_ID)
    assert docs.message.text and "Developer API" in docs.message.text, docs.message.text
    assert "Not created" in docs.message.text, docs.message.text
    labels = [b.text for row in docs.message.reply_markup.inline_keyboard for b in row]
    urls = [b.url for row in docs.message.reply_markup.inline_keyboard for b in row if b.url]
    assert any("API Documentation" in label for label in labels), labels
    assert developer_api.docs_url() in urls, urls
    print("API DOCS SCREEN OK", labels)

    created = await invoke_callback("apidoc_create", user_id=ADMIN_ID)
    keys = bot_module.api_keys_col.find({"user_id": str(ADMIN_ID)})
    keys = list(keys)
    assert len(keys) == 1, keys
    key = str(keys[0].get("_id"))
    assert key.startswith(f"TGAS{developer_api.api_server_tag()}"), key
    assert keys[0].get("user_telegram") == ADMIN_ID, keys[0]
    assert key in created.message.text, created.message.text
    copy_buttons = [b.copy_text.text for row in created.message.reply_markup.inline_keyboard
                    for b in row if getattr(b, "copy_text", None)]
    assert key in copy_buttons, copy_buttons
    print("API KEY CREATE OK", developer_api.mask_key(key))

    # Request log written by the website API is visible in the bot.
    bot_module.api_logs_col.insert_one({
        "_id": "log-1", "api_key_id": key, "user_id": str(ADMIN_ID),
        "user_telegram": ADMIN_ID, "action": "get_balance", "method": "GET",
        "query": {}, "status_code": 200, "success": True,
        "created_at": datetime.now(timezone.utc), "duration_ms": 42,
    })
    logs = await invoke_callback("apidoc_logs", user_id=ADMIN_ID)
    assert "get_balance" in logs.message.text, logs.message.text
    assert "42 ms" in logs.message.text, logs.message.text
    print("API LOGS OK")

    reset = await invoke_callback("apidoc_reset", user_id=ADMIN_ID)
    keys = list(bot_module.api_keys_col.find({"user_id": str(ADMIN_ID)}))
    assert len(keys) == 1, keys
    new_key = str(keys[0].get("_id"))
    assert new_key != key and new_key in reset.message.text, (new_key, reset.message.text)
    print("API KEY RESET OK")

    revoked = await invoke_callback("apidoc_revoke", user_id=ADMIN_ID)
    assert not list(bot_module.api_keys_col.find({"user_id": str(ADMIN_ID)})), "key not revoked"
    assert "Not created" in revoked.message.text, revoked.message.text
    print("API KEY REVOKE OK")

    # 20. Clone Bots hub (admin only): slots, master API key, owner, start/stop.
    clone_system.invalidate()
    hub = await invoke_callback("clone_home", user_id=ADMIN_ID)
    assert "Clone Bots" in hub.message.text, hub.message.text
    assert "Fallback API key" not in hub.message.text, hub.message.text
    assert "Total users" in hub.message.text and "Total sales" in hub.message.text
    for n in (1, 2, 3):
        assert f"Clone {n}" in [b.text for row in hub.message.reply_markup.inline_keyboard
                                for b in row], hub.message.reply_markup
    print("CLONE HUB OK")

    # non-admin cannot open it
    denied = await invoke_callback("clone_home", user_id=ADMIN_ID + 5)
    assert denied.toasts and "Admin only" in (denied.toasts[0][0] or ""), denied.toasts
    print("CLONE HUB GATE OK")

    # The store never lends its own key: a clone with no key cannot buy.
    guide = await invoke_callback("clone_guide", user_id=ADMIN_ID)
    assert "How It Works" in guide.message.text, guide.message.text
    for step in ("BotFather", "/newbot", "API &amp; Stock", "Disconnect"):
        assert step in guide.message.text, (step, guide.message.text)
    hub = await invoke_callback("clone_home", user_id=ADMIN_ID)
    assert not hasattr(clone_system, "master_api_key"), "fallback key still exists"
    print("CLONE GUIDE + NO FALLBACK KEY OK")

    # user side: one clone per user (no network — probe is faked)
    user_id = ADMIN_ID + 77
    owner = clone_system.assign_slot(bot_module.settings_col, 2,
                                     token="987654321:" + "B" * 35,
                                     owner_id=user_id, username="user_own_bot")
    assert owner["owner_id"] == user_id
    try:
        clone_system.create_clone(bot_module.settings_col, user_id,
                                  "111222333:" + "C" * 35)
        raise AssertionError("second clone allowed for the same user")
    except ValueError as exc:
        assert "only one" in str(exc), exc
    card = await invoke_callback("myclone", user_id=user_id)
    assert "My Clone Bot" in card.message.text, card.message.text
    assert "@user_own_bot" in card.message.text, card.message.text
    assert any("Open My Bot" == b.text for row in card.message.reply_markup.inline_keyboard
               for b in row), card.message.reply_markup
    stats_hub = await invoke_callback("clone_home", user_id=ADMIN_ID)
    assert "@user_own_bot" in stats_hub.message.text, stats_hub.message.text
    print("CLONE USER ONE-PER-USER OK")

    # user controls: stop (token stays) → start → disconnect (token removed)
    real_start = clone_system.start_slot

    async def _fake_start(slot, **kwargs):
        return True, "started"

    clone_system.start_slot = _fake_start
    try:
        stopped = await invoke_callback("myclone_stop", user_id=user_id)
        assert "stopped" in stopped.message.text.lower(), stopped.message.text
        labels = [b.text for row in stopped.message.reply_markup.inline_keyboard for b in row]
        assert "Start Bot" in labels, labels
        assert clone_system.slot_config(bot_module.settings_col, 2)["token"], "token lost"
        started = await invoke_callback("myclone_start", user_id=user_id)
        assert started.toasts and "started" in (started.toasts[0][0] or ""), started.toasts
    finally:
        clone_system.start_slot = real_start
    confirm = await invoke_callback("myclone_disconnect", user_id=user_id)
    assert "Disconnect My Clone Bot?" in confirm.message.text, confirm.message.text
    gone = await invoke_callback("myclone_disconnect_yes", user_id=user_id)
    gone_labels = [b.text for row in gone.message.reply_markup.inline_keyboard for b in row]
    # Clone creation is scheduled for 20 November → a fresh user sees the
    # professional "Available Soon" card with a Notify Me button.
    import clone as _clone_mod
    if _clone_mod.clone_creation_open():
        assert "Create My Bot" in gone_labels, gone_labels
    else:
        assert "Bot Clone" in gone.message.text, gone.message.text
        assert "Available Soon" in gone.message.text, gone.message.text
        assert "Notify Me" in gone_labels, gone_labels
        assert "20 November" in gone.message.text, gone.message.text
        notified = await invoke_callback("myclone_notify", user_id=user_id)
        assert notified.toasts, notified.toasts
        print("CLONE SOON CARD OK", gone_labels)
    assert clone_system.slot_config(bot_module.settings_col, 2)["token"] == "", "token kept"
    assert clone_system.owner_slot(bot_module.settings_col, user_id) is None
    print("CLONE USER STOP/START/DISCONNECT OK")

    # token validation + slot save + owner
    slot = await invoke_callback("clone_slot:1", user_id=ADMIN_ID)
    assert "Clone #1" in slot.message.text, slot.message.text
    bad = clone_system.validate_token
    try:
        bad("not-a-token")
        raise AssertionError("invalid token accepted")
    except ValueError:
        pass
    token = "123456789:" + "A" * 35
    saved_slot = clone_system.save_slot(bot_module.settings_col, 1, token=token,
                                        owner_id=ADMIN_ID, username="clone_demo")
    assert saved_slot["token"] == token and saved_slot["owner_id"] == ADMIN_ID
    masked_token = clone_system.mask_token(token)
    assert masked_token.startswith("123456789:") and "••••" in masked_token, masked_token
    assert len(masked_token) < len(token) / 2, masked_token
    print("CLONE SLOT SAVE OK", clone_system.mask_token(token))

    # 21. A clone bot itself: menu layout + direct country list + buy + code.
    #     The main API is faked, nothing leaves the process.
    import clone as clone_system_mod
    app = clone_system_mod.CloneApp(1, token, db=bot_module.db,
                                    settings_col=bot_module.settings_col,
                                    owner_id=ADMIN_ID, title="Clone Demo")
    app.username = "sonu_store_bot"          # normally resolved from getMe()
    clone_system_mod.update_clone_settings(
        app.cols["settings"], bot_name="Sonu Store", support="clone_support_handle",
        markup=10,
    )
    clone_pay_mod = clone_system_mod.clone_pay
    clone_pay_mod.set_payment_field(app.cols["settings"], "fampay_upi", "clone@fam")
    clone_pay_mod.set_payment_field(app.cols["settings"], "fampay_key", "FAMPAYKEY123")
    menu = clone_system_mod.main_menu_markup()
    labels = [[b.text for b in row] for row in menu.inline_keyboard]
    assert labels[0] == ["Buy Telegram Account"], labels
    # 🚀 Social Media Services sits directly under Buy Telegram.
    assert labels[1] == ["Social Media Services"], labels
    assert labels[2] == ["Recharge", "Account"], labels
    assert labels[3] == ["Refer & Earn", "More"], labels
    assert labels[4] == ["Support"], labels
    callback_data = [b.callback_data for row in menu.inline_keyboard for b in row]
    assert "cl_buy" in callback_data, callback_data
    more_labels = [[b.text for b in row]
                   for row in clone_system_mod.more_markup().inline_keyboard]
    assert more_labels[0] == ["Balance", "Transfer Balance"], more_labels
    assert more_labels[1] == ["Redeem", "History"], more_labels
    assert more_labels[2] == ["Settings"], more_labels
    print("CLONE MENU OK", labels)
    print("CLONE MORE MENU OK", more_labels)

    fake_countries = {"countries": {
        "IN": {"name": "India", "code": "IN", "qty": 12, "price": "0.30"},
        "PH": {"name": "Philippines", "code": "PH", "qty": 5, "price": "0.10"},
        "XX": {"name": "Empty", "code": "XX", "qty": 0, "price": "0.05"},
    }}
    rows = clone_system_mod.country_rows(fake_countries["countries"], 10)
    assert [r["code"] for r in rows] == ["PH", "IN"], rows      # cheapest first, no stock dropped
    assert rows[0]["price"] == round(0.10 * 1.2 * 100 * 1.1, 2), rows[0]
    print("CLONE PRICE/STOCK OK", [(r["code"], r["price"]) for r in rows])

    sent_clone = []

    async def _clone_send(chat_id, text, **kwargs):
        sent_clone.append((chat_id, text))
        return types.SimpleNamespace(message_id=1)

    app.bot.send_message = _clone_send
    import clone_app as clone_app_mod
    clone_app_mod.api_countries = lambda base, key, markup=0: rows
    clone_app_mod.api_buy = lambda base, key, code: {
        "Number": "919812345678", "price": "0.30", "order_id": "api-1",
    }
    clone_app_mod.api_code = lambda base, key, number: {"code": "777888", "pass": "pw1"}

    clone_calls = []

    async def clone_invoke(data, user_id=ADMIN_ID, message=None):
        call = _Call(data, user_id, message or FakeMessage(chat_id=user_id, user_id=user_id))
        state = FSMContext(storage=app.dp.storage,
                           key=StorageKey(bot_id=7, chat_id=user_id, user_id=user_id))
        for handler in app.dp.callback_query.handlers:
            matched = True
            for flt in handler.filters:
                try:
                    if not await flt.call(call):
                        matched = False
                        break
                except Exception:
                    matched = False
                    break
            if matched:
                kwargs = {"state": state} if "state" in handler.params else {}
                await handler.call(call, **kwargs)
                return call
        raise AssertionError(f"clone: no handler for {data!r}")

    clone_calls.append(app)
    # Recharge first so the buyer has balance, then buy.
    balance = await clone_invoke("cl_account")
    assert "My Account" in balance.message.text, balance.message.text
    print("CLONE ACCOUNT OK")

    app.cols["users"].update_one({"_id": ADMIN_ID}, {"$set": {"username": "buyer",
                                                              "balance": 500.0}})
    servers = await clone_invoke("cl_buy")
    server_labels = [b.text for row in servers.message.reply_markup.inline_keyboard
                     for b in row]
    assert "Server 1 (Main Server)" in server_labels, server_labels
    assert "Server 2 (Good Quality)" in server_labels, server_labels
    print("CLONE SERVERS OK", server_labels[:2])

    bought = await clone_invoke("cl_srv:2")
    assert "Server 2 (Good Quality)" in bought.message.text, bought.message.text
    bought = await clone_invoke("cl_c:IN")
    assert "Order Confirmation" in bought.message.text, bought.message.text
    paid = await clone_invoke("cl_go:IN")
    assert "Number Purchased" in paid.message.text, paid.message.text
    assert "+919812345678" in paid.message.text, paid.message.text
    order_doc = app.cols["orders"].find_one({"number": "919812345678"})
    assert order_doc and order_doc["price"] == round(0.30 * 100 * 1.1, 2), order_doc
    fresh_user = app.cols["users"].find_one({"_id": ADMIN_ID})
    assert round(fresh_user["balance"], 2) == round(500.0 - order_doc["price"], 2), fresh_user
    assert any("New Purchase" in text for _c, text in sent_clone), sent_clone
    print("CLONE BUY OK", order_doc["price"], fresh_user["balance"])

    # ---- Server 1: the store's own accounts, the clone's own profit ----
    store_db = bot_module.db
    store_db["countries"].insert_one({"_id": "S1India", "name": "S1 India",
                                      "price": 100.0, "stock": 2})
    store_db["numbers"].insert_one({"_id": "s1-1", "number": "919700000001",
                                    "country": "S1 India", "used": False,
                                    "string_session": "fake-session", "password": None})
    # The clone owner pays the store price from his **main store** wallet.
    store_db["users"].update_one({"_id": ADMIN_ID}, {"$set": {"balance": 1000.0}},
                                 upsert=True)
    store_wallet = lambda: round(
        float((store_db["users"].find_one({"_id": ADMIN_ID}) or {}).get("balance") or 0), 2)
    s1_menu = await clone_invoke("cl_srv:1")
    assert "Server 1 (Main Server)" in s1_menu.message.text, s1_menu.message.text
    s1_labels = [b.text for row in s1_menu.message.reply_markup.inline_keyboard for b in row]
    assert any("S1 India" in text for text in s1_labels), s1_labels
    s1_rows = clone_s1_mod.stock_rows(store_db, app.markup())
    assert s1_rows and s1_rows[0]["price"] == round(100.0 * 1.1, 2), s1_rows
    confirm = await clone_invoke("cl_s1c:S1 India")
    assert "Server 1 (Main Server)" in confirm.message.text, confirm.message.text
    before = float(app.cols["users"].find_one({"_id": ADMIN_ID})["balance"])
    # The real code reader needs Telethon; the fake session is patched out.
    real_fetch = clone_s1_mod.fetch_code

    async def _fake_fetch(db, number, limit=10):
        return {"code": "445566", "password": "None", "error": ""}

    clone_s1_mod.fetch_code = _fake_fetch
    try:
        s1_buy = await clone_invoke("cl_s1go:S1 India")
        assert "Number Purchased" in s1_buy.message.text, s1_buy.message.text
        assert "919700000001" in s1_buy.message.text, s1_buy.message.text
        after = float(app.cols["users"].find_one({"_id": ADMIN_ID})["balance"])
        assert round(before - after, 2) == 110.0, (before, after)
        # ₹100 (store price) left the owner's main store wallet, ₹10 is his profit.
        assert round(store_wallet(), 2) == 900.0, store_wallet()
        s1_order = app.cols["orders"].find_one({"number": "919700000001"})
        assert s1_order["server"] == "s1", s1_order
        assert round(s1_order["store_price"], 2) == 100.0, s1_order
        assert round(s1_order["profit"], 2) == 10.0, s1_order
        assert store_db["numbers"].find_one({"_id": "s1-1"})["used"] is True
        assert store_db["countries"].find_one({"_id": "S1India"})["stock"] == 1
        s1_code = await clone_invoke("cl_code:" + str(s1_order["_id"]))
        assert "445566" in s1_code.message.text, s1_code.message.text
        assert any("(1)" in text or "Server" in text for _c, text in sent_clone), sent_clone
    finally:
        clone_s1_mod.fetch_code = real_fetch
    print("CLONE SERVER 1 BUY OK", before, after, "store wallet", store_wallet())

    # Owner's main store wallet too low → sale fails, nobody is charged, the
    # number stays in stock and the buyer only sees "purchase failed".
    store_db["countries"].update_one({"_id": "S1India"}, {"$set": {"stock": 1}}, upsert=True)
    store_db["numbers"].insert_one({"_id": "s1-2", "number": "919700000002",
                                    "country": "S1 India", "used": False,
                                    "string_session": "fake-session", "password": None})
    store_db["users"].update_one({"_id": ADMIN_ID}, {"$set": {"balance": 40.0}}, upsert=True)
    app.cols["users"].update_one({"_id": ADMIN_ID}, {"$set": {"balance": 300.0}})
    broke = await clone_invoke("cl_s1go:S1 India")
    assert broke.toasts, broke.toasts
    toast = " | ".join(str(text or "") for text, _alert in broke.toasts)
    assert "purchase failed" in toast.lower(), broke.toasts
    assert "contact support" in toast.lower(), broke.toasts
    assert round(float(app.cols["users"].find_one({"_id": ADMIN_ID})["balance"]), 2) == 300.0
    assert round(store_wallet(), 2) == 40.0, store_wallet()
    assert store_db["numbers"].find_one({"_id": "s1-2"})["used"] is False, "number wasted"
    assert not app.cols["orders"].find_one({"number": "919700000002"}), "ghost order"
    print("CLONE SERVER 1 OWNER BALANCE GATE OK", toast[:48])

    # Main bot switches Server 1 off → the clone switches off in the same second.
    bot_module.settings_col.update_one({"_id": "server_config"},
                                       {"$set": {"s1": "maintenance"}}, upsert=True)
    off = await clone_invoke("cl_buy")
    off_labels = [b.text for row in off.message.reply_markup.inline_keyboard for b in row]
    assert "Server 1 (Main Server) — OFF" in off_labels, off_labels
    blocked = await clone_invoke("cl_srv:1")
    assert blocked.toasts and "maintenance" in (blocked.toasts[0][0] or "").lower(), blocked.toasts
    off_buy = await clone_invoke("cl_s1go:S1 India")
    assert off_buy.toasts, off_buy.toasts
    assert "maintenance" in (off_buy.toasts[0][0] or "").lower(), off_buy.toasts
    bot_module.settings_col.update_one({"_id": "server_config"},
                                       {"$set": {"s1": "active"}}, upsert=True)
    on = await clone_invoke("cl_buy")
    on_labels = [b.text for row in on.message.reply_markup.inline_keyboard for b in row]
    assert "Server 1 (Main Server)" in on_labels, on_labels
    print("CLONE SERVER 1 FOLLOWS MAIN SWITCH OK")

    sent_clone.clear()
    code_view = await clone_invoke("cl_code:" + str(order_doc["_id"]))
    assert "777888" in code_view.message.text, code_view.message.text
    assert sent_clone, "clone code log not sent"
    clone_system_mod.update_clone_settings(app.cols["settings"], sales_channel="-100777",
                                           admin_channel="-100888")
    sent_clone.clear()
    order2 = dict(order_doc)
    order2["_id"] = "clone-order-2"
    order2["public_logged"] = False
    app.cols["orders"].insert_one(order2)
    code_view = await clone_invoke("cl_code:clone-order-2")
    channels = [chat for chat, _t in sent_clone]
    assert "-100777" in channels and "-100888" in channels, channels
    card_text = next(t for c, t in sent_clone if c == "-100777")
    assert "@sonu_store_bot" in card_text, card_text      # this clone's own bot
    assert "@TGAForu" not in card_text, card_text          # never the main store
    assert "@TGAStore1Bot" not in card_text, card_text
    assert "@sonu_updates" not in card_text, card_text     # no channel set yet
    assert "Sonu Store" in card_text, card_text            # falls back to bot name
    print("CLONE CODE LOG OK", channels)
    print("CLONE CARD FOOTER OK", card_text.rsplit("<p>", 1)[-1][:80])

    # 22. Owner panel: sectioned, English, no “Clone #” banner.
    panel = await clone_invoke("cl_admin")
    assert "Admin Control Panel" in panel.message.text, panel.message.text
    assert "Clone #" not in panel.message.text, panel.message.text
    panel_labels = [b.text for row in panel.message.reply_markup.inline_keyboard for b in row]
    for expected in ("Business", "API & Stock", "Payments", "Pricing", "Settings",
                     "Statistics"):
        assert expected in panel_labels, panel_labels
    payments = await clone_invoke("cl_adm:payments")
    assert "Payments" in payments.message.text, payments.message.text
    fampay_screen = await clone_invoke("cl_adm:pay:fampay")
    assert "Setup Guide" in fampay_screen.message.text, fampay_screen.message.text
    assert "fampay.rulebreaker.cc" in fampay_screen.message.text
    assert "Cwallet" not in payments.message.text, payments.message.text
    pay_rows = [b.text for row in payments.message.reply_markup.inline_keyboard for b in row]
    assert any("OxaPay" in text for text in pay_rows), pay_rows
    assert not any("Cwallet" in text for text in pay_rows), pay_rows
    oxa = await clone_invoke("cl_adm:pay:oxapay")
    assert "invoice" in oxa.message.text.lower(), oxa.message.text
    assert "no wallet address" in oxa.message.text.lower(), oxa.message.text
    body = await clone_invoke("cl_adm:api")
    assert "api/v1" not in body.message.text, body.message.text
    assert "Endpoint" not in body.message.text, body.message.text
    print("CLONE PAYMENT/API PRIVACY OK")
    pricing = await clone_invoke("cl_adm:pricing")
    assert "Profit" in pricing.message.text, pricing.message.text
    print("CLONE ADMIN SECTIONS OK", panel_labels)

    # 24. Language switch works inside the clone.
    await clone_invoke("cl_lang:ru")
    russian = clone_system_mod.main_menu_markup({"language": "ru"})
    ru_labels = [b.text for row in russian.inline_keyboard for b in row]
    assert ru_labels != labels, ru_labels
    await clone_invoke("cl_lang:en")
    print("CLONE LANGUAGE OK", ru_labels[0])

    # 23. Dashboard name: the user's real name + the bot's own name.
    clone_system_mod.update_clone_settings(app.cols["settings"], bot_name="Sonu Store")
    home = await clone_invoke("cl_home")
    assert "Sonu Store" in home.message.text, home.message.text
    assert "Welcome, " in home.message.text, home.message.text
    assert "Friend" not in home.message.text, home.message.text
    print("CLONE DASHBOARD NAME OK")

    # 25. Automatic FamPay recharge: owner key + UTR verification (faked).
    import clone_pay as clone_pay_mod
    clone_pay_mod.set_payment_field(app.cols["settings"], "fampay_upi", "clone@fam")
    clone_pay_mod.set_payment_field(app.cols["settings"], "fampay_key", "FAMPAYKEY123")
    clone_pay_mod.verify_fampay = lambda cfg, ref: {
        "success": True, "received": True, "amount": 500, "currency": "INR",
    }
    recharge = await clone_invoke("cl_recharge")
    assert "FamPay UPI" in recharge.message.text, recharge.message.text
    await clone_invoke("cl_pay:fampay")

    async def clone_send_text(text, user_id=ADMIN_ID):
        msg = FakeMessage(chat_id=user_id, user_id=user_id, text=text)
        key = StorageKey(bot_id=7, chat_id=user_id, user_id=user_id)
        state = FSMContext(storage=app.dp.storage, key=key)
        raw_state = await app.dp.storage.get_state(key)
        for handler in app.dp.message.handlers:
            matched = True
            for flt in handler.filters:
                try:
                    if not await flt.call(msg, raw_state=raw_state):
                        matched = False
                        break
                except TypeError:
                    try:
                        if not await flt.call(msg):
                            matched = False
                            break
                    except Exception:
                        matched = False
                        break
                except Exception:
                    matched = False
                    break
            if matched:
                kwargs = {"state": state} if "state" in handler.params else {}
                await handler.call(msg, **kwargs)
                return msg
        raise AssertionError(f"clone: no message handler for {text!r}")

    before = float(app.cols["users"].find_one({"_id": ADMIN_ID})["balance"])
    paid_msg = await clone_send_text("123456789012")
    after = float(app.cols["users"].find_one({"_id": ADMIN_ID})["balance"])
    assert round(after - before, 2) == 500.0, (before, after)
    assert any("Payment Verified" in (m.text or "") for m in paid_msg.answers), \
        [m.text for m in paid_msg.answers]
    print("CLONE FAMPAY RECHARGE OK", before, after)

    # 26. Manual UPI recharge: owner gets an Approve / Reject card.
    clone_pay_mod.set_payment_field(app.cols["settings"], "manual_upi_id", "owner@upi")
    await clone_invoke("cl_recharge")
    await clone_invoke("cl_pay:manual_upi")
    sent_clone.clear()
    await clone_send_text("250 998877665544")
    pending = app.cols["deposits"].find_one({"reference": "998877665544"})
    assert pending and pending["status"] == "pending", pending
    assert any("New Deposit Request" in t for _c, t in sent_clone), sent_clone
    before = float(app.cols["users"].find_one({"_id": ADMIN_ID})["balance"])
    approved = await clone_invoke("cl_dep_ok:" + str(pending["_id"]), user_id=ADMIN_ID)
    after = float(app.cols["users"].find_one({"_id": ADMIN_ID})["balance"])
    assert round(after - before, 2) == 250.0, (before, after)
    assert app.cols["deposits"].find_one({"_id": pending["_id"]})["status"] == "approved"
    print("CLONE MANUAL APPROVAL OK", before, after)

    # 24b. Owner sets his own updates channel → it lands in the card footer.
    prompt = await clone_invoke("cl_set:updates_channel")
    assert "Updates Channel" in prompt.message.text, prompt.message.text
    await clone_send_text("@sonu_updates")
    cfg = clone_system_mod.clone_settings(app.cols["settings"])
    assert cfg.get("updates_channel") == "@sonu_updates", cfg.get("updates_channel")
    footer = app.card_footer()
    assert "@sonu_updates" in footer and "@sonu_store_bot" in footer, footer
    assert "Sonu Store" not in footer, footer
    # the endpoint can never be edited from a clone panel
    stale = await clone_invoke("cl_set:api_base")
    assert "API Endpoint" not in (stale.message.text or ""), stale.message.text
    print("CLONE UPDATES CHANNEL OK", footer.split("||")[1][:40])

    # 24c. Owner panel → Users → Cut Balance (wallet charge, never negative).
    users_screen = await clone_invoke("cl_adm:users")
    assert "Users" in users_screen.message.text, users_screen.message.text
    cut_labels = [b.text for row in users_screen.message.reply_markup.inline_keyboard
                  for b in row]
    assert "Cut Balance" in cut_labels, cut_labels
    prompt = await clone_invoke("cl_cutbal")
    assert "Cut Balance" in prompt.message.text, prompt.message.text
    await clone_send_text(str(ADMIN_ID))
    amount_prompt = app.cols["users"].find_one({"_id": ADMIN_ID})
    assert amount_prompt, "user missing"
    before = float(amount_prompt["balance"])
    sent_clone.clear()
    await clone_send_text("100")
    after = float(app.cols["users"].find_one({"_id": ADMIN_ID})["balance"])
    assert round(before - after, 2) == 100.0, (before, after)
    cut_log = [text for _c, text in sent_clone if "Balance Cut" in text]
    assert cut_log, sent_clone
    print("CLONE CUT BALANCE OK", before, after)

    # A cut bigger than the wallet stops at zero and never goes negative.
    await clone_invoke("cl_cutbal")
    await clone_send_text(str(ADMIN_ID))
    await clone_send_text("99999")
    zero_balance = float(app.cols["users"].find_one({"_id": ADMIN_ID})["balance"])
    assert zero_balance == 0.0, zero_balance
    print("CLONE CUT BALANCE FLOOR OK", zero_balance)

    # Owner panel → Users → Add Balance (the mirror of Cut Balance).
    add_labels = [b.text for row in users_screen.message.reply_markup.inline_keyboard
                  for b in row]
    assert "Add Balance" in add_labels, add_labels
    prompt = await clone_invoke("cl_addbal")
    assert "Add Balance" in prompt.message.text, prompt.message.text
    await clone_send_text(str(ADMIN_ID))
    sent_clone.clear()
    await clone_send_text("250")
    added_balance = round(float(app.cols["users"].find_one({"_id": ADMIN_ID})["balance"]), 2)
    assert added_balance == 250.0, added_balance
    assert any("Balance Added" in text for _c, text in sent_clone), sent_clone
    assert any("250" in text for _c, text in sent_clone), sent_clone
    print("CLONE ADD BALANCE OK", added_balance)

    # Two separate profit percentages: Server 1 and Server 2 never share one.
    clone_system_mod.update_clone_settings(app.cols["settings"], profit_s1=20,
                                          profit_s2=5)
    assert app.markup_s1() == 20.0, app.markup_s1()
    assert app.markup() == 5.0, app.markup()
    s1_priced = clone_s1_mod.stock_rows(store_db, app.markup_s1())
    assert s1_priced[0]["price"] == round(100.0 * 1.2, 2), s1_priced[0]
    s2_priced = clone_system_mod.country_rows(fake_countries["countries"], app.markup())
    assert s2_priced[0]["price"] == round(0.10 * 1.2 * 100 * 1.05, 2), s2_priced[0]
    import clone_ui as clone_ui_mod
    pricing_labels = [b.text for row in
                      clone_ui_mod.admin_section_markup(
                          "pricing", app.settings()).inline_keyboard for b in row]
    assert any("Server 1 Profit" in text for text in pricing_labels), pricing_labels
    assert any("Server 2 Profit" in text for text in pricing_labels), pricing_labels
    pricing_text = clone_ui_mod.admin_section_text("pricing",
                                                               app.settings(), {})
    assert "20%" in pricing_text and "5%" in pricing_text, pricing_text
    clone_system_mod.update_clone_settings(app.cols["settings"], profit_s1=10,
                                          profit_s2=10)
    print("CLONE SEPARATE PROFIT OK", "S1 20% · S2 5%")

    # Country page: 20 items in 2 columns (10 left, 10 right).
    many = [{"code": f"C{i:02d}", "name": f"Country {i}", "qty": 9,
             "price": 10.0 + i} for i in range(45)]
    grid = clone_system_mod.countries_markup(many, 0, {"currency": "INR"})
    country_rows_kb = [row for row in grid.inline_keyboard
                       if all(str(b.callback_data or "").startswith("cl_c:")
                              for b in row)]
    assert len(country_rows_kb) == 10, len(country_rows_kb)
    assert all(len(row) == 2 for row in country_rows_kb), country_rows_kb
    assert country_rows_kb[0][0].callback_data == "cl_c:C00", country_rows_kb[0]
    assert country_rows_kb[0][1].callback_data == "cl_c:C10", country_rows_kb[0]
    s1_grid = clone_ui_mod.countries_markup(many, 0, {"currency": "INR"},
                                                         server=1)
    s1_pairs = [row for row in s1_grid.inline_keyboard
                if all(str(b.callback_data or "").startswith("cl_s1c:") for b in row)]
    assert len(s1_pairs) == 10 and all(len(r) == 2 for r in s1_pairs), s1_pairs
    print("CLONE COUNTRY GRID OK", len(country_rows_kb), "rows x 2")

    # QR upload buttons: cl_payf opens the field, a photo is stored, and the
    # buyer's FamPay screen sends that QR image.
    qr_screen = await clone_invoke("cl_adm:pay:fampay")
    qr_buttons = [b.callback_data for row in qr_screen.message.reply_markup.inline_keyboard
                  for b in row]
    assert "cl_payf:fampay_qr_file_id" in qr_buttons, qr_buttons
    field_prompt = await clone_invoke("cl_payf:fampay_qr_file_id")
    assert "QR" in field_prompt.message.text, field_prompt.message.text

    async def clone_send_photo(file_id, user_id=ADMIN_ID):
        msg = FakeMessage(chat_id=user_id, user_id=user_id, text="")
        msg.photo = [types.SimpleNamespace(file_id=file_id)]
        key = StorageKey(bot_id=7, chat_id=user_id, user_id=user_id)
        state = FSMContext(storage=app.dp.storage, key=key)
        raw_state = await app.dp.storage.get_state(key)
        for handler in app.dp.message.handlers:
            matched = True
            for flt in handler.filters:
                try:
                    if not await flt.call(msg, raw_state=raw_state):
                        matched = False
                        break
                except TypeError:
                    try:
                        if not await flt.call(msg):
                            matched = False
                            break
                    except Exception:
                        matched = False
                        break
                except Exception:
                    matched = False
                    break
            if matched:
                kwargs = {"state": state} if "state" in handler.params else {}
                await handler.call(msg, **kwargs)
                return msg
        raise AssertionError("clone: no message handler for a photo")

    await clone_send_photo("AgACAgUAAxkBAAIBY2NqrQR")
    saved_cfg = clone_system_mod.clone_settings(app.cols["settings"])
    assert saved_cfg.get("fampay_qr_file_id") == "AgACAgUAAxkBAAIBY2NqrQR", saved_cfg
    sent_photos = []

    async def _record_photo(chat_id, file_id, **kwargs):
        sent_photos.append((chat_id, file_id))
        return types.SimpleNamespace(message_id=2)

    app.bot.send_photo = _record_photo
    await clone_invoke("cl_recharge")
    await clone_invoke("cl_pay:fampay")
    assert sent_photos and sent_photos[-1][1] == "AgACAgUAAxkBAAIBY2NqrQR", sent_photos
    print("CLONE QR UPLOAD OK", sent_photos[-1][1])

    # Language never leaks: a Russian buyer sees Russian on every screen.
    app.cols["users"].update_one({"_id": ADMIN_ID}, {"$set": {"language": "ru"}})
    ru_checks = []
    for callback in ("cl_home", "cl_account", "cl_more", "cl_settings", "cl_support",
                     "cl_history", "cl_balance", "cl_refer"):
        view = await clone_invoke(callback)
        ru_checks.append((callback, view.message.text))
    for callback, text in ru_checks:
        assert any("\u0400" <= ch <= "\u04FF" for ch in text), (callback, text)
        for english in ("Balance:", "My Account", "Settings", "History", "Refer &"):
            assert english not in text, (callback, english, text)
    ru_buy = await clone_invoke("cl_buy")
    assert "\u0412\u044b\u0431\u0435\u0440\u0438\u0442\u0435" in ru_buy.message.text, \
        ru_buy.message.text
    ru_labels = [b.text for row in ru_buy.message.reply_markup.inline_keyboard for b in row]
    assert "\u0421\u0435\u0440\u0432\u0435\u0440 1 (\u041e\u0441\u043d\u043e\u0432\u043d\u043e\u0439)" in ru_labels, \
        ru_labels
    app.cols["users"].update_one({"_id": ADMIN_ID}, {"$set": {"language": "en"}})
    print("CLONE I18N NO LEAK OK", [c for c, _t in ru_checks])


    # Each clone keeps its own data: another owner must not see slot 1's users.
    other = clone_system_mod.clone_collections(bot_module.db, 2, 88)
    assert other["users"].find_one({"_id": ADMIN_ID}) is None, "clone data leaked between owners"
    owner_cols = clone_system_mod.owner_collections(bot_module.db, ADMIN_ID)
    assert owner_cols["users"].find_one({"_id": ADMIN_ID}), "owner data missing"
    print("CLONE DATA ISOLATION OK")

    # A clone with no key of its own can never buy (no store-key fallback).
    saved_api = clone_app_mod.api_countries

    def _no_key(base, key, markup=0):
        if not key:
            raise clone_system_mod.ApiError("The stock API key is not set")
        return rows

    clone_app_mod.api_countries = _no_key
    clone_system_mod.clone_settings(app.cols["settings"])
    bot_module.settings_col.find_one({"_id": "clone_bots"})   # make sure config exists
    assert not app.has_api_key(), app.api_key()
    sent_clone.clear()
    busy = await clone_invoke("cl_srv:2")
    busy_text = busy.message.text or ""
    assert "Service Busy" in busy_text, busy_text
    assert "contact the admin" in busy_text, busy_text
    assert "API key" not in busy_text, busy_text
    assert any("API" in text for _c, text in sent_clone), sent_clone   # owner alerted
    clone_app_mod.api_countries = saved_api
    print("CLONE NO KEY -> SERVICE BUSY OK")

    # Stop keeps the token, disconnect removes it — the owner's data survives.
    balance_before = float(owner_cols["users"].find_one({"_id": ADMIN_ID})["balance"])
    stopped = await clone_invoke("cl_admin")      # clone panel still opens
    assert "Admin Control Panel" in stopped.message.text, stopped.message.text
    token_before = clone_system_mod.slot_config(bot_module.settings_col, 1)["token"]
    clone_system_mod.save_slot(bot_module.settings_col, 1, enabled=False)   # Stop
    assert clone_system_mod.slot_config(bot_module.settings_col, 1)["token"] == token_before
    clone_system_mod.disconnect_slot(bot_module.settings_col, 1)
    disconnected = clone_system_mod.slot_config(bot_module.settings_col, 1)
    assert disconnected["token"] == "", disconnected
    after = clone_system_mod.clone_collections(bot_module.db, 1, ADMIN_ID)
    assert float(after["users"].find_one({"_id": ADMIN_ID})["balance"]) == balance_before
    assert clone_system_mod.clone_settings(after["settings"])["bot_name"] == "Sonu Store"
    # ... and a brand-new bot for the same owner starts with the same data
    clone_system_mod.create_clone(bot_module.settings_col, ADMIN_ID,
                                  "555666777:" + "D" * 35, username="sonu_store_v2")
    again = clone_system_mod.clone_collections(bot_module.db, 1, ADMIN_ID)
    assert again["users"].find_one({"_id": ADMIN_ID})["balance"] == balance_before
    assert clone_system_mod.clone_stats(bot_module.db, 1, ADMIN_ID)["users"] >= 1
    print("CLONE STOP/DISCONNECT DATA OK", balance_before)

    # 13. Server 2: an OTP must always produce a sales-channel + admin log.
    #     (This used to die on an undefined `inr_price`, so nothing was sent.)
    sent = []

    async def _capture_send(chat_id, text, **kwargs):
        sent.append((chat_id, text))
        return types.SimpleNamespace(message_id=1)

    original_send = bot_module.bot.send_message
    bot_module.bot.send_message = _capture_send
    try:
        # A purchased S2 order, as stored by srv2_buy_number.
        bot_module.orders_col.insert_one({
            "_id": "s2-order-1", "user_id": ADMIN_ID, "country": "India",
            "number": "919876543210", "price": 43.23, "server": 2,
            "status": "purchased", "hash": "abc123", "api": "tgpva",
            "country_code": "22",
        })
        order = bot_module.orders_col.find_one({"_id": "s2-order-1"})
        ok = await bot_module.s2_send_purchase_log(
            ADMIN_ID, "919876543210", "123456", "none",
            order_doc=order, user=types.SimpleNamespace(id=ADMIN_ID, username="buyer",
                                                        full_name="Buyer"),
        )
        assert ok, "purchase log reported failure"
        channels = [chat for chat, _text in sent]
        assert bot_module.SALES in channels, channels
        assert bot_module.ADMINLOG in channels, channels
        public_text = next(t for c, t in sent if c == bot_module.SALES)
        admin_text = next(t for c, t in sent if c == bot_module.ADMINLOG)
        assert "New Number Purchase Successful" in public_text
        assert "+91987654****10" in public_text, public_text
        assert "43.23" in public_text, public_text
        assert "@buyer" in admin_text and str(ADMIN_ID) in admin_text, admin_text
        print("S2 PURCHASE LOG OK", channels)

        # A re-requested code: admin log again, public channel not repeated.
        sent.clear()
        order = bot_module.orders_col.find_one({"_id": "s2-order-1"})
        await bot_module.s2_send_purchase_log(
            ADMIN_ID, "919876543210", "999888", "none", order_doc=order, repeat=True,
        )
        assert [c for c, _t in sent] == [bot_module.ADMINLOG], sent
        assert "Code Received Again" in sent[0][1], sent[0][1]
        print("S2 REPEAT LOG OK")

        # The API debug log names who triggered the request.
        sent.clear()
        await bot_module.log_api_response(
            "TGPVA", "getCode (OTP)", "https://x/api?apiKey=SECRET&number=1",
            '{"ok":true}', user=types.SimpleNamespace(id=ADMIN_ID, username="buyer",
                                                      full_name="Buyer"),
            note="number=+919876543210",
        )
        assert len(sent) == 1, sent
        debug = sent[0][1]
        assert "API DEBUG LOG" in debug
        assert "@buyer" in debug and str(ADMIN_ID) in debug, debug
        assert "SECRET" not in debug, debug
        print("S2 API DEBUG USER OK")

        # 14. Real handler path: tap "Get Code" → OTP received → logs sent.
        async def _fake_request_code(number, order_hash, api, user=None):
            seen_user[0] = user
            return "445566", "none"

        seen_user = [None]
        # Fresh purchase: the order has not been announced in the sales channel yet.
        bot_module.orders_col.update_one(
            {"_id": "s2-order-1"}, {"$set": {"public_logged": False, "status": "purchased"}}
        )
        original_request = bot_module.s2_request_code
        bot_module.s2_request_code = _fake_request_code
        try:
            sent.clear()
            call = await invoke_callback("srv2_otp:919876543210:abc123", user_id=ADMIN_ID)
            assert call.message.edits, "OTP screen not edited"
            assert "445566" in call.message.text, call.message.text
            channels = [c for c, _t in sent]
            assert bot_module.SALES in channels, channels
            assert bot_module.ADMINLOG in channels, channels
            assert seen_user[0] is not None and seen_user[0].id == ADMIN_ID
            # Buy Again lives on the OTP screen, never on the success screen.
            otp_buttons = [b.callback_data for row in call.message.reply_markup.inline_keyboard
                           for b in row if getattr(b, "callback_data", None)]
            assert any(str(cb).startswith("s2_again:") for cb in otp_buttons), otp_buttons
            print("S2 OTP HANDLER LOG OK", channels)
            print("S2 BUY AGAIN ON OTP OK", otp_buttons)

            # 15. History path: s2_code must log too (it never did before).
            sent.clear()
            await invoke_callback("s2_code:s2-order-1", user_id=ADMIN_ID)
            channels = [c for c, _t in sent]
            assert bot_module.ADMINLOG in channels, channels
            assert bot_module.SALES not in channels, channels   # already posted once
            print("S2 HISTORY LOG OK")
        finally:
            bot_module.s2_request_code = original_request
    finally:
        bot_module.bot.send_message = original_send

    # 17. One "Accept & Buy" tap can only ever create one order.  Two updates
    #     for a double tap used to buy two numbers (real money, no log).
    bought = []
    started, release = asyncio.Event(), asyncio.Event()

    async def _slow_impl(cq, code, usd_price):
        bought.append(code)
        started.set()
        await release.wait()
        return True

    original_impl = bot_module._s2_buy_number_impl
    bot_module._s2_buy_number_impl = _slow_impl
    bot_module._s2_buy_inflight.clear()
    bot_module._s2_buy_last_success.clear()
    try:
        first = asyncio.create_task(invoke_callback("srv2_buy:22:0.5000", user_id=ADMIN_ID))
        await started.wait()
        while not bought:
            await asyncio.sleep(0)
        second = await invoke_callback("srv2_buy:22:0.5000", user_id=ADMIN_ID)
        assert len(bought) == 1, bought
        assert second.toasts and "processing" in second.toasts[0][0].lower(), second.toasts
        release.set()
        await first
        assert len(bought) == 1, bought

        # A stale "did it work?" tap on the same country is swallowed too.
        stale = await invoke_callback("srv2_buy:22:0.5000", user_id=ADMIN_ID)
        assert len(bought) == 1, bought
        assert stale.toasts and "just bought" in stale.toasts[0][0].lower(), stale.toasts

        # Another user is never blocked by this purchase.
        other = await invoke_callback("srv2_buy:22:0.5000", user_id=ADMIN_ID + 1)
        assert len(bought) == 2, bought
        assert other
        print("S2 BUY GUARD OK", bought)
    finally:
        bot_module._s2_buy_number_impl = original_impl
        bot_module._s2_buy_inflight.clear()
        bot_module._s2_buy_last_success.clear()
        release.set()

    # 12. More → 🔐 Read & Generate Session opens both tools.
    more = await invoke_callback("more_menu")
    more_rows = [b.callback_data for row in more.message.reply_markup.inline_keyboard
                 for b in row]
    assert "sess_menu" in more_rows, more_rows
    assert any("Read & Generate Session" in b.text
               for row in more.message.reply_markup.inline_keyboard for b in row)
    # The session button is the row directly under Redeem and it is full width.
    rows = more.message.reply_markup.inline_keyboard
    redeem_index = next(i for i, row in enumerate(rows)
                        if any(b.callback_data == "redeem" for b in row))
    session_row = rows[redeem_index + 1]
    assert len(session_row) == 1, [b.text for b in session_row]
    assert session_row[0].callback_data == "sess_menu", session_row[0].callback_data
    print("SESSION MENU ROW OK (below Redeem, full width)")

    session_menu = await invoke_callback("sess_menu")
    assert "Read" in session_menu.message.text and "Generate" in session_menu.message.text
    session_callbacks = [b.callback_data
                         for row in session_menu.message.reply_markup.inline_keyboard
                         for b in row]
    assert "sess_read" in session_callbacks and "sess_gen" in session_callbacks
    print("SESSION MENU OK")

    read_prompt = await invoke_callback("sess_read")
    assert ".session" in read_prompt.message.text and ".zip" in read_prompt.message.text
    assert read_prompt.message.reply_markup is not None
    print("SESSION READ PROMPT OK")

    # The generate screen needs Telegram credentials; without them it refuses
    # cleanly (no crash, no provider name) instead of starting a login.
    saved_id, saved_hash = os.environ.get("API_ID"), os.environ.get("API_HASH")
    os.environ.pop("API_ID", None)
    os.environ.pop("API_HASH", None)
    try:
        busy = await invoke_callback("sess_gen")
        assert busy.toasts and busy.toasts[0][1] is True, busy.toasts
        assert "otp" not in (busy.toasts[0][0] or "").lower()
    finally:
        if saved_id is not None:
            os.environ["API_ID"] = saved_id
        if saved_hash is not None:
            os.environ["API_HASH"] = saved_hash

    # The "OTP" word never reaches a session screen.
    for screen in (session_menu.message.text, read_prompt.message.text):
        assert "otp" not in screen.lower(), screen
    print("SESSION GENERATE GUARD OK")

    print("PANEL OK")


if __name__ == "__main__":
    asyncio.run(main())
