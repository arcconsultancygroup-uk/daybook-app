"""Regression coverage for recurring-payment evidence and local review."""
from datetime import date
from pathlib import Path
from tempfile import TemporaryDirectory
import sys
from unittest import TestCase

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import core
import daily
import recurring


class RecurringTests(TestCase):
    def test_schedules_patterns_and_review_keep_venture_and_evidence(self):
        config = core.read_config(Path(core.__file__).with_name("example") / "config.json")
        with TemporaryDirectory() as directory:
            con = core.connect(Path(directory) / "test.sqlite3")
            core.load_config(con, config)
            daily.init(con)
            for merchant, amount, account in (("Spotify", -1299, "studio-acc"), ("Rent", -60000, "current")):
                rows = [dict(date=day, pence=amount, payee_raw=merchant, type="", balance_pence=None)
                        for day in ("2026-09-01", "2026-10-01", "2026-11-01")]
                core.import_rows(con, account, rows, merchant + ".csv", "csv", [])
            items = recurring.payload(con, config, date(2026, 11, 30))
            self.assertEqual(len(items), 2)
            rent, music = items
            self.assertEqual((rent["priority"], rent["source"]), ("Protect", "Scheduled · day 1"))
            self.assertEqual((music["venture"], music["yearly"], music["count"]), ("studio", 15588, 3))
            self.assertEqual(music["priority"], "Review")
            recurring.save(con, config, dict(id=music["id"], priority="Maintain", action="Reduce", target=900, confirmed=True))
            reviewed = recurring.payload(con, config, date(2026, 11, 30))[1]
            self.assertEqual((reviewed["review"]["target"], reviewed["review"]["priority"]), (900, "Maintain"))
            self.assertTrue(reviewed["review"]["confirmed"])
            recurring.save(con, config, dict(manual=True, name="Weekly service", account="coop-acc", cadence="Weekly", pence=1000))
            self.assertEqual(recurring.payload(con, config)[-1]["yearly"], 52000)
            con.close()
