"""Forecast seed and statement note behaviour using fictional accounts."""
from datetime import date
from pathlib import Path
from tempfile import TemporaryDirectory
import sys
from unittest import TestCase

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import core
import daily
import planner


class PlannerTests(TestCase):
    def setUp(self):
        self.tmp = TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.con = core.connect(Path(self.tmp.name) / "scenario.sqlite3")
        self.addCleanup(self.con.close)
        self.config = core.read_config(Path(core.__file__).with_name("example") / "config.json")
        core.load_config(self.con,self.config)
        daily.init(self.con)

    def test_schedule_clamps_short_month_and_preserves_incoming(self):
        self.config["due"] = [{"label":"Example debit","day":31,"pence":-1500,"account":"current"},
                              {"label":"Example income","date":"2026-12-15","pence":2500,"account":"current"}]
        data = planner.inputs(self.con,self.config,date(2026,11,29))
        self.assertEqual([(event["date"],event["pence"]) for event in data["events"]],
                         [("2026-11-30",-1500),("2026-12-15",2500),("2026-12-31",-1500),("2027-01-31",-1500)])

    def test_reimport_enriches_blank_notes_without_replacing_edits(self):
        def source(note):
            return core.parse_csv_text("Date,Name,Amount,Notes and #tags\n2026-11-01,Example shop,-5.00," + note + "\n")
        def load(note):
            return core.import_rows(self.con,"current",source(note),"sample.csv","csv",[])
        self.assertEqual(load("")["added"],1)
        second = load("School shoes")
        self.assertEqual((second["added"],second["notes_added"]),(0,1))
        tx = core.list_tx(self.con)[0]
        self.assertEqual(tx["note"],"School shoes")
        core.update_tx(self.con,tx["id"],{"note":""})
        self.assertEqual(load("School shoes")["notes_added"],0)
