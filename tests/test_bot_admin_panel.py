"""Integration test for the real admin panel (Server 2 keys + dashboard switches).

``tests/bot_panel_harness.py`` imports the real ``bot.py`` (with an in-memory
Mongo stand-in) and walks the whole admin flow: open panel → set a key →
masked refresh → validation → clear → env fallback → non-admin refused, then
the 📚 API Docs switch (ON → button in the dashboard, OFF → button gone and the
callback blocked), the 🎛️ Switches screen, and the "• N •" page marker after
the Premium keyboard conversion.  It runs in a subprocess so the pymongo stub
cannot leak into other tests.
"""

import os
import pathlib
import subprocess
import sys
import unittest

ROOT = pathlib.Path(__file__).resolve().parent.parent


class AdminPanelIntegrationTests(unittest.TestCase):
    def test_panel_flow_end_to_end(self):
        env = {
            **os.environ,
            "BOT_TOKEN": "123456:TEST",
            "ADMIN_IDS": "9999",
            "MONGO_URI": "mongodb://127.0.0.1:1/unused",
            "PYTHONPATH": f"{ROOT}{os.pathsep}{ROOT / 'tests'}",
            "PYTHONDONTWRITEBYTECODE": "1",
        }
        proc = subprocess.run(
            [sys.executable, "-m", "tests.bot_panel_harness"],
            cwd=ROOT, env=env, capture_output=True, text=True, timeout=180,
        )
        self.assertEqual(proc.returncode, 0, proc.stderr[-3000:])
        for marker in ("PANEL OPEN OK", "SET OK", "MASK OK", "VALIDATION OK",
                       "CLEAR OK", "AUTH OK", "DOCS ON OK", "DOCS OFF OK",
                       "SWITCHES OK", "PAGE MARKER OK", "PANEL OK"):
            self.assertIn(marker, proc.stdout, proc.stdout[-2000:])
        # the raw key must never be echoed back into the chat log
        self.assertNotIn("panel-key-9876", proc.stdout.replace("SET OK", ""))


if __name__ == "__main__":
    unittest.main()
