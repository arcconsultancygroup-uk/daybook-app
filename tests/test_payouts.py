"""Tests for Stripe payouts into lanes, and outside-platform lanes on import. Synthetic fixtures only (UNVERIFIED MOCK)."""
import io
import json
import sys
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import core as M  # noqa: E402
import payouts as P  # noqa: E402
import stripe_read  # noqa: E402

CONFIG = {
    "ventures": [{"id": "you", "name": "Personal", "owner": "you"}, {"id": "studio", "name": "Studio", "owner": "sole"},
                 {"id": "side", "name": "Side work", "owner": "sole"}],
    "lanes": [{"id": "personal", "venture": "you", "name": "Everyday"},
              {"id": "studio-work", "venture": "studio", "name": "Client work"},
              {"id": "studio-hire", "venture": "studio", "name": "Kit hire"},
              {"id": "side-sessions", "venture": "side", "name": "Sessions"}],
    "accounts": [{"id": "pay", "name": "Pay-in", "owner": "you", "venture": "studio", "default_lane": "studio-work"}],
    "stripe_accounts": {"studio": {"payout_account": "pay", "default_lane": "studio-work"}, "side": {"account": "studio"}},
}
ARRIVAL = int(datetime(2026, 3, 2, tzinfo=timezone.utc).timestamp())
PAYOUT = {"id": "po_example", "amount": 15420, "currency": "gbp", "arrival_date": ARRIVAL, "status": "paid", "livemode": False}
LINES = [
    {"type": "charge", "amount": 10000, "fee": 170, "net": 9830, "lane_tag": "studio-hire"},
    {"type": "payment", "amount": 6000, "fee": 110, "net": 5890, "lane_tag": "studio-work"},
    {"type": "refund", "amount": -1000, "fee": 0, "net": -1000, "lane_tag": "studio-hire"},
    {"type": "charge", "amount": 700, "fee": 0, "net": 700, "lane_tag": ""},
    {"type": "payout", "amount": -15420, "fee": 0, "net": -15420, "lane_tag": ""},
]


class PayoutTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.con = M.connect(Path(self.tmp.name) / "t.db")
        M.load_config(self.con, CONFIG)
        P.init(self.con)
        csv = "Date,Description,Amount,Balance\n03/03/2026,STRIPE PAYMENTS UK LTD,154.20,154.20\n04/03/2026,Shop,-5.00,149.20\n"
        M.import_rows(self.con, "pay", M.parse_csv_text(csv), "f.csv", "csv", [])

    def tearDown(self):
        self.con.close()
        self.tmp.cleanup()

    def test_split_groups_by_lane_and_balances(self):
        out = P.split(LINES, P.venture_lanes(self.con, CONFIG, "studio"), "studio-work")
        by = {r["lane"]: r for r in out["lanes"]}
        self.assertEqual(out["net"], PAYOUT["amount"])
        self.assertEqual(by["studio-hire"]["gross"], 10000)
        self.assertEqual(by["studio-hire"]["refunds"], -1000)
        self.assertEqual(by["studio-hire"]["fees"], -170)
        self.assertEqual(by["studio-work"]["net"], 5890 + 700)  # the untagged charge falls back
        self.assertEqual(out["untagged"], 1)

    def test_unknown_tag_falls_back_and_is_counted(self):
        out = P.split([{"type": "charge", "amount": 500, "fee": 0, "net": 500, "lane_tag": "elsewhere"}], {"studio-work"}, "studio-work")
        self.assertEqual(out["unknown_tags"], 1)
        self.assertEqual(out["lanes"][0]["lane"], "studio-work")

    def test_sole_trade_ventures_share_one_account(self):
        self.assertEqual(P.stripe_account(CONFIG, "side"), "studio")
        self.assertIn("side-sessions", P.venture_lanes(self.con, CONFIG, "studio"))
        self.assertNotIn("personal", P.venture_lanes(self.con, CONFIG, "side"))
        lines = [{"type": "charge", "amount": 2000, "fee": 0, "net": 2000, "lane_tag": "side-sessions"}]
        self.assertEqual(P.split(lines, P.venture_lanes(self.con, CONFIG, "side"), "studio-work")["lanes"][0]["lane"], "side-sessions")

    def test_match_finds_the_bank_line(self):
        found = P.match(self.con, CONFIG, "studio", PAYOUT)
        self.assertEqual(len(found), 1)
        self.assertEqual(found[0]["pence"], 15420)
        self.assertEqual(P.match(self.con, CONFIG, "studio", dict(PAYOUT, amount=999)), [])

    def test_confirm_records_split_and_lane_totals(self):
        prev = P.preview(self.con, CONFIG, "studio", PAYOUT, LINES)
        self.assertTrue(prev["balanced"])
        self.assertEqual(prev["default_lane"], "studio-work")
        tx = prev["matches"][0]["id"]
        P.confirm(self.con, CONFIG, "studio", PAYOUT["id"], tx, prev["lanes"])
        row = self.con.execute("SELECT lane, note FROM transactions WHERE id=?", (tx,)).fetchone()
        self.assertEqual(row["lane"], "studio-hire")
        self.assertIn("po_example", row["note"])
        totals = {r["lane"]: r for r in P.lane_totals(self.con, "studio")}
        self.assertEqual(P.lane_totals(self.con, "side"), [])
        self.assertEqual(totals["studio-hire"]["net"], 8830)
        self.assertEqual(sum(r["net"] for r in totals.values()), 15420)
        P.confirm(self.con, CONFIG, "studio", PAYOUT["id"], tx, prev["lanes"])  # recording again replaces, never doubles
        self.assertEqual(sum(r["net"] for r in P.lane_totals(self.con, "studio")), 15420)
        self.assertEqual(P.match(self.con, CONFIG, "studio", PAYOUT)[0]["split_by"], "po_example")

    def test_transaction_feed_only_attaches_confirmed_splits(self):
        preview = P.preview(self.con, CONFIG, "studio", PAYOUT, LINES)
        self.assertTrue(all("splits" not in row for row in P.transactions_with_splits(self.con)))
        tx = preview["matches"][0]["id"]
        P.confirm(self.con, CONFIG, "studio", PAYOUT["id"], tx, preview["lanes"])
        bank, = [row for row in P.transactions_with_splits(self.con) if "splits" in row]
        self.assertEqual(bank["id"], tx)
        self.assertEqual([(p["lane"], p["gross"], p["fees"], p["refunds"], p["net"])
                          for p in bank["splits"]], [("studio-hire", 10000, -170, -1000, 8830),
                                                    ("studio-work", 6700, -110, 0, 6590)])

    def test_analysis_receipts_replace_bank_credit_with_confirmed_parts(self):
        prev = P.preview(self.con, CONFIG, "studio", PAYOUT, LINES)
        self.assertEqual(sum(r["net"] for r in P.receipt_totals(self.con)), 15420)
        P.confirm(self.con, CONFIG, "studio", PAYOUT["id"], prev["matches"][0]["id"], prev["lanes"])
        csv = "Date,Description,Amount,Balance\n05/03/2026,Example receipt,5.00,154.20\n"
        M.import_rows(self.con, "pay", M.parse_csv_text(csv), "extra.csv", "csv", [])
        parts = P.receipt_totals(self.con, "pay", "2026-03-03", "2026-03-03")
        self.assertEqual({r["lane"]: r["net"] for r in parts}, {"studio-hire": 8830, "studio-work": 6590})
        self.assertEqual(sum(r["net"] for r in P.receipt_totals(self.con)), 15920)
        self.assertEqual(P.receipt_totals(self.con, "elsewhere"), [])
        self.assertEqual(P.receipt_totals(self.con, start="2026-03-06"), [])

    def test_routing_shares_use_confirmed_venture_receipts_only(self):
        import daily
        from datetime import date
        daily.init(self.con)
        end = date(2026, 4, 1)
        self.assertEqual(P.receipt_plan(self.con, "studio", end)["received"], 0)
        parts = P.preview(self.con, CONFIG, "studio", PAYOUT, LINES)
        parts["lanes"][1]["lane"] = "side-sessions"
        P.confirm(self.con, CONFIG, "studio", PAYOUT["id"], parts["matches"][0]["id"], parts["lanes"])
        shares = dict(tax=3333, costs=3333, owner=3334, growth=0)
        P.save_shares(self.con, "studio", shares)
        with self.assertRaises(ValueError):
            P.save_shares(self.con, "studio", dict(shares, tax=12))
        plan = P.receipt_plan(self.con, "studio", end)
        self.assertEqual((plan["received"], sum(plan["amounts"].values())), (8830, 8830))
        self.assertEqual(P.receipt_plan(self.con, "side", end)["received"], 6590)
        self.assertEqual(P.receipt_plan(self.con, "studio", date(2026, 4, 2))["received"], 0)
        self.assertIsNone(P.receipt_plan(self.con, "side", end)["shares"])

    def test_director_loans_and_own_money_are_not_receipts(self):
        csv = "Date,Description,Amount,Balance\n07/03/2026,Owner loan,50.00,204.20\n"
        M.import_rows(self.con, "pay", M.parse_csv_text(csv), "dl.csv", "csv", [])
        self.con.execute("UPDATE transactions SET category=\"Director's loan in\" WHERE payee_raw='Owner loan'")
        self.assertEqual(sum(r["net"] for r in P.receipt_totals(self.con)), 15420)

    def test_venture_cards_count_split_shares_once(self):
        prev = P.preview(self.con, CONFIG, "studio", PAYOUT, LINES)
        P.confirm(self.con, CONFIG, "studio", PAYOUT["id"], prev["matches"][0]["id"], prev["lanes"])
        counts = M.state(self.con)["lane_counts"]
        self.assertEqual(counts["studio-hire"]["in"], 8830)
        self.assertEqual(counts["studio-work"]["in"], 6590)
        self.assertEqual(sum(c["in"] for c in counts.values()), 15420)

    def test_confirm_refuses_a_split_that_does_not_add_up(self):
        tx = P.match(self.con, CONFIG, "studio", PAYOUT)[0]["id"]
        with self.assertRaises(ValueError):
            P.confirm(self.con, CONFIG, "studio", PAYOUT["id"], tx, [{"lane": "studio-work", "net": 100}])
        with self.assertRaises(ValueError):
            P.confirm(self.con, CONFIG, "studio", PAYOUT["id"], tx, [{"lane": "personal", "net": 15420}])

    def test_platform_lane_on_import(self):
        csv = "Date,Description,Amount,Balance\n05/03/2026,EXAMPLEHIRE PAYOUT,40.00,189.20\n06/03/2026,EXAMPLEHIRE FEE,-4.00,185.20\n"
        M.import_rows(self.con, "pay", M.parse_csv_text(csv), "g.csv", "csv", [], platform_lanes={"examplehire": "studio-hire"})
        rows = {r["pence"]: r for r in self.con.execute("SELECT pence, lane, suggested_by FROM transactions WHERE payee_raw LIKE 'EXAMPLEHIRE%'")}
        self.assertEqual((rows[4000]["lane"], rows[4000]["suggested_by"]), ("studio-hire", "platform"))
        self.assertEqual(rows[-400]["suggested_by"], "account")  # money out is not the platform paying you


class PayoutLinesReadTests(unittest.TestCase):
    def test_reads_lines_with_lane_tags_read_only(self):
        def mock(request, timeout):
            self.assertEqual(request.get_method(), "GET")
            self.assertIn("balance_transactions?payout=po_example", request.full_url)
            data = [dict(id="txn_1", type="charge", amount=500, fee=20, net=480, currency="gbp", created=1,
                         source={"metadata": {}, "payment_intent": {"metadata": {"daybook_lane": "studio-hire"}}}),
                    dict(id="txn_2", type="charge", amount=300, fee=10, net=290, currency="gbp", created=1,
                         source={"metadata": {"daybook_lane": "studio-work"}, "payment_intent": None})]
            return io.BytesIO(json.dumps({"data": data}).encode())
        rows = stripe_read.payout_lines("studio", "po_example", lambda v: "rk_test_example", mock)
        self.assertEqual([r["lane_tag"] for r in rows], ["studio-hire", "studio-work"])
        self.assertNotIn("source", rows[0])

    def test_refuses_bad_ids_and_missing_keys(self):
        with self.assertRaises(ValueError):
            stripe_read.payout_lines("studio", "../charges", lambda v: "rk_test_example")
        with self.assertRaises(ValueError):
            stripe_read.payout_lines("studio", "po_example", lambda v: "")


if __name__ == "__main__":
    unittest.main()
