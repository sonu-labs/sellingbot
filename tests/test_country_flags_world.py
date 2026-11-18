"""Every country in the world shows its flag — Server 1, 2, 3 and 4.

The old tables only knew a hand-written subset (the bundled pack stops at 248
codes and the bot's own name map missed 48 countries: China, Dominican Republic,
Greenland …), so a country row without a match rendered without a flag. These
tests pin the full world coverage and the provider spellings that actually show
up in the shops.
"""

import pathlib
import sys
import unittest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))

import country_flags as cf  # noqa: E402

ROOT = pathlib.Path(__file__).resolve().parent.parent

# The 48 countries that used to render without a flag.
PREVIOUSLY_BLIND = [
    "Åland Islands", "American Samoa", "Anguilla", "Antarctica", "Bermuda",
    "Caribbean Netherlands", "Bosnia & Herzegovina", "Bouvet Island",
    "British Indian Ocean Territory", "British Virgin Islands", "Cayman Islands",
    "Central African Republic", "China", "Christmas Island",
    "Cocos (Keeling) Islands", "Congo (DRC)", "Congo (Republic)", "Cook Islands",
    "Dominican Republic", "Falkland Islands", "Faroe Islands", "French Polynesia",
    "French Southern Territories", "Greenland", "Guernsey",
    "Heard & McDonald Islands", "Jersey", "Mayotte", "Montserrat",
    "New Caledonia", "Niue", "Norfolk Island", "Northern Mariana Islands",
    "Pitcairn Islands", "St. Barthélemy", "St. Helena", "St. Kitts & Nevis",
    "St. Martin", "St. Pierre & Miquelon", "Sint Maarten", "South Georgia",
    "Svalbard & Jan Mayen", "Tokelau", "Turks & Caicos Islands",
    "U.S. Outlying Islands", "U.S. Virgin Islands", "Wallis & Futuna",
    "Western Sahara",
]


def is_flag_emoji(text) -> bool:
    """True when ``text`` is one regional-indicator pair (or a subdivision flag)."""
    raw = str(text or "")
    if raw in cf.SUBDIVISION_FLAGS.values():
        return True
    return (len(raw) == 2
            and all(0x1F1E6 <= ord(ch) <= 0x1F1FF for ch in raw))


class WorldCoverageTests(unittest.TestCase):
    def test_the_table_holds_every_iso_country(self):
        self.assertEqual(len(cf.COUNTRY_NAMES), 249)
        self.assertEqual(len(cf.countries()), 249)

    def test_every_country_code_renders_a_flag(self):
        missing = [code for code in cf.COUNTRY_NAMES
                   if not is_flag_emoji(cf.flag_for_code(code))]
        self.assertEqual(missing, [])

    def test_every_country_name_renders_its_own_flag(self):
        wrong = []
        for code, name in cf.COUNTRY_NAMES.items():
            found = cf.alpha2_for(name)
            if found != code or cf.flag(name) != cf.flag_for_code(code):
                wrong.append((code, name, found))
        self.assertEqual(wrong, [])

    def test_the_previously_blind_countries_are_fixed(self):
        for name in PREVIOUSLY_BLIND:
            self.assertTrue(is_flag_emoji(cf.flag(name)), name)
            self.assertTrue(cf.label(name).startswith(cf.flag(name) + " "), name)
            self.assertTrue(cf.label(name).endswith(name), name)

    def test_alpha3_codes_resolve(self):
        for a3, a2 in (("IND", "IN"), ("USA", "US"), ("GBR", "GB"),
                       ("CHN", "CN"), ("BRA", "BR"), ("ZAF", "ZA")):
            self.assertEqual(cf.flag_for_code(a3), cf.flag_for_code(a2), a3)
            self.assertEqual(cf.alpha2_for(a3), a2, a3)

    def test_unknown_names_never_invent_a_flag(self):
        self.assertEqual(cf.alpha2_for("Atlantis"), "")
        self.assertEqual(cf.flag("Atlantis"), "")
        self.assertEqual(cf.flag_for_code("ZZ"), "")
        self.assertEqual(cf.flag_for_code("QQ"), "")
        self.assertEqual(cf.label("Atlantis"), "Atlantis")

    def test_subdivisions_keep_their_tag_flags(self):
        for name in ("England", "Scotland", "Wales"):
            self.assertEqual(cf.flag(name), cf.SUBDIVISION_FLAGS[name.lower()])
            self.assertTrue(cf.is_flag(cf.flag(name)))

    def test_flags_stay_plain_unicode_by_default(self):
        self.assertFalse(cf.FLAGS_AS_PREMIUM)
        self.assertEqual(cf.premium_flag_tag("India"), "🇮🇳")
        self.assertNotIn("<tg-emoji", cf.premium_flag_tag("India"))

    def test_premium_tags_are_opt_in(self):
        saved = cf.FLAGS_AS_PREMIUM
        cf.FLAGS_AS_PREMIUM = True
        try:
            tag = cf.premium_flag_tag("India")
            self.assertIn("<tg-emoji emoji-id=", tag)
            self.assertIn("🇮🇳", tag)
        finally:
            cf.FLAGS_AS_PREMIUM = saved


class ProviderSpellingTests(unittest.TestCase):
    def test_stock_suffixes_are_ignored(self):
        for name in ("United States Virtual Numbers", "USA Virtual",
                     "India Virtual Numbers", "India Numbers", "Indonesia Stock"):
            self.assertTrue(is_flag_emoji(cf.flag(name)), name)

    def test_short_provider_names_resolve(self):
        cases = {
            "USA": "US", "UK": "GB", "UAE": "AE", "Central African Rep.": "CF",
            "Dominican Rep.": "DO", "Bosnia": "BA", "Congo (DRC)": "CD",
            "Congo (Republic)": "CG", "Korea, Republic of": "KR",
            "Türkiye": "TR", "Cote d'Ivoire": "CI", "Macau": "MO",
            "St. Kitts & Nevis": "KN", "U.S. Virgin Islands": "VI",
        }
        for name, expected in cases.items():
            self.assertEqual(cf.alpha2_for(name), expected, name)

    def test_the_servers_own_catalogues_are_fully_covered(self):
        import ast

        tree = ast.parse((ROOT / "bot.py").read_text(encoding="utf-8"))
        iso = {}
        for node in tree.body:
            if (isinstance(node, ast.Assign)
                    and getattr(node.targets[0], "id", "") == "ISO_COUNTRY_MAP"):
                iso = ast.literal_eval(node.value)
        self.assertEqual(len(iso), 249)
        blind = [name for name in iso.values() if not cf.flag(name)]
        self.assertEqual(blind, [])

        from server3 import LZT_COUNTRY_MAP

        blind = [(a3, name) for a3, (a2, name) in LZT_COUNTRY_MAP.items()
                 if cf.alpha2_for(name) != a2]
        self.assertEqual(blind, [])

        import provider

        blind = [row[1] for row in provider.MANUAL_CONFIG if not cf.flag(row[1])]
        self.assertEqual(blind, [])


class ServerWiringTests(unittest.TestCase):
    """Server 3/4/All-Apps helpers must never fall back to the globe."""

    def test_server3_flag_helper_has_no_globe_gap(self):
        import server3

        for code in cf.COUNTRY_NAMES:
            self.assertTrue(is_flag_emoji(server3.flag_emoji(code)),
                            (code, server3.flag_emoji(code)))
        # These five codes are missing from the bundled pack entirely.
        for code in ("BV", "HM", "MF", "SJ", "UM"):
            self.assertTrue(is_flag_emoji(server3.flag_emoji(code)), code)

    def test_allapps_and_server4_flag_helpers_cover_the_world(self):
        import allapps
        import server4

        for name in ("China", "Greenland", "Dominican Republic", "Bermuda",
                     "United States Virtual Numbers"):
            for module in (allapps, server4):
                self.assertTrue(is_flag_emoji(module.flag_for(name)),
                                (module.__name__, name))

    def test_country_lists_keep_the_flag_in_the_button_label(self):
        from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup

        import rich_messages as rm

        markup = InlineKeyboardMarkup(inline_keyboard=[[
            InlineKeyboardButton(text=cf.label("China") + " (₹12.00)",
                                 callback_data="buy:1"),
            InlineKeyboardButton(text=cf.label("United States") + " (₹9.00)",
                                 callback_data="buy:2"),
        ]])
        labels = [b.text for row in rm.premium_markup(markup).inline_keyboard for b in row]
        self.assertTrue(labels[0].startswith("🇨🇳"), labels)
        self.assertTrue(labels[1].startswith("🇺🇸"), labels)

    def test_server2_rows_pass_the_provider_code(self):
        text = (ROOT / "bot.py").read_text(encoding="utf-8")
        self.assertIn("country_flags.label(c['name'], c['code'])", text)
        self.assertIn("country_flags.label(c_data['name'], c_data.get('code'))", text)


class MenuOrderTests(unittest.TestCase):
    """More → the session tool sits right below Redeem, as one big button."""

    def setUp(self):
        self.source = (ROOT / "bot.py").read_text(encoding="utf-8")
        start = self.source.index("async def more_menu")
        self.block = self.source[start:start + 2600]

    def test_the_button_comes_right_after_redeem(self):
        redeem = self.block.index('callback_data="redeem"')
        session = self.block.index('callback_data="sess_menu"')
        history = self.block.index('callback_data="history"')
        self.assertLess(redeem, session)
        self.assertLess(session, history)

    def test_the_button_is_full_width(self):
        row = self.block.split('callback_data="sess_menu"')[0].rsplit("[", 1)[1]
        self.assertEqual(row.count("InlineKeyboardButton"), 1)
        self.assertNotIn("), InlineKeyboardButton", row)

    def test_the_old_duplicate_row_is_gone(self):
        self.assertEqual(self.block.count('callback_data="sess_menu"'), 1)


if __name__ == "__main__":
    unittest.main()
