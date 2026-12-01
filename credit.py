"""Daybook credit builder: what the credit reference agencies hold, checks for errors, and habits that protect the file.

Reports come in as the owner's own downloaded statutory reports (PDF kept in the private data folder).
Entries are recorded per agency. Nothing here contacts an agency or a lender; disputes are drafted for the
owner to send. Scoring formulas are private to each agency, so the factor view shows direction only.
"""
from __future__ import annotations

import base64
import json
import re
from datetime import date
from pathlib import Path

import core as M
import daily as D

SCHEMA = """
CREATE TABLE IF NOT EXISTS credit_reports(id INTEGER PRIMARY KEY, agency TEXT, day TEXT, score INTEGER, file TEXT, note TEXT, at TEXT);
CREATE TABLE IF NOT EXISTS credit_overviews(
  agency TEXT PRIMARY KEY, day TEXT NOT NULL, source TEXT NOT NULL, summary TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS credit_items(
  id INTEGER PRIMARY KEY, agency TEXT, lender TEXT, kind TEXT, status TEXT, balance_pence INTEGER,
  default_day TEXT, last_updated TEXT, issue TEXT, dispute TEXT, dispute_day TEXT, note TEXT, at TEXT);
CREATE TABLE IF NOT EXISTS credit_profile(key TEXT PRIMARY KEY, value TEXT);
"""
AGENCIES = ["TransUnion", "Experian", "Equifax"]
KINDS = ["Loan", "Hire purchase", "Credit card", "Overdraft", "Buy now pay later", "Utility", "Mobile phone",
         "Debt purchaser", "Court judgment (CCJ)", "Search", "Other"]
STATUSES = ["Up to date", "In arrears", "Arrangement to pay", "Defaulted", "Settled", "Partially settled", "Satisfied"]
ISSUES = ["", "Not mine", "Wrong balance", "Wrong status", "Should have dropped off (over 6 years)",
          "Wrong address", "Linked to someone I have no finances with", "Duplicate entry", "Other"]
DISPUTES = ["", "Draft ready", "Sent", "Agency investigating", "Corrected", "Not changed"]


def init(con) -> None:
    con.executescript(SCHEMA)
    con.commit()


def _years_since(day: str) -> float:
    try:
        return (date.today() - date.fromisoformat(day)).days / 365.25
    except (TypeError, ValueError):
        return 0.0


def checks(con, config: dict) -> list[dict]:
    """Plain-language findings, most important first."""
    out = []
    prof = profile(con)
    reports = [dict(r) for r in con.execute("SELECT * FROM credit_reports ORDER BY day DESC")]
    items = [dict(r) for r in con.execute("SELECT * FROM credit_items")]
    for a in AGENCIES:
        last = next((r for r in reports if r["agency"] == a), None)
        if last is None:
            out.append({"level": "warn", "title": f"No {a} report yet", "body": f"Download your free {a} statutory report and add it here."})
        elif _years_since(last["day"]) > 0.25:
            out.append({"level": "warn", "title": f"{a} report is over three months old", "body": "Download a fresh one; files change as debts age and arrangements are reported."})
    current = (prof.get("current_address") or "").strip()
    roll_at = (prof.get("electoral_roll_address") or "").strip()
    norm = lambda s: re.sub(r"[^a-z0-9]", "", s.lower())
    if roll_at and current and norm(roll_at) != norm(current):
        out.append({"level": "bad", "title": f"Electoral roll is at {roll_at}, not your current address",
                    "body": "Lenders match you to where you are registered. Register at your current address at gov.uk/register-to-vote (free, about five minutes); the old entry is then removed."})
    elif prof.get("electoral_roll") != "yes":
        out.append({"level": "bad", "title": "Electoral roll not confirmed at your current address",
                    "body": "Lenders use it to confirm who you are and where you live. Register at gov.uk/register-to-vote (free), then tick it here."})
    for addr in prof.get("addresses_never_lived", []):
        out.append({"level": "bad", "title": f"Address you never lived at: {addr}",
                    "body": "Ask the agency to remove it; an address that is not yours can link you to someone else's credit."})
    for it in items:
        if it["status"] in ("Defaulted", "Satisfied", "Settled", "Partially settled") and it["default_day"] and _years_since(it["default_day"]) >= 6:
            out.append({"level": "bad", "title": f"{it['lender']} ({it['agency']}) should have dropped off",
                        "body": "Defaults and settled bad debts are removed six years after the default date. Ask the agency to remove it."})
        if it["issue"] and it["dispute"] in ("", None):
            out.append({"level": "warn", "title": f"{it['lender']} ({it['agency']}): {it['issue'].lower()}", "body": "Draft a dispute from the entry and send it by email."})
    # entries that do not match the owner's own debt list, linked through config "credit_aliases"
    # ({"text in the lender's name": "name in the debt list"}), so loose word matches never raise false alarms
    debts = {d["c"]: d for d in config.get("debts", [])}
    aliases = {k.lower(): v for k, v in config.get("credit_aliases", {}).items()}
    for it in items:
        if it["balance_pence"] in (None, 0) or it["status"] in ("Settled", "Satisfied"):
            continue
        name = next((v for k, v in aliases.items() if k in it["lender"].lower()), None)
        d = debts.get(name) if name else None
        if d and abs(it["balance_pence"] - d["b"]) > 2000 and it["issue"] in ("", None):
            out.append({"level": "warn", "title": f"{it['lender']}: file says £{it['balance_pence'] / 100:,.2f}, your list says £{d['b'] / 100:,.2f}",
                        "body": "One of them is out of date. Your letters ask each creditor for a statement; update whichever is wrong."})
    unknown = [it for it in items if it["balance_pence"] and it["status"] not in ("Settled", "Satisfied") and it["kind"] not in ("Court judgment (CCJ)",)
               and not any(k in it["lender"].lower() for k in aliases)]
    for it in unknown:
        out.append({"level": "warn", "title": f"{it['lender']} (£{it['balance_pence'] / 100:,.2f}) is not on your debt list",
                    "body": "Check what it is. If it is yours, add it to your debts; if not, mark it 'Not mine' and dispute it."})
    if not out:
        out.append({"level": "good", "title": "No problems found in what is recorded", "body": "Keep the habits going and refresh each report every three months."})
    order = {"bad": 0, "warn": 1, "good": 2}
    return sorted(out, key=lambda x: order[x["level"]])


def habits(con, config: dict) -> list[dict]:
    """Habits that protect a credit file, read from the ledger where possible."""
    prof = profile(con)
    # overdrawn personal accounts: is the latest balance no lower than it was 60 days ago?
    hist, cutoff, growing = D.account_history(con, config), (date.today().toordinal() - 60), []
    for a in config.get("accounts", []):
        pts = hist.get(a["id"], [])
        if a.get("owner") != "you" or len(pts) < 2 or pts[-1][1] >= 0:
            continue
        before = [v for d, v in pts if date.fromisoformat(d).toordinal() <= cutoff]
        if before and pts[-1][1] < before[-1]:
            growing.append(a["name"])
    fresh = [a for a in AGENCIES if con.execute("SELECT 1 FROM credit_reports WHERE agency=? AND day >= date('now','-92 day')", (a,)).fetchone()]
    return [
        {"title": "On the electoral roll", "ok": prof.get("electoral_roll") == "yes", "how": "Register at your current address."},
        {"title": "Priority bills paid on time", "ok": None, "how": "Council tax plan, court fine and energy: tick each month in Today's moves."},
        {"title": "Overdraft not growing", "ok": not growing, "how": ("Growing on: " + ", ".join(growing)) if growing else "Each overdrawn account is no lower than 60 days ago."},
        {"title": "No new credit applications", "ok": prof.get("no_new_credit", "yes") == "yes", "how": "Each hard search shows on your file. Hold off while you take debt advice."},
        {"title": "Reports checked every three months", "ok": len(fresh) == len(AGENCIES), "how": f"{len(fresh)} of {len(AGENCIES)} agencies checked in the last three months."},
    ]


FACTORS = [
    ("A missed or late payment", -3, "Recent ones weigh most; they fade over time."),
    ("A new default", -4, "Stays six years from the default date, weighing less each year."),
    ("A court judgment (CCJ)", -4, "Six years, unless paid within a month of the judgment."),
    ("A Debt Relief Order", -4, "Six years on the file; while it runs, the creditors it covers cannot take further action."),
    ("Using most of your available credit", -2, "A card or overdraft near its limit."),
    ("Several credit applications close together", -2, "Each hard search is visible for about a year."),
    ("An error on your file", -2, "Wrong balances, wrong addresses, accounts that are not yours."),
    ("On the electoral roll", 2, "Confirms who you are and where you live."),
    ("Every payment on time, month after month", 3, "The steadiest builder of all."),
    ("Old defaults ageing", 2, "Each year closer to six years counts for less."),
    ("Errors corrected", 2, "Removes damage that was never yours."),
    ("Low balances against your limits", 2, "Below about a third of the limit reads well."),
]


def payload(con, config: dict) -> dict:
    return {"reports": [dict(r) for r in con.execute("SELECT * FROM credit_reports ORDER BY day DESC")],
            "overviews": [dict(r) for r in con.execute("SELECT * FROM credit_overviews")],
            "items": [dict(r) for r in con.execute("SELECT * FROM credit_items ORDER BY agency, lender")],
            "profile": profile(con), "checks": checks(con, config), "habits": habits(con, config),
            "factors": [{"label": f[0], "weight": f[1], "note": f[2]} for f in FACTORS],
            "lists": {"agencies": AGENCIES, "kinds": KINDS, "statuses": STATUSES, "issues": ISSUES, "disputes": DISPUTES}}


def save_overview(con, agency: str, day: str, source: str, summary: str) -> None:
    if agency not in AGENCIES:
        raise ValueError("unknown agency")
    day = date.fromisoformat(day).isoformat()
    con.execute("""INSERT INTO credit_overviews(agency,day,source,summary) VALUES(?,?,?,?)
        ON CONFLICT(agency) DO UPDATE SET day=excluded.day, source=excluded.source, summary=excluded.summary
        WHERE excluded.day >= credit_overviews.day""", (agency, day, source, summary))
    con.commit()


def profile(con) -> dict:
    return {r["key"]: json.loads(r["value"]) for r in con.execute("SELECT * FROM credit_profile")}


def set_profile(con, values: dict) -> None:
    for k, v in values.items():
        if k in ("electoral_roll", "electoral_roll_address", "current_address", "addresses_on_file", "addresses_never_lived", "associations", "no_new_credit"):
            con.execute("INSERT INTO credit_profile(key,value) VALUES(?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value", (k, json.dumps(v)))
    con.commit()


def add_report(con, data_dir: Path, agency: str, day: str, score: int | None, note: str, filename: str = "", content_b64: str = "") -> int:
    if agency not in AGENCIES:
        raise ValueError("unknown agency")
    stored = ""
    if content_b64:
        folder = data_dir / "credit_reports"
        folder.mkdir(exist_ok=True)
        safe = re.sub(r"[^A-Za-z0-9._-]+", "_", filename or "report.pdf")
        stored = f"{day}_{agency}_{safe}"
        (folder / stored).write_bytes(base64.b64decode(content_b64))
    cur = con.execute("INSERT INTO credit_reports(agency,day,score,file,note,at) VALUES(?,?,?,?,?,?)", (agency, day, score, stored, note, M.now()))
    con.commit()
    return cur.lastrowid


def save_item(con, it: dict) -> int:
    fields = ("agency", "lender", "kind", "status", "balance_pence", "default_day", "last_updated", "issue", "dispute", "dispute_day", "note")
    vals = [it.get(f) for f in fields]
    if it.get("id"):
        con.execute(f"UPDATE credit_items SET {', '.join(f + '=?' for f in fields)}, at=? WHERE id=?", vals + [M.now(), it["id"]])
        con.commit()
        return it["id"]
    cur = con.execute(f"INSERT INTO credit_items({', '.join(fields)}, at) VALUES({', '.join('?' * len(fields))}, ?)", vals + [M.now()])
    con.commit()
    return cur.lastrowid


def dispute_text(con, item_id: int, owner_name: str) -> str:
    it = con.execute("SELECT * FROM credit_items WHERE id=?", (item_id,)).fetchone()
    if it is None:
        raise KeyError(item_id)
    asks = {
        "Not mine": "This account is not mine. Please remove it from my file.",
        "Wrong balance": "The balance shown is wrong. Please ask the lender to confirm the correct balance and correct my file.",
        "Wrong status": "The status shown is wrong. Please ask the lender to confirm it and correct my file.",
        "Should have dropped off (over 6 years)": "The default date is more than six years ago, so this entry should no longer be on my file. Please remove it.",
        "Wrong address": "This address link is wrong. Please remove it from my file.",
        "Linked to someone I have no finances with": "I have no joint finances with this person. Please remove the financial association (a notice of disassociation).",
        "Duplicate entry": "This account appears more than once. Please remove the duplicate.",
    }
    ask = asks.get(it["issue"] or "", "Please investigate this entry and correct my file.")
    lines = [
        f"Subject: Dispute about an entry on my {it['agency']} credit file",
        "",
        "Hello,",
        "",
        f"I am disputing this entry on my credit file: {it['lender']} ({it['kind'] or 'account'}).",
        ask,
    ]
    if it["note"]:
        lines.append(f"Details: {it['note']}")
    lines += ["", "Please add a notice of dispute to the entry while you investigate, and reply to me in writing by email.", "",
              "Thank you,", owner_name or ""]
    return "\n".join(lines)
