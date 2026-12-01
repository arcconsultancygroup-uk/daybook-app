"""Tests for daily. Synthetic fixtures only (UNVERIFIED MOCK)."""
import sys
import tempfile
import unittest
from datetime import date, timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import core as M  # noqa: E402
import daily as D  # noqa: E402

TODAY = date.today().isoformat()
CONFIG = {
    "ventures": [{"id": "you", "name": "Personal", "owner": "you"}],
    "lanes": [{"id": "personal", "venture": "you", "name": "Everyday"}],
    "accounts": [{"id": "bank", "name": "Bank", "owner": "you", "default_lane": "personal",
                  "baseline": {"pence": 1000, "date": "2020-01-01", "src": "Screen"}}],
    "debts": [{"c": "A", "b": 500, "kind": "x", "cover": "yes", "lever": ""}, {"c": "B", "b": 300, "kind": "x", "cover": "no", "lever": ""}],
    "moves": [{"id": "m1", "t": "Do it", "d": "", "xp": 1}],
    "due": [{"label": "Bill", "date": (date.today() + timedelta(days=2)).isoformat(), "pence": -5000, "account": "bank"}],
}
LESSONS = [{"id": "l1", "track": "t", "title": "T", "body": "B", "q": "Q", "options": ["a", "b"], "answer": 0},
           {"id": "l2", "track": "t", "title": "T2", "body": "B", "q": "Q", "options": ["a", "b"], "answer": 1}]


class DailyTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.con = M.connect(Path(self.tmp.name) / "t.db")
        M.load_config(self.con, CONFIG)
        D.init(self.con)

    def tearDown(self):
        self.con.close()
        self.tmp.cleanup()

    def test_checkin_beats_baseline_and_future_statement(self):
        future = (date.today() + timedelta(days=1)).isoformat()
        M.import_rows(self.con, "bank", [{"date": future, "pence": -100, "payee_raw": "Shop", "type": "", "balance_pence": 900}], "f", "csv", [])
        self.assertEqual(D.balances(self.con, CONFIG)[0]["pence"], 900)
        D.checkin(self.con, "open", {"bank": 1234}, "", "")
        self.assertEqual(D.balances(self.con, CONFIG)[0]["pence"], 1234)

    def test_due_flags_shortfall(self):
        up = D.upcoming(CONFIG, D.balances(self.con, CONFIG))
        self.assertTrue(up[0]["short"])

    def test_streak_and_week(self):
        D.checkin(self.con, "open", None, "plan", "")
        st = D.checkin(self.con, "close", None, "noted", "Steady")
        self.assertEqual(st["streak"], 1)
        self.assertTrue(st["week"][-1]["open"] and st["week"][-1]["close"])

    def test_debts_and_status(self):
        D.set_creditor(self.con, "A", "Letter sent", TODAY)
        d = D.debts(self.con, CONFIG)
        self.assertEqual((d["total"], d["yes"], d["no"]), (800, 500, 300))
        self.assertEqual(d["items"][0]["status"], "Letter sent")
        with self.assertRaises(ValueError):
            D.set_creditor(self.con, "A", "Paid by magic", TODAY)

    def test_lesson_stays_for_the_day_once_answered(self):
        l = D.lesson_of_day(self.con, LESSONS)
        D.answer_lesson(self.con, l["id"], False)
        again = D.lesson_of_day(self.con, LESSONS)
        self.assertEqual((again["id"], again["answered_today"], again["last_ok"]), (l["id"], True, 0))


    def test_account_history_merges_sources(self):
        M.import_rows(self.con, "bank", [{"date": "2021-02-01", "pence": -100, "payee_raw": "Shop", "type": "", "balance_pence": 900}], "f", "csv", [])
        D.checkin(self.con, "open", {"bank": 777}, "", "")
        h = D.account_history(self.con, CONFIG)["bank"]
        self.assertEqual(h[0], ("2020-01-01", 1000))
        self.assertEqual(h[-1], (TODAY, 777))
        self.assertIn("bank", D.accounts_payload(self.con, CONFIG)["history"])


if __name__ == "__main__":
    unittest.main()
