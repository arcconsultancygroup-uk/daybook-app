"""Month boundaries, statement evidence, and forward-only calendar projections."""
from datetime import date
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

import core
import daily
import recurring
import spending_calendar as cal


class SpendingCalendarTests(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.con = core.connect(Path(temp.name) / "test.sqlite3")
        self.addCleanup(self.con.close)
        self.config = core.read_config(Path(core.__file__).resolve().parent / "example" / "config.json")
        self.config["due"] = [
            {"day": 31, "pence": -1200, "label": "Storage", "account": "current"},
            {"date": "2028-02-10", "pence": -4000, "label": "Visit", "account": "studio-acc"},
        ]
        core.load_config(self.con, self.config)
        daily.init(self.con)
        self.today = date(2028, 1, 31)

    def post(self, day, label, amount, account="current"):
        row = dict(date=day, payee_raw=label, pence=amount, type="", balance_pence=None)
        core.import_rows(self.con, account, [row], "fixture.csv", "csv", [])

    def test_booked_schedule_is_not_forecast_today_and_unknown_month_is_empty(self):
        self.post("2028-01-31", "Storage", -1200)
        self.post("2028-01-31", "Deposit", 8000)
        january = cal.month(self.con, self.config, "2028-01", today=self.today)
        self.assertEqual([(r["kind"], r["amount"]) for r in january["records"]], [("spent",1200),("income",8000)])
        feb = cal.month(self.con, self.config, "2028-02", "current", self.today)
        self.assertEqual((feb["days"], feb["offset"]), (29,1))
        self.assertEqual([(r["kind"],r["day"],r["amount"]) for r in feb["records"]], [("forecast","2028-02-29",1200)])
        self.assertEqual(cal.month(self.con,self.config,"2029-02",today=self.today)["records"], [])

    def test_only_confirmed_dated_patterns_forecast(self):
        for day in ("2028-01-15","2028-01-22","2028-01-29"):
            self.post(day, "Practice room", -700, "studio-acc")
        def predicted():
            return [r for r in cal.month(self.con,self.config,"2028-02","studio-acc",self.today)["records"] if r["name"]=="Practice room"]
        self.assertEqual(predicted(),[])
        item = next(i for i in recurring.payload(self.con,self.config,self.today) if i["name"]=="Practice room")
        recurring.save(self.con,self.config,dict(id=item["id"], action="Keep",confirmed=True))
        self.assertEqual([r["day"] for r in predicted()], ["2028-02-05","2028-02-12","2028-02-19","2028-02-26"])
        recurring.save(self.con,self.config,dict(id=item["id"],action="Ended",confirmed=True))
        self.assertEqual(predicted(),[])
