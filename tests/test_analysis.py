import json
import tempfile
import unittest
from pathlib import Path

import analysis as A
import core as M
import daily as D


def _setup():
    tmp = tempfile.TemporaryDirectory()
    root = Path(tmp.name)
    con = M.connect(root / "daybook.sqlite3")
    D.init(con)
    cfg = json.loads((Path(__file__).resolve().parent.parent / "example" / "config.json").read_text())
    M.load_config(con, cfg)
    return tmp, con, cfg


def _row(d: str, pence: int, payee: str, kind: str = "DEB") -> dict:
    return {"date": d, "pence": pence, "payee_raw": payee, "type": kind, "balance_pence": None}


class AnalysisTests(unittest.TestCase):
    def test_period_aggregates_exclude_transfers_and_owner_company(self):
        tmp, con, cfg = _setup()
        try:
            # October 2026 (prior month)
            M.import_rows(con, "current", [
                _row("2026-10-05", 200000, "Employer", "BACS"),
                _row("2026-10-10", -50000, "Corner Shop", "DEB"),
            ], "oct.csv", "csv", ["Sam Example"])
            # November 2026 (latest month, partial to 15th)
            M.import_rows(con, "current", [
                _row("2026-11-01", 220000, "Employer", "BACS"),
                _row("2026-11-05", -65000, "Corner Shop", "DEB"),
                _row("2026-11-07", -20000, "Transfer to Studio", "TFR"),
                _row("2026-11-15", -15000, "Co Loan", "FPO"),
            ], "nov.csv", "csv", ["Sam Example"])
            # Tag categories
            rows = M.list_tx(con, limit=20)
            for r in rows:
                if r["payee_clean"] == "Corner Shop":
                    M.update_tx(con, r["id"], {"category": "Food and shopping", "status": "checked"})
                elif r["payee_clean"] == "Studio":
                    M.update_tx(con, r["id"], {"lane": "transfer", "category": "Transfer between own accounts", "status": "checked"})
                elif r["payee_clean"] == "Co Loan":
                    M.update_tx(con, r["id"], {"category": "Director's loan out", "status": "checked"})

            ov = A.overview(con, cfg, scope="personal", period="month")
            self.assertEqual(ov["window"]["start"], "2026-11-01")
            self.assertEqual(ov["window"]["end"], "2026-11-15")
            self.assertTrue(ov["window"]["partial"])
            self.assertEqual(ov["current"]["money_in_pence"], 220000)
            self.assertEqual(ov["current"]["money_out_pence"], 65000)
            self.assertEqual(ov["current"]["net_pence"], 155000)
            self.assertEqual(ov["current"]["transfers_pence"], 20000)
            self.assertEqual(ov["current"]["owner_company_pence"], -15000)
            self.assertTrue(ov["comparison_available"])
            self.assertEqual(ov["changes"][0]["category"], "Food and shopping")
            self.assertEqual(ov["changes"][0]["delta_pence"], 15000)
        finally:
            con.close()
            tmp.cleanup()

    def test_period_coverage_uses_window_and_reconciliation(self):
        tmp, con, cfg = _setup()
        try:
            rows = [
                dict(_row("2026-10-01", -100, "First shop"), balance_pence=900),
                dict(_row("2026-11-15", -200, "Second shop"), balance_pence=700),
            ]
            M.import_rows(con, "current", rows, "statement.csv", "csv", [])
            for row in M.list_tx(con):
                M.update_tx(con, row["id"], {"status": "checked"})
            self.assertTrue(M.reconcile_lock(con, "current", "2026-10-15", 900)["locked"])
            M.import_rows(con, "studio-acc", [_row("2026-11-09", -1000, "Studio supplies")], "studio.csv", "csv", [])

            overview = A.overview(con, cfg, scope="all", period="month")
            current, prior = overview["coverage"]["current"], overview["coverage"]["previous"]
            self.assertEqual((current["start"], current["end"]), ("2026-11-01", "2026-11-15"))
            self.assertEqual((current["reconciled_count"], current["missing_count"], current["open_count"]), (0, 1, 1))
            self.assertEqual((prior["start"], prior["end"]), ("2026-10-01", "2026-10-15"))
            self.assertEqual((prior["reconciled_count"], prior["missing_count"], prior["open_count"]), (1, 2, 0))
            self.assertFalse(overview["comparison_reconciled"])

            self.assertTrue(M.reconcile_lock(con, "current", "2026-11-15", 700)["locked"])
            personal = A.overview(con, cfg, scope="personal", period="month")
            self.assertTrue(personal["comparison_reconciled"])
            M.import_rows(con, "current", [_row("2026-11-10", -50, "Late bank line")], "late.csv", "csv", [])
            self.assertFalse(A.overview(con, cfg, scope="personal", period="month")["comparison_reconciled"])
        finally:
            con.close()
            tmp.cleanup()

    def test_budget_actual_uses_personal_month_and_classified_bank_lines(self):
        tmp, con, cfg = _setup()
        try:
            self.assertIsNone(A.budget_actual(con)["coverage"])
            movements = [
                ("Salary", 120000, "Salary from the company"),
                ("Electricity", -4800, "Bills"),
                ("Corner Shop", -6400, "Food and shopping"),
                ("Lender", -3600, "Debt payment"),
                ("Needs review", -175, ""),
                ("Own savings", -9000, "Transfer between own accounts"),
                ("Loan", 60000, "Director's loan in"),
            ]
            M.import_rows(con, "current", [_row("2026-11-10", value, name) for name, value, _ in movements], "personal.csv", "csv", [])
            categories = {name: category for name, _, category in movements}
            for row in M.list_tx(con):
                M.update_tx(con, row["id"], {"category": categories[row["payee_raw"]]})
            M.import_rows(con, "studio-acc", [_row("2026-11-19", 200000, "Studio sale"),
                                            _row("2026-12-01", -80000, "Studio supplier")], "studio.csv", "csv", [])
            A.save_budget(con, cfg, {"items": {"housing": None, "wages": 130000, "utilities": 5000, "food": 6000}})
            overview = A.overview(con, cfg, scope="venture:studio", period="all")
            actual = overview["budget_actual"]
            self.assertEqual(actual["tiers"], {"income": 120000, "fixed": 4800, "flexible": 6400, "commitments": 3600})
            self.assertEqual(actual["uncategorised_pence"], 175)
            self.assertEqual((actual["window"]["start"], actual["window"]["end"]), ("2026-11-01", "2026-11-10"))
            self.assertIsNone(overview["budget"]["items"]["housing"])
            self.assertEqual(overview["budget"]["items"]["food"], 6000)
        finally:
            con.close()
            tmp.cleanup()

    def test_housing_lha_direct_vs_tenant_and_full_cover(self):
        tmp, con, _ = _setup()
        try:
            # Partial cover direct to landlord: rent 800, LHA 650 -> element 650, top-up 150
            h1 = A.save_housing(con, {
                "contract_rent_pence": 80000,
                "lha_rate_pence": 65000,
                "deductions_pence": 0,
                "payment_route": "direct_to_landlord",
                "effective_from": "2026-11-01",
                "source_note": "UC journal",
            })
            self.assertEqual(h1["housing_element_pence"], 65000)
            self.assertEqual(h1["tenant_topup_pence"], 15000)
            self.assertEqual(h1["bank_rent_due_pence"], 15000)

            # Revision preserves history; full cover with unknown award creates £0 bank due
            h2 = A.save_housing(con, {
                "contract_rent_pence": 65000,
                "lha_rate_pence": None,
                "full_cover_reported": True,
                "payment_route": "direct_to_landlord",
                "effective_from": "2026-12-01",
                "source_note": "Provider letter",
            })
            self.assertIsNone(h2["housing_element_pence"])
            self.assertEqual(h2["bank_rent_due_pence"], 0)
            self.assertEqual(h2["status_label"], "Covered through provider")
            hist = D.get_setting(con, "housing-history")
            self.assertEqual(len(hist), 1)
            self.assertEqual(hist[0]["bank_rent_due_pence"], 15000)
        finally:
            con.close()
            tmp.cleanup()

    def test_budget_calculator_seeds_housing_and_computes_surplus(self):
        tmp, con, cfg = _setup()
        try:
            A.save_housing(con, {
                "contract_rent_pence": 80000,
                "lha_rate_pence": 65000,
                "payment_route": "direct_to_landlord",
            })
            suggested = A.get_budget(con, cfg)
            self.assertFalse(suggested["saved"])
            self.assertEqual(suggested["items"]["housing"], 15000)

            saved = A.save_budget(con, cfg, {
                "items": {
                    "wages": 180000,
                    "universal_credit": 40000,
                    "housing": 15000,
                    "council_tax": 12000,
                    "utilities": 15000,
                    "food": 30000,
                    "debt_minimums": 10000,
                }
            })
            self.assertTrue(saved["saved"])
            self.assertEqual(saved["total_income_pence"], 220000)
            self.assertEqual(saved["total_outgoings_pence"], 82000)
            self.assertEqual(saved["surplus_or_shortfall_pence"], 138000)
        finally:
            con.close()
            tmp.cleanup()

    def test_unknown_housing_and_reported_cover(self):
        tmp, con, cfg = _setup()
        try:
            for rent in (None, 80000):
                h = A.save_housing(con, {"contract_rent_pence": rent, "payment_route": "direct_to_landlord"})
                self.assertIsNone(h["bank_rent_due_pence"])
                self.assertIsNone(A.get_budget(con, cfg)["surplus_or_shortfall_pence"])
            h = A.save_housing(con, {"full_cover_reported": True, "payment_route": "direct_to_landlord"})
            self.assertIsNone(h["contract_rent_pence"])
            self.assertEqual(A.get_budget(con, cfg)["items"]["housing"], 0)
            h = A.save_housing(con, {"full_cover_reported": True, "payment_route": "to_tenant", "contract_rent_pence": 80000})
            self.assertEqual(h["bank_rent_due_pence"], 80000)
        finally:
            con.close()
            tmp.cleanup()

    def test_list_tx_date_and_category_drillthrough(self):
        tmp, con, _ = _setup()
        try:
            M.import_rows(con, "current", [
                _row("2026-10-05", -1200, "Cafe", "DEB"),
                _row("2026-11-05", -2400, "Cafe", "DEB"),
            ], "mix.csv", "csv", ["Sam Example"])
            for r in M.list_tx(con, limit=10):
                M.update_tx(con, r["id"], {"category": "Food and shopping"})
            nov = M.list_tx(con, start="2026-11-01", end="2026-11-30", category="Food and shopping")
            self.assertEqual(len(nov), 1)
            self.assertEqual(nov[0]["pence"], -2400)
        finally:
            con.close()
            tmp.cleanup()
