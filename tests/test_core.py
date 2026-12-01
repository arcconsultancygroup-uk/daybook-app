"""Unit tests for core. Synthetic fixtures only (UNVERIFIED MOCK); no personal data."""
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import core as M  # noqa: E402

CONFIG = {
    "ventures": [{"id": "you", "name": "Personal", "owner": "you"}, {"id": "v1", "name": "Venture One", "owner": "sole"},
                 {"id": "co", "name": "Example Co", "owner": "company"}],
    "lanes": [{"id": "personal", "venture": "you", "name": "Everyday"}, {"id": "v1-hire", "venture": "v1", "name": "Hire"},
              {"id": "transfer", "venture": "you", "name": "Own transfers"}],
    "accounts": [{"id": "bank", "name": "Bank", "owner": "you", "default_lane": "personal"},
                 {"id": "biz", "name": "Biz", "owner": "you", "default_lane": "v1-hire"},
                 {"id": "coacc", "name": "Co account", "owner": "company", "default_lane": "personal"}],
}
OWN = ["Test Person"]

PDF_TEXT = """Date
02 Nov 26.
Description
SHOP ONE LTD - 12.
Type
DEB.
Money In (£)
blank.
Money Out (£)
1.00.
Balance (£)
9.00.
Date
03 Nov 26.
Description
TEST PERSON.
Type
FPI.
Money In (£)
10.00.
Money Out (£)
blank.
Balance (£)
19.00.
"""


class CoreTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.con = M.connect(Path(self.tmp.name) / "t.db")
        M.load_config(self.con, CONFIG)

    def tearDown(self):
        self.con.close()
        self.tmp.cleanup()

    def test_pdf_text(self):
        rows = M.parse_lloyds_pdf_text(PDF_TEXT)
        self.assertEqual(len(rows), 2)
        self.assertEqual(rows[0]["pence"], -100)
        self.assertEqual(rows[0]["date"], "2026-11-02")
        self.assertEqual(rows[1]["balance_pence"], 1900)

    def test_csv_money_in_out(self):
        rows = M.parse_csv_text("Date,Description,Money In,Money Out,Balance\n01/11/2026,Cafe,,2.50,7.50\n02/11/2026,Pay,100,,107.50\n")
        self.assertEqual([r["pence"] for r in rows], [-250, 10000])

    def test_csv_signed_monzo_style(self):
        rows = M.parse_csv_text("Transaction ID,Date,Time,Type,Name,Amount,Description\nx,03/11/2026,10:00,Card payment,Shop,-4.20,SHOP 123\n")
        self.assertEqual(rows[0]["pence"], -420)
        self.assertEqual(rows[0]["payee_raw"], "Shop")

    def test_csv_revolut_skips_pending_and_fee(self):
        rows = M.parse_csv_text("Type,Product,Started Date,Completed Date,Description,Amount,Fee,Currency,State,Balance\n"
                                "CARD_PAYMENT,Current,2026-11-01 10:00:00,2026-11-02 10:00:00,Shop,-5.00,0.50,GBP,COMPLETED,10\n"
                                "CARD_PAYMENT,Current,2026-11-03 10:00:00,,Shop,-1.00,0,GBP,PENDING,9\n")
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["pence"], -550)

    def test_import_dedupes_and_suggests(self):
        rows = M.parse_lloyds_pdf_text(PDF_TEXT)
        r1 = M.import_rows(self.con, "bank", rows, "a.pdf", "pdf", OWN)
        r2 = M.import_rows(self.con, "bank", rows, "a.pdf", "pdf", OWN)
        self.assertEqual((r1["added"], r2["added"]), (2, 0))
        tx = {t["payee_clean"]: t for t in M.list_tx(self.con)}
        self.assertEqual(tx["Shop One"]["lane"], "personal")
        self.assertEqual(tx["Test Person"]["lane"], "transfer")

    def test_rule_resuggests_unchecked_only(self):
        M.import_rows(self.con, "bank", M.parse_lloyds_pdf_text(PDF_TEXT), "a.pdf", "pdf", OWN)
        M.add_rule(self.con, "SHOP ONE", "v1-hire", "Cost of goods")
        t = [x for x in M.list_tx(self.con) if x["payee_clean"] == "Shop One"][0]
        self.assertEqual((t["lane"], t["suggested_by"]), ("v1-hire", "rule"))

    def test_reconcile_locks_only_at_zero(self):
        M.import_rows(self.con, "bank", M.parse_lloyds_pdf_text(PDF_TEXT), "a.pdf", "pdf", OWN)
        ids = [t["id"] for t in M.list_tx(self.con)]
        self.assertFalse(M.reconcile_lock(self.con, "bank", "2026-11-30", 1900)["locked"])
        M.update_tx(self.con, ids[0], {"status": "checked"})
        M.update_tx(self.con, ids[1], {"status": "checked"})
        self.assertFalse(M.reconcile_lock(self.con, "bank", "2026-11-30", 1800)["locked"])
        res = M.reconcile_lock(self.con, "bank", "2026-11-30", 1900)
        self.assertTrue(res["locked"])
        with self.assertRaises(PermissionError):
            M.update_tx(self.con, ids[0], {"lane": "v1-hire"})
        noted = M.update_tx(self.con, ids[0], {"note": "School shoes 100%"})
        self.assertEqual(noted["status"], "reconciled")
        self.assertEqual(M.list_tx(self.con, status="done", search="SHOES 100%")[0]["id"], ids[0])
        self.assertFalse(M.list_tx(self.con, search="shoes 100_"))
        self.assertEqual(M.audit_for(self.con, ids[0])[-1]["field"], "note")
        M.update_tx(self.con, ids[0], {"status": "new"})
        self.assertGreaterEqual(len(M.audit_for(self.con, ids[0])), 2)

    def test_transfer_pairing(self):
        M.import_rows(self.con, "bank", [{"date": "2026-11-02", "pence": -500, "payee_raw": "TEST PERSON", "type": "FPO", "balance_pence": None}], "a", "csv", OWN)
        M.import_rows(self.con, "biz", [{"date": "2026-11-03", "pence": 500, "payee_raw": "Test Person", "type": "", "balance_pence": None}], "b", "csv", OWN)
        paired = [t for t in M.list_tx(self.con) if t["transfer_pair"]]
        self.assertEqual(len(paired), 2)


    def test_pot_transfer_and_known_balance(self):
        rows = [{"date": "2026-11-02", "pence": -2600, "payee_raw": "Debts Pot", "type": "Pot transfer", "balance_pence": None},
                {"date": "2026-11-03", "pence": -500, "payee_raw": "Cafe", "type": "Card payment", "balance_pence": None}]
        M.import_rows(self.con, "bank", rows, "m.csv", "csv", OWN)
        lanes = {t["payee_clean"]: t["lane"] for t in M.list_tx(self.con)}
        self.assertEqual(lanes["Debts Pot"], "transfer")
        self.assertFalse(M.reconcile_preview(self.con, "bank", "2026-11-30")["ok"])
        M.set_known_balance(self.con, "bank", "2026-11-02", -10000)
        p = M.reconcile_preview(self.con, "bank", "2026-11-30")
        self.assertEqual((p["anchor_date"], p["anchor_pence"]), ("2026-11-01", -7400))


    def test_money_with_own_company_is_directors_loan(self):
        M.import_rows(self.con, "coacc", [{"date": "2026-11-02", "pence": 159, "payee_raw": "Test Person", "type": "", "balance_pence": None}], "c", "csv", OWN, ["Example Co"])
        M.import_rows(self.con, "bank", [{"date": "2026-11-02", "pence": -159, "payee_raw": "Example Co Ltd", "type": "", "balance_pence": None}], "b", "csv", OWN, ["Example Co"])
        got = {t["account"]: (t["lane"], t["category"]) for t in M.list_tx(self.con)}
        self.assertEqual(got["coacc"][1], "Director's loan in")
        self.assertEqual(got["bank"][1], "Director's loan out")
        self.assertNotEqual(got["coacc"][0], "transfer")


    def test_revolut_products_pockets_and_names(self):
        csv_text = ("Type,Product,Started Date,Completed Date,Description,Amount,Fee,Currency,State,Balance\n"
                    "Transfer,Savings,2026-08-26 14:54:48,2026-08-26 14:54:48,To pocket GBP Debts from GBP,40.00,0.00,GBP,COMPLETED,40.00\n"
                    "Transfer,Savings,2026-08-28 09:01:34,2026-08-28 09:01:35,To Example Finance Ltd,-26.27,0.00,GBP,COMPLETED,13.73\n"
                    "Topup,Current,2026-08-10 21:48:29,2026-08-10 21:48:31,Apple Pay top-up by *1234,10.00,0.00,GBP,COMPLETED,10.00\n"
                    "Transfer,Current,2026-08-18 13:31:20,2026-08-18 13:31:21,To Mr Test Person,-10.00,0.00,GBP,COMPLETED,0.00\n")
        rows = M.parse_csv_text(csv_text)
        self.assertTrue(all(r["balance_pence"] is None for r in rows))
        self.assertEqual(rows[0]["date"], "2026-08-10")
        M.import_rows(self.con, "bank", rows, "r.csv", "csv", OWN)
        got = {t["payee_clean"]: t["lane"] for t in M.list_tx(self.con)}
        self.assertEqual(got["Example Finance"], "personal")
        self.assertEqual(got["Test Person"], "transfer")
        self.assertEqual(got["Apple Pay top-up by *1234"], "transfer")
        self.assertEqual(got["pocket GBP Debts from GBP"], "transfer")


    def test_anchor_with_newest_first_rows(self):
        rows = [{"date": "2026-11-02", "pence": -300, "payee_raw": "B", "type": "", "balance_pence": 700},
                {"date": "2026-11-02", "pence": -200, "payee_raw": "A", "type": "", "balance_pence": 1000}]
        M.import_rows(self.con, "bank", rows, "n.csv", "csv", OWN)
        self.assertEqual(M.reconcile_preview(self.con, "bank", "2026-11-30")["anchor_pence"], 1200)


    def test_tide_pdf_text_direction_from_balance(self):
        text = """Tide Platform Limited
Statement for: 1 Aug 2026 - 28 Nov 2026
Transactions
Date Transaction type Details Paid in (£) Paid out (£) Balance (£)
23 Nov 2026 Domestic Transfer A Person / ref: TopUp 2.00 0.89
13 Nov 2026 Card Transaction
Bus Co - Coach Station,
BIRMINGHAM
Fee (£): 0.00
Tide Card: **** **** **** 1234
3.00 -1.11
10 Nov 2026 Own Account Transfer Savings account 1.89 1.89
9 Nov 2026 Own Account Transfer Savings account 0.06 0.00
0.06
3.89
3.06
0.89
Balance (£) on 1 Aug 2026
Total paid in (£)
Total paid out (£)
Balance (£) on 28 Nov 2026"""
        rows = M.parse_tide_pdf_text(text)
        self.assertEqual([r["pence"] for r in rows], [-6, 189, -300, 200])
        self.assertEqual(rows[2]["payee_raw"], "Bus Co")
        self.assertEqual(rows[1]["payee_raw"], "Savings account")


    def test_tide_savings_statement_with_interest_line(self):
        text = """Tide Instant Saver Account Statement
Transactions
Date Transaction type Details Paid in (£) Paid out (£) Balance (£)
1 Aug 2026 Interest Interest Receipt 0.01 4.13
4.12
0.01
0.00
0.01
4.13
Balance (£) on 1 Aug 2026
Total paid in (£)"""
        rows = M.parse_tide_pdf_text(text)
        self.assertEqual([(r["pence"], r["balance_pence"]) for r in rows], [(1, 413)])


if __name__ == "__main__":
    unittest.main()
