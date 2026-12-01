"""Tests for credit. Synthetic fixtures only (UNVERIFIED MOCK)."""
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import core as M  # noqa: E402
import credit as C  # noqa: E402
import daily as D  # noqa: E402

CONFIG = {"ventures": [{"id": "you", "name": "Personal", "owner": "you"}],
          "lanes": [{"id": "personal", "venture": "you", "name": "Everyday"}],
          "accounts": [{"id": "bank", "name": "Bank", "owner": "you", "default_lane": "personal"}],
          "debts": [{"c": "Example Card", "b": 50000, "kind": "Consumer credit", "cover": "yes", "lever": ""}],
          "credit_aliases": {"example card": "Example Card"}}


class CreditTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.con = M.connect(Path(self.tmp.name) / "t.db")
        M.load_config(self.con, CONFIG)
        D.init(self.con)
        C.init(self.con)

    def tearDown(self):
        self.con.close()
        self.tmp.cleanup()

    def test_checks_flag_missing_reports_roll_and_old_default(self):
        C.save_item(self.con, {"agency": "TransUnion", "lender": "Old Store", "kind": "Credit card", "status": "Defaulted", "default_day": "2018-01-01"})
        titles = " | ".join(c["title"] for c in C.checks(self.con, CONFIG))
        self.assertIn("No Experian report yet", titles)
        self.assertIn("Electoral roll", titles)
        self.assertIn("should have dropped off", titles)

    def test_balance_mismatch_against_own_debt_list(self):
        C.save_item(self.con, {"agency": "Experian", "lender": "Example Card Ltd", "kind": "Credit card", "status": "Defaulted", "balance_pence": 90000})
        C.save_item(self.con, {"agency": "Experian", "lender": "Mystery Phone Co", "kind": "Mobile phone", "status": "", "balance_pence": 4200})
        titles = " | ".join(c["title"] for c in C.checks(self.con, CONFIG))
        self.assertIn("your list says £500.00", titles)
        self.assertIn("Mystery Phone Co (£42.00) is not on your debt list", titles)

    def test_electoral_roll_at_old_address(self):
        C.set_profile(self.con, {"current_address": "1 New Street", "electoral_roll_address": "9 Old Road", "addresses_on_file": ["9 Old Road"]})
        titles = " | ".join(c["title"] for c in C.checks(self.con, CONFIG))
        self.assertIn("Electoral roll is at 9 Old Road", titles)
        self.assertNotIn("Old address", titles)

    def test_report_file_stored_and_dispute_text(self):
        rid = C.add_report(self.con, Path(self.tmp.name), "TransUnion", "2026-11-30", None, "", "r.pdf", "JVBERi0=")
        self.assertTrue((Path(self.tmp.name) / "credit_reports" / "2026-11-30_TransUnion_r.pdf").exists())
        iid = C.save_item(self.con, {"agency": "Equifax", "lender": "Nobody Bank", "kind": "Loan", "status": "Defaulted", "issue": "Not mine"})
        self.assertIn("not mine", C.dispute_text(self.con, iid, "Sam").lower())
        self.assertTrue(rid)


if __name__ == "__main__":
    unittest.main()
