"""Tests for networth. Synthetic fixtures only (UNVERIFIED MOCK)."""
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import core as M  # noqa: E402
import daily as D  # noqa: E402
import networth as N  # noqa: E402

CONFIG = {
    "ventures": [{"id": "you", "name": "Personal", "owner": "you"}, {"id": "co", "name": "Example Co", "owner": "company"},
                 {"id": "club", "name": "Example Club", "owner": "company", "limited_by_guarantee": True}],
    "lanes": [{"id": "personal", "venture": "you", "name": "Everyday"}, {"id": "co-sales", "venture": "co", "name": "Sales"}],
    "accounts": [{"id": "bank", "name": "Bank", "owner": "you", "venture": "you", "default_lane": "personal",
                  "baseline": {"pence": 10000, "date": "2026-01-01", "src": "Statement"}},
                 {"id": "od", "name": "Overdrawn", "owner": "you", "venture": "you", "default_lane": "personal",
                  "baseline": {"pence": -5000, "date": "2026-01-01", "src": "Statement"}},
                 {"id": "coacc", "name": "Co account", "owner": "company", "venture": "co", "default_lane": "co-sales",
                  "baseline": {"pence": 2000, "date": "2026-01-01", "src": "Statement"}}],
    "debts": [{"c": "Overdraft", "b": 5000, "cover": "yes"}, {"c": "Fine", "b": 1000, "cover": "no"}],
    "student_loan_pence": 900000, "shareholdings": {"co": 50, "club": 0},
    "receivables": [{"name": "Friend", "pence": 4000}],
}


class NetWorthTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.con = M.connect(Path(self.tmp.name) / "t.db")
        M.load_config(self.con, CONFIG)
        D.init(self.con)
        N.init(self.con)

    def tearDown(self):
        self.con.close()
        self.tmp.cleanup()

    def test_layers_and_no_double_counting(self):
        N.save_asset(self.con, {"kind": "Equipment", "name": "Camera", "owner": "you", "used_by": "club", "value_pence": 30000,
                                "basis": "Resale value (sold listings)", "valued_on": "2026-11-01"})
        p = N.payload(self.con, CONFIG)
        L = p["layers"]
        self.assertEqual(L["cash"]["total"], 10000)          # overdrawn account not counted as cash
        self.assertEqual(L["owe"]["total"], -6000)           # overdraft counted once, as a debt
        self.assertEqual(L["owned"]["total"], 30000)
        self.assertEqual(L["biz"]["total"], 1000)            # 50% of company cash 2000
        self.assertEqual(p["headline"], 10000 + 4000 + 30000 + 1000 - 6000)
        self.assertEqual(p["if_dro"], p["headline"] + 5000)
        self.assertFalse(L["ifs"]["counted"])

    def test_existing_asset_migration_and_quantity(self):
        self.con.execute("DROP TABLE assets")
        self.con.executescript(N.SCHEMA)
        self.con.execute("INSERT INTO assets(name,kind,owner,value_pence) VALUES('Tripod','Equipment','you',3200)")
        N.init(self.con)
        N.init(self.con)
        row = dict(self.con.execute("SELECT * FROM assets").fetchone())
        self.assertEqual((row["quantity"], row["paid_pence"], row["paid_on"]), (1, None, None))
        N.save_asset(self.con, dict(row, quantity=3, paid_pence=15000, paid_on="2026-03-01"))
        self.assertEqual(N.payload(self.con, CONFIG)["layers"]["owned"]["total"], 9600)
        N.save_asset(self.con, {"id": row["id"], "kind": "Equipment", "name": "Tripods"})
        self.assertEqual(self.con.execute("SELECT paid_pence FROM assets").fetchone()[0], 15000)
        with self.assertRaises(ValueError):
            N.save_asset(self.con, dict(row, quantity=0))

    def test_ip_counts_only_with_evidence(self):
        with self.assertRaises(ValueError):
            N.save_ip(self.con, {"name": "App", "stage": "Published", "evidenced_pence": 50000, "evidence": ""})
        N.save_ip(self.con, {"name": "App", "stage": "Published", "reference_hours": 75})
        p = N.payload(self.con, CONFIG)
        self.assertEqual(p["with_ip"], p["headline"])
        self.assertGreater(p["ip_reference_total"], 0)
        N.save_ip(self.con, {"name": "Course", "stage": "Earning", "evidenced_pence": 20000, "evidence": "Licence signed"})
        self.assertEqual(N.payload(self.con, CONFIG)["with_ip"], p["headline"] + 20000)

    def test_directors_loan_owed_to_you(self):
        M.import_rows(self.con, "coacc", [{"date": "2026-11-02", "pence": 300, "payee_raw": "Test Person", "type": "", "balance_pence": None}],
                      "c", "csv", ["Test Person"], ["Example Co"])
        L = N.payload(self.con, CONFIG)["layers"]
        self.assertTrue(any("owes you" in i["name"] and i["pence"] == 300 for i in L["owed"]["items"]))


if __name__ == "__main__":
    unittest.main()
