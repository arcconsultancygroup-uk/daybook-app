"""Tests for the first-run starter file. Synthetic fixtures only (UNVERIFIED MOCK)."""
import json
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import core as M  # noqa: E402
import daily as D  # noqa: E402
import starter as S  # noqa: E402

FULL = {"format": "daybook-starter", "version": 1, "created": "2026-12-01", "answers": {
    "name": "Robin", "check_in": "evening", "banks": ["monzo", "tide", "monzo", "hsbc-made-up"],
    "money_shape": "me_sole_company", "home": "rent", "goals": ["tax", "debts", "save", "overdraft"],
    "debts": "few", "platform": "mac", "wishes": ["bank_feeds"], "balance": 123456, "account_number": "99887766"}}


class StarterTests(unittest.TestCase):
    def test_only_known_answers_survive(self):
        a = S.read_answers(FULL)
        self.assertEqual(a["banks"], ["monzo", "tide"])
        self.assertEqual(a["goals"], ["tax", "debts", "save"])  # at most three
        self.assertEqual(set(a), {"name", "check_in", "banks", "money_shape", "home", "goals", "debts", "platform"})

    def test_rejects_other_files(self):
        with self.assertRaises(ValueError):
            S.read_answers({"accounts": []})
        with self.assertRaises(ValueError):
            S.read_answers({"format": "daybook-starter", "version": 99, "answers": {}})

    def test_name_is_trimmed_and_printable(self):
        a = S.read_answers({"format": "daybook-starter", "version": 1, "answers": {"name": "  Ro\x00bin" + "x" * 80}})
        self.assertEqual(a["name"], ("Robin" + "x" * 80)[:40])

    def test_config_keeps_company_money_apart(self):
        c = S.build_config(S.read_answers(FULL))
        owners = {v["id"]: v["owner"] for v in c["ventures"]}
        self.assertEqual(owners, {"you": "you", "work": "sole", "company": "company"})
        company = [a for a in c["accounts"] if a["venture"] == "company"]
        self.assertEqual([a["owner"] for a in company], ["company"])
        lane_ids = {l["id"] for l in c["lanes"]}
        for a in c["accounts"]:
            self.assertIn(a["default_lane"], lane_ids)
        self.assertIn("debt", lane_ids)

    def test_goals_become_moves_and_lesson_tracks(self):
        c = S.build_config(S.read_answers(FULL))
        ids = [m["id"] for m in c["moves"]]
        self.assertEqual(ids[0], "s-import")
        self.assertIn("s-tax", ids)
        self.assertIn("s-home", ids)
        self.assertEqual(len(ids), len(set(ids)))
        self.assertEqual(c["preferences"]["lesson_tracks"][:2], ["Tax", "Bookkeeping"])

    def test_no_money_figures_from_the_file(self):
        text = json.dumps(S.build_config(S.read_answers(FULL)))
        self.assertNotIn("123456", text)
        self.assertNotIn("99887766", text)

    def test_blank_setup_has_one_account(self):
        c = S.blank_config()
        self.assertEqual(len(c["accounts"]), 1)
        self.assertEqual(c["owner_name"], "")

    def test_prepare_never_overwrites(self):
        with tempfile.TemporaryDirectory() as tmp:
            data = Path(tmp) / "Daybook"
            sf = Path(tmp) / "daybook-starter.json"
            sf.write_text(json.dumps(FULL))
            self.assertEqual(S.prepare_data_dir(data, sf), "created from your starter file")
            first = (data / "config.json").read_text()
            self.assertIn("existing", S.prepare_data_dir(data, sf))
            self.assertEqual((data / "config.json").read_text(), first)

    def test_generated_config_runs_the_daily_layer(self):
        with tempfile.TemporaryDirectory() as tmp:
            config = S.build_config(S.read_answers(FULL))
            con = M.connect(Path(tmp) / "t.db")
            M.load_config(con, config)
            D.init(con)
            lessons = [{"id": "a", "track": "Behaviour", "title": "A", "body": "", "q": "", "options": ["x"], "answer": 0},
                       {"id": "b", "track": "Tax", "title": "B", "body": "", "q": "", "options": ["x"], "answer": 0}]
            p = D.today_payload(con, config, lessons)
            self.assertEqual(len(p["moves"]), len(config["moves"]))
            con.close()

    def test_lesson_focus_prefers_chosen_tracks(self):
        with tempfile.TemporaryDirectory() as tmp:
            con = M.connect(Path(tmp) / "t.db")
            D.init(con)
            lessons = [{"id": f"o{i}", "track": "Other", "title": "", "body": "", "q": "", "options": ["x"], "answer": 0} for i in range(5)]
            lessons.append({"id": "t1", "track": "Tax", "title": "", "body": "", "q": "", "options": ["x"], "answer": 0})
            picks = {D.lesson_of_day(con, lessons, ["Tax"])["id"]}
            self.assertEqual(picks, {"t1"})
            con.close()


if __name__ == "__main__":
    unittest.main()
