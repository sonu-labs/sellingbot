"""User-side screens must never reveal which supplier / panel we use.

Every user sees "TGA Store"; provider names (TGPVA, TG-Lion, TemporaSMS,
LZT Market, SMM panel names) stay admin-only.
"""

import ast
import os
import pathlib
import re
import sys
import unittest

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

os.environ.setdefault("BOT_TOKEN", "1:x")
os.environ.setdefault("ADMIN_IDS", "1")
os.environ.setdefault("MONGO_URI", "mongodb://localhost:27017")

import branding  # noqa: E402

# Brand tokens that must never reach a buyer.
BRAND_RE = re.compile(
    r"(tgpva|tg-lion|tglion|temporasms|tempora\s?sms|lzt\s?market|"
    r"nicesmmpanel|nice\s?smm|cheapest\s?smm|rulebreaker)",
    re.I,
)

# Modules that render user screens.
USER_MODULES = ("bot.py", "allapps.py", "server3.py", "server4.py", "otp.py", "smm.py")

# Functions that are admin-only and may legitimately name a provider.
ADMIN_FUNCS = re.compile(
    r"(admin|adm_|smma|pset|s2key|s2_keys|manage|dashboard|log_api_response|log_provider|"
    r"render_key|_render_lzt|_s2_keys|lzt_|dispatch|probe|_restart|_raw_request|"
    r"request|client|_api_|fetch_|_resolve|_read_db|_load_|catalog|handle_|"
    r"s3_add_svc|s3_edit|command|main$)",
    re.I,
)


# Admin-log action labels ("TemporaSMS: Purchase Number", "LZT: Balance") are
# written to ADMINLOG only, never to a user screen.
LOG_LABEL_RE = re.compile(r"^(temporasms|lzt|tgpva|tg-lion)\b[^\n]{0,60}[:)]", re.I)
LOG_CALLS = {"log_api_response", "s3_api_call", "lzt_request", "note_poll_failure",
             "log_provider_response", "smma_log", "send_log", "_send_admin_message"}


def _docstring_nodes(tree):
    ids = set()
    for node in ast.walk(tree):
        if isinstance(node, (ast.Module, ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)):
            body = getattr(node, "body", [])
            if body and isinstance(body[0], ast.Expr) and isinstance(body[0].value, ast.Constant) \
                    and isinstance(body[0].value.value, str):
                ids.add(id(body[0].value))
    return ids


def _user_facing_strings(path):
    """Yield (lineno, function, text) for user-visible brand mentions."""
    tree = ast.parse(path.read_text(encoding="utf-8"))
    skip = _docstring_nodes(tree)
    parents = {}
    for node in ast.walk(tree):
        for child in ast.iter_child_nodes(node):
            parents[child] = node
    for node in ast.walk(tree):
        if isinstance(node, ast.Constant) and isinstance(node.value, str):
            text, key = node.value, id(node)
        elif isinstance(node, ast.JoinedStr):
            text, key = "".join(v.value for v in node.values if isinstance(v, ast.Constant)), id(node)
        else:
            continue
        if key in skip or not BRAND_RE.search(text):
            continue
        if text.strip().lower().startswith(("http://", "https://")) or "://" in text:
            continue                     # endpoint constants, not display text
        if LOG_LABEL_RE.match(text.strip()):
            continue                     # admin-log action label
        if re.fullmatch(r"[a-z0-9_]+", text.strip()):
            continue                     # internal API switch / credential key
        if re.search(r"(critical|balance low|adminlog)", text, re.I):
            continue                     # admin-only alert text
        if re.search(r"\bapi key\b|\bapi keys\b|\bpanel\b|\btoken\b", text, re.I) \
                and "<h2>" not in text:
            continue                     # credential field labels (admin forms)
        fn, cur, in_log_call, in_table = "<module>", node, False, False
        while cur in parents:
            parent = parents[cur]
            if isinstance(parent, ast.Call):
                func = parent.func
                name = getattr(func, "id", None) or getattr(func, "attr", None)
                if name in LOG_CALLS:
                    in_log_call = True
            if isinstance(parent, (ast.Dict, ast.Assign, ast.keyword)):
                in_table = True          # module-level config / label tables
            cur = parent
            if isinstance(cur, (ast.FunctionDef, ast.AsyncFunctionDef)):
                fn = cur.name
                break
        if in_log_call:
            continue
        if in_table and fn == "<module>":
            continue                     # admin label table (e.g. _S2_FIELD_TITLES)
        yield node.lineno, fn, text


class ProviderPrivacyTests(unittest.TestCase):
    def test_public_label_is_the_store_name(self):
        self.assertEqual(branding.provider_label(), "TGA Store")
        self.assertEqual(branding.PROVIDER_LABEL, "TGA Store")

    def test_server2_order_card_shows_the_store_not_the_supplier(self):
        src = (ROOT / "bot.py").read_text(encoding="utf-8")
        self.assertIn("escape(provider_label())", src)
        # The old raw provider code in the order card is gone.
        self.assertNotIn('f"<code>{api.upper()}</code><br>"', src)
        self.assertNotIn("no stored provider session", src)

    def test_user_screens_name_no_supplier(self):
        problems = []
        for name in USER_MODULES:
            for lineno, fn, text in _user_facing_strings(ROOT / name):
                if ADMIN_FUNCS.search(fn):
                    continue
                # A log line written to the admin log is fine.
                if "ADMINLOG" in text or "log_api_response" in text:
                    continue
                problems.append(f"{name}:{lineno} in {fn}(): {text[:90]!r}")
        self.assertEqual(problems, [], "\n".join(problems))

    def test_no_env_or_panel_url_leaks_into_user_text(self):
        server4 = (ROOT / "server4.py").read_text(encoding="utf-8")
        self.assertNotIn("Check TEMPORASMS_API_KEY", server4)
        self.assertNotIn("Provider API key invalid", server4)
        # The admin key screen still exists (admins need it).
        self.assertIn("TEMPORASMS_API_KEY", server4)

    def test_smm_status_wording_is_neutral(self):
        smm = (ROOT / "smm.py").read_text(encoding="utf-8")
        for leaked in (
            "The provider marked this order complete",
            "The provider canceled this order",
            "Sending the request to the provider",
            "has no provider panel behind it",
        ):
            self.assertNotIn(leaked, smm)


if __name__ == "__main__":
    unittest.main()
