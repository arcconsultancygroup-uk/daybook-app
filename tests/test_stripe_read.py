"""Payout reads are verified with a local fixture and no network credentials."""
import io
import json
from pathlib import Path
import sys
from unittest import TestCase

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import stripe_read


class StripeReadTests(TestCase):
    def test_restricted_get_returns_selected_payout_fields(self):
        def mock(request, timeout):
            self.assertEqual(request.get_method(), "GET")
            self.assertEqual(request.full_url, "https://api.stripe.com/v1/payouts?limit=10")
            self.assertEqual(request.get_header("Authorization"), "Bearer rk_test_example")
            row = dict(id="po_example", amount=12300, currency="gbp", arrival_date=1,
                       status="paid", livemode=False, destination="private")
            return io.BytesIO(json.dumps({"data":[row]}).encode())
        result = stripe_read.recent_payouts("example", lambda venture: "rk_test_example", mock)
        self.assertEqual(result["mode"], "test")
        self.assertNotIn("destination", result["payouts"][0])

    def test_missing_key_and_full_secret(self):
        self.assertFalse(stripe_read.recent_payouts("example", lambda venture: "")["configured"])
        with self.assertRaises(ValueError):
            stripe_read.recent_payouts("example", lambda venture: "sk_live_example")
