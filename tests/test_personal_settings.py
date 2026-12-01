import json
from pathlib import Path
import shutil
import tempfile
import unittest

import core
import personal_settings as settings
import server


class PersonalSettingsTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.data = Path(folder.name)
        shutil.copyfile(Path(__file__).resolve().parents[1] / "example/config.json", self.data / "config.json")
        self.app = server.App(self.data)
        self.addCleanup(self.app.con.close)

    def test_account_edits_preserve_imports_and_private_config(self):
        initial = self.app.config
        account = initial["accounts"][0]
        core.import_rows(self.app.con, account["id"], [{"date": "2026-11-01", "pence": 400,
            "payee_raw": "Fixture", "type": "", "balance_pence": None}], "example.csv", "csv", [])
        settings.change(self.app, {"kind": "account", "id": account["id"], "name": "Renamed", "provider": "North"})
        settings.change(self.app, {"kind": "account", "id": account["id"], "action": "remove"})
        persisted = json.loads((self.data / "config.json").read_text())
        self.assertTrue(persisted["accounts"][0]["archived"])
        self.assertEqual(persisted["accounts"][0]["default_lane"], account["default_lane"])
        self.assertEqual(core.list_tx(self.app.con, account=account["id"])[0]["pence"], 400)
        settings.change(self.app, {"kind": "account", "id": account["id"], "action": "restore"})
        self.assertFalse(self.app.config["accounts"][0]["archived"])

    def test_directory_and_card_lifecycle(self):
        settings.change(self.app, {"kind": "account", "venture": "you", "name": "Test wallet"})
        account = self.app.config["accounts"][-1]["id"]
        settings.change(self.app, {"kind": "card", "name": "Travel card", "account": account})
        card = settings.directory(self.app)["cards"][0]
        settings.change(self.app, dict(card, kind="card", name="Travel debit"))
        settings.change(self.app, dict(card, kind="card", action="remove"))
        self.assertTrue(settings.directory(self.app)["cards"][0]["archived"])
        with self.assertRaises(ValueError):
            settings.change(self.app, {"kind": "card", "name": "Invalid", "account": "missing"})
        settings.change(self.app, {"kind":"shortcut", "name":"My ledger", "view":"ledger"})
        item = settings.directory(self.app)["shortcuts"][0]
        settings.change(self.app, dict(item, kind="shortcut", name="Ask", view="ask"))
        self.assertEqual(settings.directory(self.app)["shortcuts"][0]["view"], "ask")
        settings.change(self.app, dict(item, kind="shortcut", action="remove"))
        self.assertEqual(settings.directory(self.app)["shortcuts"], [])
        with self.assertRaises(ValueError):
            settings.change(self.app, {"kind":"photo", "value":"/other"})
