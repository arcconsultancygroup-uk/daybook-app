"""Fictional ledger and local model fixtures."""
from contextlib import closing
from datetime import date
from pathlib import Path
import unittest
from unittest.mock import patch

import core
import daily
import ledger_view


class LedgerViewTests(unittest.TestCase):
    def test_month_filter_does_not_change_statement_totals(self):
        with closing(core.connect(Path(":memory:"))) as con:
            daily.init(con)
            core.load_config(con, {"accounts":[{"id":"cash","name":"Example account","owner":"you"}]})
            csv = "Date,Description,Amount,Balance\n01/10/2026,Old item,-2.00,98.00\n01/11/2026,Receipt,10.00,108.00\n05/11/2026,Shop,-3.00,105.00\n"
            core.import_rows(con, "cash", core.parse_csv_text(csv), "fiction.csv", "csv", [])
            month = ledger_view.ledger(con, "cash")
            self.assertEqual((month["month"], month["credits"], month["debits"]), ("2026-11", 1000, 300))
            self.assertEqual([r["filename"] for r in month["rows"]], ["fiction.csv", "fiction.csv"])
            facts = ledger_view.evidence(con, {"accounts":[]}, "account:cash", "month")
            self.assertEqual((facts["transaction_count"], facts["net"]), (2, 7))

    def test_model_uses_only_loopback_and_returns_evidence(self):
        facts = {"net": 7, "start": date(2026, 11, 1).isoformat()}
        with patch("ledger_view.http.client.HTTPConnection") as connect:
            client = connect.return_value
            response = client.getresponse.return_value
            response.status = 200
            response.read.return_value = b'{"message":{"content":"Net movement was seven pounds."}}'
            answer = ledger_view.ask("What came in?", facts)
            connect.assert_called_once_with("127.0.0.1", 11434, timeout=120)
            self.assertEqual(answer["evidence"], facts)
            self.assertEqual(client.request.call_args.args[:2], ("POST", "/api/chat"))
            client.close.assert_called_once()
