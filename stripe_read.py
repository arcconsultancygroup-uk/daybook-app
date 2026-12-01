"""User-initiated, restricted Stripe reads; secrets stay on this Mac.

Read only: payouts and the balance transactions inside one payout. The key is a restricted key
(rk_...) kept in the macOS Keychain under service "Daybook Stripe", account = venture id.
"""
import json
import re
import subprocess
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import HTTPRedirectHandler, Request, build_opener

SERVICE = "Daybook Stripe"
API = "https://api.stripe.com/v1/"
FIELDS = ("id", "amount", "currency", "arrival_date", "status", "livemode")
LINE_FIELDS = ("id", "type", "amount", "fee", "net", "currency", "created")


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


def _key(venture, load_key=None) -> str:
    if load_key is None:
        result = subprocess.run(["security", "find-generic-password", "-s", SERVICE, "-a", venture, "-w"],
                                capture_output=True, text=True, timeout=4)
        key = result.stdout.strip() if result.returncode == 0 else ""
    else:
        key = load_key(venture)
    if key and re.fullmatch(r"rk_(test|live)_[A-Za-z0-9]+", key) is None:
        raise ValueError("Daybook needs a restricted Stripe key in Keychain.")
    return key


def _get(key, path, open_request=None) -> dict:
    request = Request(API + path, headers={"Authorization": "Bearer " + key}, method="GET")
    try:
        with (open_request or build_opener(NoRedirect()).open)(request, timeout=8) as response:
            return json.load(response)
    except HTTPError as exc:
        raise ValueError("Stripe rejected the request. Check the key and its read permissions (Payouts and Balance: Read).") from exc
    except (URLError, TimeoutError, ValueError, KeyError) as exc:
        raise ValueError("Stripe could not be read. Try again when Stripe is reachable.") from exc


def recent_payouts(venture, load_key=None, open_request=None):
    key = _key(venture, load_key)
    if key == "":
        return {"configured": False, "payouts": []}
    payouts = _get(key, "payouts?limit=10", open_request)["data"]
    rows = [{field: row[field] for field in FIELDS} for row in payouts if all(field in row for field in FIELDS)]
    return {"configured": True, "payouts": rows, "mode": "live" if key.startswith("rk_live_") else "test"}


def _lane_tag(source) -> str:
    """The daybook_lane tag on the charge, or on its payment intent (payment links set it there)."""
    if isinstance(source, dict) is False:
        return ""
    tag = (source.get("metadata") or {}).get("daybook_lane", "")
    intent = source.get("payment_intent")
    if tag == "" and isinstance(intent, dict):
        tag = (intent.get("metadata") or {}).get("daybook_lane", "")
    return tag.strip()


def payout_lines(venture, payout_id, load_key=None, open_request=None) -> list[dict]:
    """Every balance transaction paid out in one payout, with its lane tag. Up to 100 lines."""
    if re.fullmatch(r"po_[A-Za-z0-9]+", payout_id or "") is None:
        raise ValueError("That is not a Stripe payout id.")
    key = _key(venture, load_key)
    if key == "":
        raise ValueError("No restricted Stripe key is set up for this venture on this Mac.")
    query = urlencode([("payout", payout_id), ("limit", "100"),
                       ("expand[]", "data.source"), ("expand[]", "data.source.payment_intent")])
    data = _get(key, "balance_transactions?" + query, open_request)["data"]
    rows = []
    for row in data:
        if all(field in row for field in LINE_FIELDS):
            line = {field: row[field] for field in LINE_FIELDS}
            line["lane_tag"] = _lane_tag(row.get("source"))
            rows.append(line)
    return rows
