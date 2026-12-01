from contextlib import closing
from datetime import date
from pathlib import Path
import unittest

import core
import inventory
import networth


class InventoryTests(unittest.TestCase):
    def setUp(self):
        self.con = self.enterContext(closing(core.connect(Path(":memory:"))))
        networth.init(self.con)
        inventory.init(self.con)
        self.day = date(2026, 11, 30)
        self.item = networth.save_asset(self.con, {
            "kind": "Equipment", "name": "Camera", "owner": "you", "used_by": "studio",
            "quantity": 2, "value_pence": 15000, "basis": "Resale value (sold listings)",
            "valued_on": "2026-11-01", "evidence": "Two matching sales",
        })

    def camera(self):
        return next(row for row in inventory.payload(self.con, self.day)["items"] if row["id"] == self.item)

    def test_loan_return_preserves_owner_and_value(self):
        self.assertEqual(self.camera()["status"], "Status unknown")
        inventory.change_item(self.con, {"id": self.item, "action": "lend", "holder": "Example borrower",
                                        "kind": "Hire", "due_on": self.day.isoformat()}, self.day)
        self.assertEqual(self.camera()["status"], "Out on hire")
        self.assertTrue(self.camera()["due"])
        with self.assertRaises(ValueError):
            inventory.change_item(self.con, {"id": self.item, "action": "lend"}, self.day)
        inventory.change_item(self.con, {"id": self.item, "action": "return", "location": "Shelf A",
                                        "condition": "Needs repair", "availability": "Awaiting repair"}, self.day)
        camera = self.camera()
        self.assertEqual((camera["status"], camera["owner"], camera["used_by"], camera["recorded_pence"]),
                         ("Awaiting repair", "you", "studio", 30000))
        self.assertIsNone(camera["active"])
        self.assertEqual(camera["history"][0]["returned_condition"], "Needs repair")
        self.assertEqual(camera["history"][0]["returned_location"], "Shelf A")
        self.assertEqual(camera["history"][0]["returned_on"], self.day.isoformat())

    def test_bundle_reuses_physical_records_and_excludes_nonphysical_assets(self):
        pension = networth.save_asset(self.con, {"kind": "Pension", "name": "Pension", "owner": "you"})
        empty = networth.save_asset(self.con, {"kind": "Equipment", "name": "Unvalued stand", "owner": "you"})
        for name in ("Weekend kit", "Studio kit"):
            inventory.save_bundle(self.con, {"name": name, "items": [self.item, self.item]})
        with self.assertRaises(ValueError):
            inventory.save_bundle(self.con, {"name": "Invalid", "items": [pension]})
        result = inventory.payload(self.con, self.day)
        self.assertEqual({item["id"] for item in result["items"]}, {self.item, empty})
        self.assertEqual([bundle["items"] for bundle in result["bundles"]], [[self.item], [self.item]])
        self.assertEqual(sum(item["evidenced_pence"] or 0 for item in result["items"]), 30000)
        self.assertIsNone(next(item for item in result["items"] if item["id"] == empty)["recorded_pence"])

    def test_supported_revaluation_and_idempotent_initialization(self):
        inventory.init(self.con)
        networth.save_asset(self.con, {"id": self.item, "kind": "Equipment", "name": "Camera",
                                         "basis": "Estimate", "valued_on": "2025-11-01"})
        item = self.camera()
        self.assertTrue(item["stale"])
        self.assertIsNone(item["evidenced_pence"])
        self.assertEqual(item["recorded_pence"], 30000)
