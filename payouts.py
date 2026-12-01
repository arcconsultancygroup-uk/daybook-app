"""Stripe payouts into venture lanes.

Stripe pays many payments as one bank credit. Daybook splits a payout into its lanes (from the
daybook_lane tag on each payment), finds the matching bank line, and, once the owner confirms,
records the split against that line. Nothing here moves money; the split is a record.
Design notes: README, sections Routing and Stripe, and Net worth.
"""
from __future__ import annotations

from datetime import date, datetime, timedelta, timezone

import core as M

SCHEMA = """
CREATE TABLE IF NOT EXISTS stripe_splits(
  id INTEGER PRIMARY KEY, payout TEXT, tx TEXT, venture TEXT, lane TEXT,
  gross INTEGER, fees INTEGER, refunds INTEGER, other INTEGER, net INTEGER, lines INTEGER, at TEXT);
"""
SALES = {"charge", "payment"}
REFUNDS = {"refund", "payment_refund", "payment_failure_refund"}
MATCH_DAYS = 3


def init(con) -> None:
    con.executescript(SCHEMA)
    con.commit()


def stripe_account(config: dict, venture: str) -> str:
    """The Stripe account (its Keychain account name) a venture's money goes through. One account per legal
    owner: sole-trade ventures can share one by pointing at it (config stripe_accounts[venture].account)."""
    return ((config.get("stripe_accounts") or {}).get(venture) or {}).get("account", venture)


def _settings(config: dict, venture: str) -> dict:
    return (config.get("stripe_accounts") or {}).get(stripe_account(config, venture)) or {}


def venture_lanes(con, config: dict, venture: str) -> set[str]:
    """Every lane a payment through this venture's Stripe account may carry: the lanes of all ventures sharing it."""
    acct = stripe_account(config, venture)
    sharing = {v["id"] for v in config.get("ventures", []) if stripe_account(config, v["id"]) == acct} | {venture}
    return {r["id"] for r in con.execute(f"SELECT id FROM lanes WHERE venture IN ({','.join('?' * len(sharing))})", tuple(sharing))}


def default_lane(con, config: dict, venture: str) -> str:
    """The lane an untagged payment falls into: the account's default_lane in config, else the venture's first lane."""
    chosen = _settings(config, venture).get("default_lane", "")
    if chosen:
        return chosen
    first = con.execute("SELECT id FROM lanes WHERE venture=? ORDER BY ord LIMIT 1", (venture,)).fetchone()
    return first["id"] if first else ""


def split(lines: list[dict], lanes: set[str], fallback: str) -> dict:
    """Group a payout's balance transactions by lane. Tags that are not one of the venture's lanes
    fall back, and are counted so the owner can fix the tag in Stripe."""
    out: dict[str, dict] = {}
    untagged = unknown = 0
    for line in lines:
        if line["type"] == "payout":
            continue
        tag = line.get("lane_tag", "")
        if tag == "":
            untagged += 1
            lane = fallback
        elif tag in lanes:
            lane = tag
        else:
            unknown += 1
            lane = fallback
        row = out.setdefault(lane, {"lane": lane, "gross": 0, "fees": 0, "refunds": 0, "other": 0, "net": 0, "lines": 0})
        row["lines"] += 1
        row["net"] += line["net"]
        row["fees"] -= line["fee"]
        if line["type"] in SALES:
            row["gross"] += line["amount"]
        elif line["type"] in REFUNDS:
            row["refunds"] += line["amount"]
        else:
            row["other"] += line["amount"]
    rows = sorted(out.values(), key=lambda r: -r["net"])
    return {"lanes": rows, "net": sum(r["net"] for r in rows), "untagged": untagged, "unknown_tags": unknown}


def _arrival(payout: dict) -> date:
    return datetime.fromtimestamp(payout["arrival_date"], tz=timezone.utc).date()


def match(con, config: dict, venture: str, payout: dict) -> list[dict]:
    """Bank lines that could be this payout: same amount, from Stripe, within three days of arrival.
    The payout account in config (stripe_accounts[venture].payout_account) is searched first."""
    if payout.get("currency", "gbp").lower() != "gbp":
        return []
    start = _arrival(payout) - timedelta(days=1)
    end = _arrival(payout) + timedelta(days=MATCH_DAYS)
    rows = [dict(r) for r in con.execute(
        "SELECT t.id, t.account, t.date, t.pence, t.payee_clean, t.lane, t.status, a.name AS account_name, a.venture "
        "FROM transactions t JOIN accounts a ON a.id=t.account "
        "WHERE t.pence=? AND t.date BETWEEN ? AND ? AND LOWER(t.payee_raw) LIKE '%stripe%'",
        (payout["amount"], start.isoformat(), end.isoformat()))]
    home = _settings(config, venture).get("payout_account", "")
    for r in rows:
        r["split_by"] = (con.execute("SELECT payout FROM stripe_splits WHERE tx=? LIMIT 1", (r["id"],)).fetchone() or {"payout": None})["payout"]
    return sorted(rows, key=lambda r: (r["account"] != home, r["venture"] != venture, abs((date.fromisoformat(r["date"]) - _arrival(payout)).days)))


def preview(con, config: dict, venture: str, payout: dict, lines: list[dict]) -> dict:
    fallback = default_lane(con, config, venture)
    result = split(lines, venture_lanes(con, config, venture), fallback)
    result["default_lane"] = fallback
    result["matches"] = match(con, config, venture, payout)
    result["balanced"] = result["net"] == payout["amount"]
    result["payout"] = payout
    result["recorded"] = [dict(r) for r in con.execute("SELECT * FROM stripe_splits WHERE payout=? ORDER BY net DESC", (payout["id"],))]
    return result


def confirm(con, config: dict, venture: str, payout_id: str, tx_id: str, lanes: list[dict]) -> dict:
    """Record the owner's confirmed split against the bank line. The line's lane becomes the lane
    with the largest share; the full split stays in stripe_splits and in the line's note."""
    tx = con.execute("SELECT * FROM transactions WHERE id=?", (tx_id,)).fetchone()
    if tx is None:
        raise ValueError("That bank line was not found.")
    known = venture_lanes(con, config, venture)
    if lanes == [] or any(l["lane"] not in known for l in lanes):
        raise ValueError("Each part of the split needs one of this venture's lanes.")
    total = sum(l["net"] for l in lanes)
    if total != tx["pence"]:
        raise ValueError(f"The split adds up to {total / 100:,.2f}, but the bank line is {tx['pence'] / 100:,.2f}.")
    other = con.execute("SELECT tx FROM stripe_splits WHERE payout=? AND tx != ? LIMIT 1", (payout_id, tx_id)).fetchone()
    if other:
        raise ValueError("This payout is already recorded against another bank line.")
    con.execute("DELETE FROM stripe_splits WHERE payout=? OR tx=?", (payout_id, tx_id))
    for l in lanes:
        con.execute("INSERT INTO stripe_splits(payout,tx,venture,lane,gross,fees,refunds,other,net,lines,at) VALUES(?,?,?,?,?,?,?,?,?,?,?)",
                    (payout_id, tx_id, stripe_account(config, venture), l["lane"], l.get("gross", 0), l.get("fees", 0), l.get("refunds", 0),
                     l.get("other", 0), l["net"], l.get("lines", 0), M.now()))
    names = {r["id"]: r["name"] for r in con.execute("SELECT id, name FROM lanes")}
    note = "Stripe payout " + payout_id + ": " + "; ".join(f"{names.get(l['lane'], l['lane'])} {l['net'] / 100:,.2f}" for l in lanes)
    biggest = max(lanes, key=lambda l: l["net"])["lane"]
    changes = {"lane": biggest}
    if note not in (tx["note"] or ""):
        changes["note"] = ((tx["note"] or "") + "\n" + note).strip()
    M.update_tx(con, tx_id, changes)
    return {"payout": payout_id, "tx": tx_id, "lanes": len(lanes)}


def lane_totals(con, venture: str) -> list[dict]:
    """Confirmed Stripe money per lane of this venture: gross, fees, refunds and what reached the bank."""
    return [dict(r) for r in con.execute(
        "SELECT s.lane, l.name, SUM(s.gross) AS gross, SUM(s.fees) AS fees, SUM(s.refunds) AS refunds, SUM(s.other) AS other, "
        "SUM(s.net) AS net, COUNT(DISTINCT s.payout) AS payouts, MAX(t.date) AS last "
        "FROM stripe_splits s LEFT JOIN lanes l ON l.id=s.lane LEFT JOIN transactions t ON t.id=s.tx "
        "WHERE l.venture=? GROUP BY s.lane ORDER BY net DESC", (venture,))]


def transactions_with_splits(con, *args, **kwargs) -> list[dict]:
    """Attach confirmed lane amounts to their bank line in the transaction feed."""
    rows = M.list_tx(con, *args, **kwargs)
    by_id = {row["id"]: row for row in rows}
    ids = list(by_id)
    for start in range(0, len(ids), 500):
        batch = ids[start:start + 500]
        placeholders = ",".join("?" for _ in batch)
        for part in con.execute(
            f"SELECT tx, lane, gross, fees, refunds, other, net FROM stripe_splits "
            f"WHERE tx IN ({placeholders}) ORDER BY tx, net DESC, lane", batch
        ):
            by_id[part["tx"]].setdefault("splits", []).append(dict(part))
    return rows


def receipt_totals(con, account="", start="", end="", confirmed_only=False) -> list[dict]:
    """Allocate incoming bank credits to lanes, using each confirmed net share once. Your own money moving
    and director's loans are not receipts: a loan to your company is not income to plan tax on."""
    return [dict(row) for row in con.execute("""
        SELECT CASE WHEN s.id IS NULL THEN t.lane ELSE s.lane END AS lane,
               SUM(CASE WHEN s.id IS NULL THEN t.pence ELSE s.net END) AS net
        FROM transactions t LEFT JOIN stripe_splits s ON s.tx=t.id
        WHERE t.pence > 0 AND (s.id IS NOT NULL OR (COALESCE(t.lane, '') != 'transfer'
          AND COALESCE(t.category, '') NOT IN ('Director''s loan in', 'Director''s loan out', 'Transfer between own accounts')))
          AND (?='' OR t.account=?) AND (?='' OR t.date>=?) AND (?='' OR t.date<=?)
          AND (?=0 OR s.id IS NOT NULL OR t.status IN ('checked', 'reconciled'))
        GROUP BY 1 ORDER BY net DESC, lane
    """, (account, account, start, start, end, end, confirmed_only))]


ROUTING_POTS = ("tax", "costs", "owner", "growth")


def save_shares(con, venture, shares):
    import daily
    if not isinstance(shares, dict) or set(shares) != set(ROUTING_POTS):
        raise ValueError("Enter percentages for all four pots.")
    if any(type(v) is not int or v < 0 for v in shares.values()) or sum(shares.values()) != 10000:
        raise ValueError("Percentages must add up to 100%.")
    daily.set_setting(con, "receipt-plan:" + venture, shares)


def receipt_plan(con, venture, today=None):
    import daily
    end = today or date.today()
    start = (end - timedelta(days=29)).isoformat()
    lanes = {r["id"] for r in con.execute("SELECT id FROM lanes WHERE venture=?", (venture,))}
    net = sum(r["net"] for r in receipt_totals(con, start=start, end=end.isoformat(), confirmed_only=True)
              if r["lane"] in lanes)
    shares = daily.get_setting(con, "receipt-plan:" + venture)
    amounts = {}
    if shares:
        amounts = {k: net * shares[k] // 10000 for k in ROUTING_POTS}
        ranked = sorted(ROUTING_POTS, key=lambda k: net * shares[k] % 10000, reverse=True)
        for k in ranked[:net - sum(amounts.values())]:
            amounts[k] += 1
    return {"start": start, "end": end.isoformat(), "received": net, "shares": shares, "amounts": amounts}
