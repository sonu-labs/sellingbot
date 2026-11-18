"""Read & Generate Session: helpers, translations, handlers and real sessions.

The feature lives in ``session_tools`` and is reachable from the main bot's
``➕ More`` menu. These tests never touch the network: Telegram is replaced by a
small fake client, and the generated ``.session`` file is verified with a real
Telethon ``SQLiteSession`` round-trip.
"""

import os
import pathlib
import re
import sys
import tempfile
import unittest
import zipfile
from datetime import datetime, timezone

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))

import session_tools as st  # noqa: E402
import i18n  # noqa: E402
import rich_messages as rm  # noqa: E402

ROOT = pathlib.Path(__file__).resolve().parent.parent
LANGS = ("en", "ru", "ar", "zh", "id")


def source(name: str) -> str:
    return (ROOT / name).read_text(encoding="utf-8")


class CodeReadingTests(unittest.TestCase):
    def test_login_code_is_found(self):
        self.assertEqual(st.find_code("Your login code: 12345"), "12345")
        self.assertEqual(st.find_code("Login code 987654. Do not share."), "987654")

    def test_messages_without_a_code_are_ignored(self):
        self.assertEqual(st.find_code(""), "")
        self.assertEqual(st.find_code("1234 only four digits"), "")
        self.assertEqual(st.find_code("1234567 too long"), "")

    def test_service_chat_is_telegrams_own_service_chat(self):
        self.assertEqual(st.service_chat_id(), 777000)

    def test_string_session_detection(self):
        self.assertTrue(st.looks_like_string_session("A" * 120))
        self.assertTrue(st.looks_like_string_session("1BVtsOK" + "aB3-_/=" * 30))
        self.assertFalse(st.looks_like_string_session("short"))
        self.assertFalse(st.looks_like_string_session("two words " * 30))

    def test_phone_normalisation(self):
        self.assertEqual(st.normalize_phone("+91 98765 43210"), "+919876543210")
        self.assertEqual(st.normalize_phone("919876543210"), "+919876543210")
        self.assertEqual(st.normalize_phone("  +7 (999) 123-45-67 "), "+79991234567")
        self.assertEqual(st.normalize_phone("hello"), "")
        self.assertEqual(st.normalize_phone(""), "")

    def test_phone_is_masked_in_the_chat(self):
        masked = st.mask_phone("+919876543210")
        self.assertTrue(masked.startswith("+91"))
        self.assertTrue(masked.endswith("10"))
        self.assertNotIn("987654", masked)
        self.assertEqual(st.mask_phone(""), "••••••")

    def test_session_preview_never_shows_the_whole_string(self):
        secret = "1BVtsOK" + "z" * 200
        preview = st.mask_session(secret)
        self.assertNotIn(secret, preview)
        self.assertIn("…", preview)


class UploadParsingTests(unittest.TestCase):
    def test_session_file_is_found_inside_a_zip(self):
        with tempfile.TemporaryDirectory() as tmp:
            archive = pathlib.Path(tmp) / "bundle.zip"
            with zipfile.ZipFile(archive, "w") as zf:
                zf.writestr("nested/account.session", b"sqlite-bytes")
                zf.writestr("readme.txt", b"nothing here")
            found = st.safe_extract(archive, pathlib.Path(tmp) / "out")
            self.assertEqual(len(found), 2)                     # paths are flattened
            session_file = st.find_session_file(found)
            self.assertIsNotNone(session_file)
            self.assertEqual(session_file.name, "account.session")
            self.assertEqual(session_file.read_bytes(), b"sqlite-bytes")

    def test_zip_slip_entries_never_escape_the_target_folder(self):
        with tempfile.TemporaryDirectory() as tmp:
            archive = pathlib.Path(tmp) / "evil.zip"
            with zipfile.ZipFile(archive, "w") as zf:
                zf.writestr("../../escaped.session", b"x")
                zf.writestr("safe.session", b"y")
            out = pathlib.Path(tmp) / "out"
            found = st.safe_extract(archive, out)
            self.assertEqual([p.name for p in found], ["escaped.session", "safe.session"])
            for path in found:
                self.assertEqual(path.resolve().parent, out.resolve())
            self.assertFalse((pathlib.Path(tmp).parent / "escaped.session").exists())

    def test_string_session_is_read_from_a_text_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = pathlib.Path(tmp) / "session.txt"
            path.write_text('1BVtsOK\n  ' + "q" * 200 + "\n", encoding="utf-8")
            self.assertEqual(st.read_text_session(path), "q" * 200)
            path.write_text("no session here", encoding="utf-8")
            self.assertEqual(st.read_text_session(path), "")

    def test_zip_is_built_from_the_given_files(self):
        with tempfile.TemporaryDirectory() as tmp:
            txt = pathlib.Path(tmp) / "session.txt"
            txt.write_text("string", encoding="utf-8")
            sess = pathlib.Path(tmp) / "account.session"
            sess.write_bytes(b"sqlite")
            archive = st.build_zip([txt, sess], pathlib.Path(tmp) / "out.zip")
            with zipfile.ZipFile(archive) as zf:
                self.assertEqual(sorted(zf.namelist()), ["account.session", "session.txt"])


def _FakeStringSession(value=""):
    return value


class _FakeMessage:
    def __init__(self, text, date=None):
        self.message = text
        self.date = date


class _FakeClient:
    """Minimal Telethon client: only what ``read_code`` uses."""

    def __init__(self, *args, **kwargs):
        self.args = args
        self.connected = False
        self.authorized = True
        self.messages = []
        self.disconnected = False

    async def connect(self):
        self.connected = True
        return True

    async def is_user_authorized(self):
        return self.authorized

    async def iter_messages(self, entity, limit=15):
        assert entity == 777000
        for message in self.messages[:limit]:
            yield message

    async def disconnect(self):
        self.disconnected = True


class ReadCodeTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self._real = st._telethon
        self.clients = []

        def factory():
            def make(*args, **kwargs):
                client = _FakeClient(*args, **kwargs)
                self.clients.append(client)
                return client

            return make, _FakeStringSession, None

        st._telethon = factory

    def tearDown(self):
        st._telethon = self._real

    async def test_client_is_connected_and_closed_again(self):
        result = await st.read_code("1BVtsOK" + "x" * 200, api_id=1, api_hash="h")
        self.assertEqual(result["code"], "")
        self.assertEqual(result["error"], "no_code")
        client = self.clients[0]
        self.assertTrue(client.connected)
        self.assertTrue(client.disconnected)

    async def test_unauthorized_session_is_reported(self):
        st._telethon = lambda: (
            lambda *a, **k: self._unauth(), _FakeStringSession, None)
        result = await st.read_code("1BVtsOK" + "x" * 200, api_id=1, api_hash="h")
        self.assertEqual(result["error"], "unauthorized")
        self.assertEqual(result["code"], "")

    def _unauth(self):
        client = _FakeClient()
        client.authorized = False
        self.clients.append(client)
        return client

    async def test_code_message_is_picked_up(self):
        def factory():
            def make(*args, **kwargs):
                client = _FakeClient(*args, **kwargs)
                client.messages = [
                    _FakeMessage("Your login code: 24680"),
                    _FakeMessage("Welcome to Telegram"),
                ]
                self.clients.append(client)
                return client

            return make, _FakeStringSession, None

        st._telethon = factory
        result = await st.read_code("1BVtsOK" + "x" * 200, api_id=1, api_hash="h")
        self.assertEqual(result["code"], "24680")
        self.assertEqual(result["error"], "")

    async def test_empty_service_chat_is_reported(self):
        result = await st.read_code("1BVtsOK" + "x" * 200, api_id=1, api_hash="h")
        self.assertEqual(result["error"], "no_code")

    def test_reason_keys_exist_in_every_language(self):
        for reason in ("unauthorized", "no_code", "timeout", "boom"):
            key = st.describe_error(reason)
            for lang in LANGS:
                self.assertIn(i18n.tr({"language": lang}, key), i18n.SESSION_TEXT[lang].values())


class RealSessionFileTests(unittest.TestCase):
    """A generated ``.session`` must be readable by Telethon again."""

    def setUp(self):
        from telethon.crypto import AuthKey
        from telethon.sessions import MemorySession

        self.mem = MemorySession()
        self.mem.set_dc(2, "149.154.167.51", 443)
        self.mem.auth_key = AuthKey(bytes(range(256)))

    def test_sqlite_session_round_trip(self):
        from telethon.sessions import SQLiteSession

        class _Client:
            session = self.mem

        with tempfile.TemporaryDirectory() as tmp:
            path = st.write_sqlite_session(_Client(), pathlib.Path(tmp) / "acc")
            self.assertEqual(path.name, "acc.session")
            self.assertTrue(path.exists())
            self.assertGreater(path.stat().st_size, 0)
            reopened = SQLiteSession(str(path)[: -len(".session")])
            try:
                self.assertEqual(reopened.dc_id, 2)
                self.assertEqual(reopened.server_address, "149.154.167.51")
                self.assertEqual(reopened.port, 443)
                self.assertEqual(reopened.auth_key, self.mem.auth_key)
            finally:
                reopened.close()

    def test_string_session_matches_the_account(self):
        from telethon.sessions import StringSession

        class _Client:
            session = self.mem

        string = st.session_string(_Client())
        self.assertTrue(st.looks_like_string_session(string))
        restored = StringSession(string)
        try:
            self.assertEqual(restored.auth_key, self.mem.auth_key)
            self.assertEqual(restored.dc_id, 2)
        finally:
            restored.close()


class TranslationTests(unittest.TestCase):
    def test_every_language_has_every_session_key(self):
        english = set(i18n.SESSION_TEXT["en"])
        for lang in LANGS:
            self.assertEqual(set(i18n.SESSION_TEXT[lang]), english, lang)

    def test_no_translation_calls_it_otp(self):
        for lang in LANGS:
            for key, value in i18n.SESSION_TEXT[lang].items():
                self.assertIsNone(re.search(r"\botp\b", value, re.I), (lang, key))

    def test_blockquote_tags_are_balanced(self):
        for lang in LANGS:
            for key, value in i18n.SESSION_TEXT[lang].items():
                self.assertEqual(value.count("<blockquote>"), value.count("</blockquote>"),
                                 (lang, key))

    def test_session_text_is_registered_in_the_translation_table(self):
        for lang in LANGS:
            for key, value in i18n.SESSION_TEXT[lang].items():
                self.assertEqual(i18n.TEXT[lang][key], value)

    def test_tr_returns_the_users_language(self):
        self.assertEqual(i18n.tr({"language": "id"}, "sess_menu_btn"),
                         i18n.SESSION_TEXT["id"]["sess_menu_btn"])
        self.assertEqual(i18n.tr({}, "sess_menu_btn"), "Read & Generate Session")
        self.assertEqual(i18n.tr({"language": "xx"}, "sess_menu_btn"),
                         "Read & Generate Session")


class ScreenTests(unittest.TestCase):
    def test_menu_lists_both_tools_and_a_way_back(self):
        markup = st.menu_markup({"language": "en"})
        labels = [b.text for row in markup.inline_keyboard for b in row]
        callbacks = [b.callback_data for row in markup.inline_keyboard for b in row]
        self.assertEqual(len(labels), 3)
        self.assertIn(st.CALLBACK_READ, callbacks)
        self.assertIn(st.CALLBACK_GENERATE, callbacks)
        self.assertIn("more_menu", callbacks)

    def test_menu_text_has_one_heading(self):
        for lang in LANGS:
            text = st.menu_text({"language": lang})
            self.assertEqual(text.count("<h2>"), 1, lang)
            self.assertIn("</blockquote>", text)

    def test_code_screen_shows_the_code_and_a_copy_button(self):
        text = st.code_text({"language": "en"}, "13579", None)
        self.assertIn("13579", text)
        markup = st.code_markup({"language": "en"}, "13579")
        copy_buttons = [b for row in markup.inline_keyboard for b in row if b.copy_text]
        self.assertEqual(len(copy_buttons), 1)
        self.assertEqual(copy_buttons[0].copy_text.text, "13579")
        again = [b for row in markup.inline_keyboard for b in row
                 if b.callback_data == st.CALLBACK_AGAIN]
        self.assertEqual(len(again), 1)

    def test_no_code_screen_explains_what_to_do(self):
        for lang in LANGS:
            text = st.no_code_text({"language": lang}, "sess_reason_empty")
            self.assertIn(st._t({"language": lang}, "sess_reason_empty"), text)
            self.assertEqual(text.count("<h2>"), 1)

    def test_generate_screen_masks_the_number(self):
        text = st.code_prompt_text({"language": "en"}, "+919876543210")
        self.assertNotIn("987654", text)
        self.assertIn("+91", text)

    def test_done_screen_lists_the_three_deliverables(self):
        me = type("Me", (), {"first_name": "Ravi", "last_name": "K", "username": "ravi"})()
        text = st.done_text({"language": "en"}, "+919876543210", me)
        for needle in ("session.txt", ".session", ".zip", "@ravi", "Ravi K"):
            self.assertIn(needle, text)

    def test_generated_string_message_is_copyable(self):
        string = "1BVtsOK" + "a" * 120
        text = st.string_text({"language": "en"}, string)
        self.assertIn(string, text)


class WiringTests(unittest.TestCase):
    def test_more_menu_has_the_session_row(self):
        text = source("bot.py")
        self.assertIn('callback_data="sess_menu"', text)
        self.assertIn("tr(user, 'sess_menu_btn')", text)

    def test_handlers_are_registered_in_the_bot(self):
        text = source("bot.py")
        self.assertIn("import session_tools", text)
        self.assertIn("session_tools.register_session_handlers(dp, bot=bot", text)

    def test_every_callback_is_handled_once(self):
        text = source("session_tools.py")
        for constant in ("CALLBACK_MENU", "CALLBACK_READ", "CALLBACK_GENERATE",
                         "CALLBACK_AGAIN", "CALLBACK_CANCEL"):
            value = getattr(st, constant)
            self.assertEqual(text.count(f'F.data == {constant}'), 1, constant)
            self.assertIn(value, ("sess_menu", "sess_read", "sess_gen",
                                  "sess_again", "sess_cancel"))

    def test_sensitive_messages_are_deleted(self):
        text = source("session_tools.py")
        self.assertIn("await _delete_message(message)", text)
        self.assertIn("StateFilter(SessionStates.code)", text)
        self.assertIn("StateFilter(SessionStates.password)", text)

    def test_temp_files_are_always_cleaned(self):
        text = source("session_tools.py")
        self.assertEqual(text.count("_cleanup_dir(workdir)"), 5)
        self.assertNotIn("sesscache", text)

    def test_sessions_are_never_logged(self):
        text = source("session_tools.py")
        for leaked in ("logger.info(string", "logger.warning(string",
                       "print(string", "print(password", "logger.info(password"):
            self.assertNotIn(leaked, text)


class NumberEmojiTests(unittest.TestCase):
    """Round 20: the owner supplied fresh Premium IDs for 1–9."""

    NEW_IDS = {
        "1️⃣": "5269461544005038617",
        "2️⃣": "5271621878195187373",
        "3️⃣": "5271621775115972957",
        "4️⃣": "5271781535014481702",
        "5️⃣": "5271996936214311716",
        "6️⃣": "5271488369136792126",
        "7️⃣": "5269308471370610947",
        "9️⃣": "5271632813181925412",
    }

    def test_new_ids_are_registered_in_both_keycap_spellings(self):
        for emoji, emoji_id in self.NEW_IDS.items():
            self.assertEqual(rm.EMOJI_IDS[emoji], emoji_id, emoji)
            bare = emoji.replace("\ufe0f", "")
            self.assertEqual(rm.EMOJI_IDS[bare], emoji_id, bare)

    def test_eight_and_zero_keep_the_pack_ids(self):
        self.assertEqual(rm.EMOJI_IDS["8️⃣"], "5316573804779026723")
        self.assertEqual(rm.EMOJI_IDS["0️⃣"], "5316583502815181482")
        self.assertNotIn("8️⃣", rm.NUMBER_EMOJI_IDS)

    def test_numbers_render_as_premium_emoji(self):
        for emoji, emoji_id in self.NEW_IDS.items():
            html = rm.to_rich_html(f"{emoji} Page 1")
            self.assertIn(f'emoji-id="{emoji_id}"', html, emoji)
            self.assertIn(emoji, html)




# ==========================================================================
#  whole-flow tests: a fresh dispatcher + a fake Telegram client
# ==========================================================================
from types import SimpleNamespace  # noqa: E402

from aiogram import Dispatcher  # noqa: E402
from aiogram.fsm.context import FSMContext  # noqa: E402
from aiogram.fsm.storage.base import StorageKey  # noqa: E402
from aiogram.fsm.storage.memory import MemoryStorage  # noqa: E402

BUYER_ID = 555
FAKE_STRING = "1BVtsOK" + "Z" * 200


class _FakeBot:
    """Only what the session flow asks from a Bot: file download."""

    def __init__(self):
        self.sent = []

    async def download(self, file, destination):
        pathlib.Path(destination).write_bytes(file._payload)
        return destination


class _Doc:
    def __init__(self, name, payload):
        self.file_name = name
        self.file_size = len(payload)
        self._payload = payload


class _Msg:
    def __init__(self, text="", document=None, user_id=BUYER_ID):
        self.text = text
        self.document = document
        self.from_user = SimpleNamespace(id=user_id, username="buyer",
                                               first_name="Buyer", last_name="")
        self.chat = SimpleNamespace(id=user_id)
        self.replies = []
        self.documents = []
        self.deleted = False

    async def answer(self, text, parse_mode=None, reply_markup=None, **kwargs):
        self.replies.append((text, reply_markup))
        return self

    async def answer_document(self, document, caption=None, parse_mode=None, **kwargs):
        self.documents.append((document, caption))
        return self

    async def edit_text(self, text, parse_mode=None, reply_markup=None, **kwargs):
        self.replies.append((text, reply_markup))
        return self

    async def delete(self):
        self.deleted = True


class _FlowUsers:
    def find_one(self, *args, **kwargs):
        return {"_id": BUYER_ID, "language": "en"}


class _FlowClient:
    """A logged-out-then-logged-in account without touching the network."""

    instances = []
    needs_password = True

    def __init__(self, *args, **kwargs):
        self.args = args
        self.messages = ["Your login code: 44556"]
        self.me = SimpleNamespace(first_name="Ravi", last_name="K",
                                        username="ravi")
        self.session = SimpleNamespace(dc_id=2, server_address="1.2.3.4",
                                             port=443, auth_key=b"key")
        self.disconnected = False
        _FlowClient.instances.append(self)

    async def connect(self):
        return True

    async def is_user_authorized(self):
        return True

    async def iter_messages(self, entity, limit=15):
        for text in self.messages[:limit]:
            yield SimpleNamespace(message=text, date=None)

    async def send_code_request(self, phone):
        self.phone = phone
        return SimpleNamespace(phone_code_hash="hash123")

    async def sign_in(self, phone=None, code=None, phone_code_hash=None, password=None):
        from telethon.errors import SessionPasswordNeededError

        if code is not None:
            if self.needs_password:
                raise SessionPasswordNeededError(None)
            return self.me
        return self.me

    async def get_me(self):
        return self.me

    async def disconnect(self):
        self.disconnected = True


class _FakeSQLiteSession:
    def __init__(self, path=None, **kwargs):
        self.path = path

    def set_dc(self, dc_id, server_address, port):
        self.dc = (dc_id, server_address, port)

    def save(self):
        if self.path:
            pathlib.Path(self.path + ".session").write_bytes(b"sqlite-session")

    def close(self):
        pass


def _telethon_stub():
    class _String:
        def __init__(self, value=""):
            self.value = value

        @classmethod
        def save(cls, session):
            return FAKE_STRING

    return _FlowClient, _String, _FakeSQLiteSession


async def _raw_state(storage, key):
    return await storage.get_state(key)


async def _invoke(dp, name, message, state, storage, key):
    for handler in dp.message.handlers:
        if getattr(handler.callback, "__name__", "") != name:
            continue
        matched = True
        raw = await _raw_state(storage, key)
        for flt in handler.filters:
            try:
                ok = await flt.call(message, raw_state=raw)
            except TypeError:
                ok = await flt.call(message)
            if not ok:
                matched = False
                break
        if not matched:
            continue
        if "state" in handler.params:
            await handler.call(message, state=state)
        else:
            await handler.call(message)
        return message
    raise AssertionError(f"handler {name!r} did not run")


class GenerateFlowTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self._real = st._telethon
        st._telethon = _telethon_stub
        self._env = (os.environ.get("API_ID"), os.environ.get("API_HASH"))
        os.environ["API_ID"] = "12345"
        os.environ["API_HASH"] = "abcdef"
        _FlowClient.instances.clear()
        _FlowClient.needs_password = True
        self.storage = MemoryStorage()
        self.key = StorageKey(bot_id=7, chat_id=BUYER_ID, user_id=BUYER_ID)
        self.state = FSMContext(storage=self.storage, key=self.key)
        self.dp = Dispatcher(storage=self.storage)
        self.bot = _FakeBot()
        st.register_session_handlers(self.dp, bot=self.bot,
                                     users_col=_FlowUsers())

    async def asyncTearDown(self):
        st._telethon = self._real
        for name, value in zip(("API_ID", "API_HASH"), self._env):
            if value is None:
                os.environ.pop(name, None)
            else:
                os.environ[name] = value
        await self.state.clear()

    async def test_phone_code_password_returns_every_session_shape(self):
        await self.state.set_state(st.SessionStates.phone)
        phone_msg = _Msg("+91 98765 43210")
        await _invoke(self.dp, "on_phone", phone_msg, self.state, self.storage, self.key)
        self.assertEqual(await self.state.get_state(), st.SessionStates.code.state)
        prompt = phone_msg.replies[-1][0]
        self.assertIn("+91", prompt)
        self.assertNotIn("987654", prompt)

        code_msg = _Msg("44556")
        await _invoke(self.dp, "on_code", code_msg, self.state, self.storage, self.key)
        self.assertTrue(code_msg.deleted)                     # the code is not kept
        self.assertEqual(await self.state.get_state(), st.SessionStates.password.state)

        password_msg = _Msg("my-two-step-password")
        await _invoke(self.dp, "on_password", password_msg, self.state, self.storage, self.key)
        self.assertTrue(password_msg.deleted)                 # the password is not kept
        self.assertIsNone(await self.state.get_state())

        done = password_msg.replies[0][0]
        self.assertIn("Session Generated", done)
        self.assertIn("@ravi", done)
        self.assertIn(FAKE_STRING, password_msg.replies[1][0])
        self.assertEqual(len(password_msg.documents), 3)
        names = sorted(pathlib.Path(doc.path).name
                       for doc, _caption in password_msg.documents)
        self.assertEqual(names, sorted(["session.txt", "919876543210.session",
                                        "919876543210-session.zip"]))
        self.assertTrue(_FlowClient.instances[-1].disconnected)

    async def test_login_without_two_step_skips_the_password_screen(self):
        _FlowClient.needs_password = False
        await self.state.set_state(st.SessionStates.phone)
        await _invoke(self.dp, "on_phone", _Msg("+919876543210"), self.state,
                      self.storage, self.key)
        code_msg = _Msg("44556")
        await _invoke(self.dp, "on_code", code_msg, self.state, self.storage, self.key)
        self.assertIsNone(await self.state.get_state())
        self.assertIn("Session Generated", code_msg.replies[0][0])

    async def test_wrong_code_keeps_the_flow_open(self):
        client = _FlowClient()
        client.sign_in = self._invalid_code
        await self.state.set_state(st.SessionStates.phone)
        await _invoke(self.dp, "on_phone", _Msg("+919876543210"), self.state,
                      self.storage, self.key)
        # The flow uses the client created by on_phone; patch its sign_in too.
        _FlowClient.instances[-1].sign_in = self._invalid_code
        reply = _Msg("00000")
        await _invoke(self.dp, "on_code", reply, self.state, self.storage, self.key)
        self.assertIn("Wrong Code", reply.replies[-1][0])
        self.assertEqual(await self.state.get_state(), st.SessionStates.code.state)

    async def _invalid_code(self, phone=None, code=None, phone_code_hash=None,
                            password=None):
        from telethon.errors import PhoneCodeInvalidError

        raise PhoneCodeInvalidError(None)

    async def test_phone_without_country_code_is_refused(self):
        await self.state.set_state(st.SessionStates.phone)
        msg = _Msg("not a number")
        await _invoke(self.dp, "on_phone", msg, self.state, self.storage, self.key)
        self.assertIn("Wrong Number", msg.replies[-1][0])
        self.assertEqual(await self.state.get_state(), st.SessionStates.phone.state)
        self.assertEqual(_FlowClient.instances, [])       # no login was started


class ReadFlowTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self._real = st._telethon
        st._telethon = _telethon_stub
        self._env = (os.environ.get("API_ID"), os.environ.get("API_HASH"))
        os.environ["API_ID"] = "12345"
        os.environ["API_HASH"] = "abcdef"
        self.storage = MemoryStorage()
        self.key = StorageKey(bot_id=7, chat_id=BUYER_ID, user_id=BUYER_ID)
        self.state = FSMContext(storage=self.storage, key=self.key)
        self.dp = Dispatcher(storage=self.storage)
        st.register_session_handlers(self.dp, bot=_FakeBot(), users_col=_FlowUsers())

    async def asyncTearDown(self):
        st._telethon = self._real
        for name, value in zip(("API_ID", "API_HASH"), self._env):
            if value is None:
                os.environ.pop(name, None)
            else:
                os.environ[name] = value
        await self.state.clear()

    async def test_pasted_string_session_shows_the_code(self):
        await self.state.set_state(st.SessionStates.read_source)
        msg = _Msg(FAKE_STRING)
        await _invoke(self.dp, "on_read_text", msg, self.state, self.storage, self.key)
        text, markup = msg.replies[-1]
        self.assertIn("44556", text)
        copy_buttons = [b for row in markup.inline_keyboard for b in row if b.copy_text]
        self.assertEqual(copy_buttons[0].copy_text.text, "44556")

    async def test_zip_upload_with_a_session_file(self):
        await self.state.set_state(st.SessionStates.read_source)
        with tempfile.TemporaryDirectory() as tmp:
            archive = pathlib.Path(tmp) / "b.zip"
            with zipfile.ZipFile(archive, "w") as zf:
                zf.writestr("account.session", b"sqlite")
            msg = _Msg(document=_Doc("b.zip", archive.read_bytes()))
            await _invoke(self.dp, "on_read_document", msg, self.state,
                          self.storage, self.key)
        self.assertIn("44556", msg.replies[-1][0])

    async def test_txt_upload_with_a_string_session(self):
        await self.state.set_state(st.SessionStates.read_source)
        payload = ("1BVtsOK" + "Z" * 200).encode()
        msg = _Msg(document=_Doc("session.txt", payload))
        await _invoke(self.dp, "on_read_document", msg, self.state,
                      self.storage, self.key)
        self.assertIn("44556", msg.replies[-1][0])

    async def test_upload_without_a_session_is_refused(self):
        await self.state.set_state(st.SessionStates.read_source)
        msg = _Msg(document=_Doc("notes.txt", b"nothing useful here"))
        await _invoke(self.dp, "on_read_document", msg, self.state,
                      self.storage, self.key)
        self.assertIn("No Session In File", msg.replies[-1][0])

    async def test_too_big_upload_is_refused_before_downloading(self):
        await self.state.set_state(st.SessionStates.read_source)
        doc = _Doc("big.session", b"x")
        doc.file_size = st.MAX_UPLOAD_BYTES + 1
        msg = _Msg(document=doc)
        await _invoke(self.dp, "on_read_document", msg, self.state,
                      self.storage, self.key)
        self.assertIn("File Too Big", msg.replies[-1][0])

    async def test_session_without_a_code_says_so(self):
        await self.state.set_state(st.SessionStates.read_source)
        client_patch = st._telethon

        def stub():
            client, string, sqlite = client_patch()

            class _Quiet(client):
                def __init__(self, *a, **k):
                    super().__init__(*a, **k)
                    self.messages = ["Welcome to Telegram"]

            return _Quiet, string, sqlite

        st._telethon = stub
        msg = _Msg(FAKE_STRING)
        await _invoke(self.dp, "on_read_text", msg, self.state, self.storage, self.key)
        self.assertIn("No Code Yet", msg.replies[-1][0])




# ==========================================================================
#  Manage Devices: the user must see which device is logged in
# ==========================================================================
class _FakeAuth:
    def __init__(self, hash, device_model, platform, system, app, country,
                 ip="1.2.3.4", current=False, active=None, created=None):
        self.hash = hash
        self.device_model = device_model
        self.platform = platform
        self.system_version = system
        self.app_name = app
        self.country = country
        self.ip = ip
        self.current = current
        self.date_active = active or datetime(2026, 10, 30, 12, 0, tzinfo=timezone.utc)
        self.date_created = created or datetime(2026, 1, 5, 9, 0, tzinfo=timezone.utc)


class _DeviceClient:
    """Fake Telethon client that answers GetAuthorizationsRequest.

    The account state lives on the class, so a removed device stays removed when
    the flow reconnects for the refreshed screen (like the real Telegram does).
    """

    instances: list = []
    removed: list = []

    @classmethod
    def reset_account(cls):
        cls.instances = []
        cls.removed = []
        cls.authorizations = [
            _FakeAuth(111, "iPhone 14 Pro", "iOS", "iOS 17.5", "Telegram iOS",
                      "India", current=True),
            _FakeAuth(222, "Samsung Galaxy S23", "Android", "Android 14",
                      "Telegram", "India"),
            _FakeAuth(333, "Desktop", "Windows", "Windows 11", "Telegram Desktop",
                      "United Arab Emirates"),
        ]

    def __init__(self, *args, **kwargs):
        if not hasattr(_DeviceClient, "authorizations"):
            _DeviceClient.reset_account()
        self.authorizations = _DeviceClient.authorizations
        self.me = SimpleNamespace(id=777, first_name="Ravi", last_name="K",
                                  username="ravi", phone="919876543210")
        self.disconnected = False
        self.reset = _DeviceClient.removed

    async def connect(self):
        return True

    async def is_user_authorized(self):
        return True

    async def get_me(self):
        return self.me

    async def __call__(self, request):
        from telethon.tl.functions.account import GetAuthorizationsRequest, ResetAuthorizationRequest

        if isinstance(request, GetAuthorizationsRequest):
            return SimpleNamespace(authorizations=self.authorizations)
        if isinstance(request, ResetAuthorizationRequest):
            self.reset.append(request.hash)
            self.authorizations = [a for a in self.authorizations
                                   if a.hash != request.hash]
            _DeviceClient.authorizations = self.authorizations
            return True
        raise AssertionError(f"unexpected request {request!r}")

    async def disconnect(self):
        self.disconnected = True


class DeviceScreenTests(unittest.TestCase):
    def setUp(self):
        self.devices = [
            {"hash": 111, "name": "iPhone 14 Pro", "platform": "iOS",
             "system": "iOS 17.5", "app": "Telegram iOS", "country": "India",
             "current": True, "active": datetime(2026, 10, 30, 12, 0,
                                                 tzinfo=timezone.utc)},
            {"hash": 222, "name": "Samsung Galaxy S23", "platform": "Android",
             "system": "Android 14", "app": "Telegram", "country": "India",
             "current": False, "active": datetime(2026, 10, 29, 8, 30,
                                                  tzinfo=timezone.utc)},
        ]
        self.account = {"id": 777, "name": "Ravi K", "username": "ravi",
                        "phone": "919876543210"}

    def test_device_label_carries_the_device_name(self):
        self.assertEqual(st.device_name(self.devices[0]), "iPhone 14 Pro · iOS 17.5")
        self.assertEqual(st.device_name(self.devices[1]), "Samsung Galaxy S23 · Android 14")
        self.assertEqual(st.device_name({}), "")

    def test_screen_lists_every_device_with_its_name(self):
        for lang in LANGS:
            text = st.devices_text({"language": lang}, self.devices, self.account)
            self.assertIn("iPhone 14 Pro", text)
            self.assertIn("Samsung Galaxy S23", text)
            self.assertIn("+919876543210", text)          # number is visible
            self.assertIn("Ravi K", text)
            self.assertIn("@ravi", text)
            self.assertEqual(text.count("<h2>"), 1, lang)

    def test_current_device_is_marked(self):
        text = st.devices_text({}, self.devices, self.account)
        self.assertIn(st._t({}, "sess_dev_current"), text)

    def test_every_other_device_gets_a_remove_button(self):
        markup = st.devices_markup({}, self.devices)
        kick = [b.callback_data for row in markup.inline_keyboard for b in row
                if (b.callback_data or "").startswith(st.CALLBACK_KICK + ":")]
        self.assertEqual(kick, [f"{st.CALLBACK_KICK}:222"])   # never the current one

    def test_no_devices_says_so(self):
        text = st.devices_text({}, [], self.account)
        self.assertIn(st._t({}, "sess_dev_none")[:20], text)

    def test_done_screen_shows_number_name_username_and_id(self):
        me = SimpleNamespace(id=777, first_name="Ravi", last_name="K",
                             username="ravi", phone="919876543210")
        text = st.done_text({}, "+919876543210", me)
        for needle in ("+919876543210", "Ravi K", "@ravi", "777"):
            self.assertIn(needle, text)
        markup = st.done_markup({})
        self.assertIn(st.CALLBACK_DEVICES,
                      [b.callback_data for row in markup.inline_keyboard for b in row])

    def test_read_result_also_offers_the_device_list(self):
        markup = st.code_markup({}, "12345")
        self.assertIn(st.CALLBACK_DEVICES,
                      [b.callback_data for row in markup.inline_keyboard for b in row])


class DeviceNetworkTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        _DeviceClient.reset_account()
        self._real = st._telethon
        self.clients = []

        def factory():
            def make(*args, **kwargs):
                client = _DeviceClient(*args, **kwargs)
                self.clients.append(client)
                return client

            class _String:
                def __init__(self, value=""):
                    self.value = value

            return make, _String, _FakeSQLiteSession

        st._telethon = factory

    async def asyncTearDown(self):
        st._telethon = self._real

    async def test_devices_are_listed_with_their_names(self):
        result = await st.list_devices(FAKE_STRING, api_id=1, api_hash="h")
        self.assertEqual(result["error"], "")
        names = [d["name"] for d in result["devices"]]
        self.assertIn("iPhone 14 Pro", names)
        self.assertIn("Samsung Galaxy S23", names)
        self.assertTrue(result["devices"][0]["current"])       # current first
        self.assertEqual(result["account"]["phone"], "919876543210")
        self.assertTrue(self.clients[0].disconnected)

    async def test_a_device_can_be_removed(self):
        ok = await st.terminate_device(FAKE_STRING, 222, api_id=1, api_hash="h")
        self.assertTrue(ok)
        self.assertEqual(self.clients[0].reset, [222])
        self.assertTrue(self.clients[0].disconnected)

    async def test_a_broken_session_never_raises(self):
        def factory():
            def make(*args, **kwargs):
                raise RuntimeError("boom")

            return make, None, None

        st._telethon = factory
        result = await st.list_devices(FAKE_STRING, api_id=1, api_hash="h")
        self.assertEqual(result["devices"], [])
        self.assertTrue(result["error"])
        self.assertFalse(await st.terminate_device(FAKE_STRING, 1, api_id=1, api_hash="h"))


class DeviceFlowTests(unittest.IsolatedAsyncioTestCase):
    """End to end: generate a session, then open and use Manage Devices."""

    async def asyncSetUp(self):
        self._real = st._telethon
        st._telethon = _telethon_stub
        self._env = (os.environ.get("API_ID"), os.environ.get("API_HASH"))
        os.environ["API_ID"] = "12345"
        os.environ["API_HASH"] = "abcdef"
        _FlowClient.instances.clear()
        _FlowClient.needs_password = False
        _DeviceClient.reset_account()
        self.storage = MemoryStorage()
        self.key = StorageKey(bot_id=7, chat_id=BUYER_ID, user_id=BUYER_ID)
        self.state = FSMContext(storage=self.storage, key=self.key)
        self.dp = Dispatcher(storage=self.storage)
        st.register_session_handlers(self.dp, bot=_FakeBot(), users_col=_FlowUsers())

    async def asyncTearDown(self):
        st._telethon = self._real
        for name, value in zip(("API_ID", "API_HASH"), self._env):
            if value is None:
                os.environ.pop(name, None)
            else:
                os.environ[name] = value
        await self.state.clear()

    async def _generate(self):
        await self.state.set_state(st.SessionStates.phone)
        await _invoke(self.dp, "on_phone", _Msg("+919876543210"), self.state,
                      self.storage, self.key)
        reply = _Msg("44556")
        await _invoke(self.dp, "on_code", reply, self.state, self.storage, self.key)
        return reply

    async def _callback(self, data):
        call = _DeviceCall(data)
        for handler in self.dp.callback_query.handlers:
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
                kwargs = {"state": self.state} if "state" in handler.params else {}
                await handler.call(call, **kwargs)
                return call
        raise AssertionError(f"no callback handler matched {data!r}")

    async def test_devices_open_after_generation_and_a_kick_refreshes_the_screen(self):
        await self._generate()
        st._telethon = _device_stub               # the session is already cached
        call = await self._callback(st.CALLBACK_DEVICES)
        text = call.message.replies[-1][0]
        self.assertIn("iPhone 14 Pro", text)
        self.assertIn("Samsung Galaxy S23", text)
        self.assertIn("+919876543210", text)

        kick = await self._callback(f"{st.CALLBACK_KICK}:222")
        self.assertTrue(any(222 in c.reset for c in _DeviceClient.instances))
        self.assertTrue(any(c.disconnected for c in _DeviceClient.instances))
        self.assertNotIn("Samsung Galaxy S23", kick.message.replies[-1][0])
        self.assertIn("iPhone 14 Pro", kick.message.replies[-1][0])

    async def test_devices_without_a_session_prompt_the_menu(self):
        call = await self._callback(st.CALLBACK_DEVICES)
        self.assertIn(st._t({}, "sess_expired")[:20], call.message.replies[-1][0])


class _DeviceCall:
    def __init__(self, data):
        self.id = "cb"
        self.data = data
        self.from_user = SimpleNamespace(id=BUYER_ID, username="buyer",
                                         first_name="Buyer", full_name="Buyer")
        self.message = _Msg()
        self.toasts = []

    async def answer(self, text=None, show_alert=False, **kwargs):
        self.toasts.append((text, show_alert))


def _device_stub():
    class _String:
        def __init__(self, value=""):
            self.value = value

        @classmethod
        def save(cls, session):
            return FAKE_STRING

    def make(*args, **kwargs):
        client = _DeviceClient(*args, **kwargs)
        _DeviceClient.last = client
        _DeviceClient.instances.append(client)
        return client

    return make, _String, _FakeSQLiteSession


if __name__ == "__main__":
    unittest.main()
