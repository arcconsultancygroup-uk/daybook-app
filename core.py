"""Daybook core: database, statement import, rules, transfers, reconciliation.

Code only. No personal data lives in this folder. The database, config and
imports live in the owner's private folder (git-ignored), passed in by path.
Product spec: see README.md.
"""
from __future__ import annotations

import base64
import csv
import hashlib
import io
import json
import re
import sqlite3
from datetime import date, datetime, timedelta
from pathlib import Path

SCHEMA = """
CREATE TABLE IF NOT EXISTS accounts(
  id TEXT PRIMARY KEY, name TEXT, owner TEXT, venture TEXT, provider TEXT,
  default_lane TEXT, anchor_date TEXT, anchor_pence INTEGER);
CREATE TABLE IF NOT EXISTS ventures(id TEXT PRIMARY KEY, name TEXT, owner TEXT, note TEXT, ord INTEGER);
CREATE TABLE IF NOT EXISTS lanes(id TEXT PRIMARY KEY, venture TEXT, name TEXT, rail TEXT, ord INTEGER);
CREATE TABLE IF NOT EXISTS transactions(
  id TEXT PRIMARY KEY, account TEXT, date TEXT, pence INTEGER, payee_raw TEXT, payee_clean TEXT,
  type TEXT, balance_pence INTEGER, source TEXT, provenance TEXT,
  lane TEXT, category TEXT, note TEXT, suggested_by TEXT,
  status TEXT DEFAULT 'new', checked_at TEXT, reconciled_at TEXT,
  transfer_pair TEXT, import_id INTEGER, seq INTEGER);
CREATE INDEX IF NOT EXISTS tx_status ON transactions(status);
CREATE INDEX IF NOT EXISTS tx_account_date ON transactions(account, date);
CREATE TABLE IF NOT EXISTS rules(
  id INTEGER PRIMARY KEY, payee_clean TEXT, account TEXT, lane TEXT, category TEXT, created_at TEXT);
CREATE TABLE IF NOT EXISTS reconciliations(
  id INTEGER PRIMARY KEY, account TEXT, period_end TEXT, statement_pence INTEGER,
  cleared_pence INTEGER, locked_at TEXT);
CREATE TABLE IF NOT EXISTS stripe_splits(
  id INTEGER PRIMARY KEY, payout TEXT, tx TEXT, venture TEXT, lane TEXT,
  gross INTEGER, fees INTEGER, refunds INTEGER, other INTEGER, net INTEGER, lines INTEGER, at TEXT);
CREATE TABLE IF NOT EXISTS audit(id INTEGER PRIMARY KEY, tx TEXT, field TEXT, old TEXT, new TEXT, at TEXT);
CREATE TABLE IF NOT EXISTS imports(id INTEGER PRIMARY KEY, account TEXT, filename TEXT, rows INTEGER, added INTEGER, at TEXT);
"""

# Self Assessment (SA103) expense headings for sole-trade lanes, plus personal and income headings.
CATEGORIES = {
    "Business income": ["Sales and fees", "Hire income", "Grant", "Other business income"],
    "Business costs (Self Assessment)": [
        "Cost of goods", "Travel", "Staff", "Premises, power, insurance", "Repairs",
        "Phone, software, office", "Advertising", "Bank charges and interest",
        "Accountancy and legal", "Other business cost"],
    "Personal income": ["Universal Credit", "Wages", "Reimbursement", "Gift", "Refund", "Other income"],
    "Personal spending": ["Housing", "Bills", "Food and shopping", "Transport", "Children",
                          "Debt payment", "Subscriptions", "Health", "Other spending"],
    "Moving money": ["Transfer between own accounts"],
    "Between you and your company": ["Director's loan in", "Director's loan out", "Salary from the company", "Dividend"],
}
STATUSES = ("new", "flagged", "checked", "reconciled")


def now() -> str:
    return datetime.now().isoformat(timespec="seconds")


def connect(db_path: Path) -> sqlite3.Connection:
    con = sqlite3.connect(str(db_path), check_same_thread=False)
    con.row_factory = sqlite3.Row
    con.executescript(SCHEMA)
    return con


def load_config(con: sqlite3.Connection, config: dict) -> None:
    """Upsert accounts, ventures and lanes from the private config. Never touches anchors."""
    for i, v in enumerate(config.get("ventures", [])):
        con.execute("INSERT INTO ventures(id,name,owner,note,ord) VALUES(?,?,?,?,?) "
                    "ON CONFLICT(id) DO UPDATE SET name=excluded.name, owner=excluded.owner, note=excluded.note, ord=excluded.ord",
                    (v["id"], v["name"], v["owner"], v.get("note", ""), i))
    for i, l in enumerate(config.get("lanes", [])):
        con.execute("INSERT INTO lanes(id,venture,name,rail,ord) VALUES(?,?,?,?,?) "
                    "ON CONFLICT(id) DO UPDATE SET venture=excluded.venture, name=excluded.name, rail=excluded.rail, ord=excluded.ord",
                    (l["id"], l["venture"], l["name"], l.get("rail", ""), i))
    for a in config.get("accounts", []):
        con.execute("INSERT INTO accounts(id,name,owner,venture,provider,default_lane) VALUES(?,?,?,?,?,?) "
                    "ON CONFLICT(id) DO UPDATE SET name=excluded.name, owner=excluded.owner, venture=excluded.venture, "
                    "provider=excluded.provider, default_lane=excluded.default_lane",
                    (a["id"], a["name"], a["owner"], a.get("venture", ""), a.get("provider", ""), a.get("default_lane", "")))
    con.commit()


# ---------------------------------------------------------------- parsing helpers

_DATE_FORMATS = ("%d/%m/%Y", "%Y-%m-%d", "%Y-%m-%d %H:%M:%S", "%d %b %Y", "%d %b %y", "%d-%m-%Y",
                 "%d/%m/%y", "%d %B %Y", "%Y/%m/%d", "%d.%m.%Y")


def parse_date(s: str) -> str | None:
    s = (s or "").strip().rstrip(".")
    if not s:
        return None
    for f in _DATE_FORMATS:
        try:
            return datetime.strptime(s, f).date().isoformat()
        except ValueError:
            pass
    m = re.match(r"(\d{4}-\d{2}-\d{2})", s)
    return m.group(1) if m else None


def to_pence(s) -> int | None:
    if s is None:
        return None
    s = str(s).strip().rstrip(".")
    if s == "" or s.lower() in ("blank", "-", "n/a"):
        return None
    neg = s.startswith("-") or s.startswith("−") or (s.startswith("(") and s.endswith(")")) or s.upper().endswith("DR")
    digits = re.sub(r"[^0-9.]", "", s)
    if digits in ("", "."):
        return None
    p = int(round(float(digits) * 100))
    return -p if neg else p


def clean_payee(raw: str) -> str:
    s = (raw or "").strip().rstrip(".")
    # Revolut-style wording: "To X", "Transfer to X", "Transfer from X", "Payment from X"
    s = re.sub(r"^(transfer\s+)?(to|from)\s+(?=\S)", "", s, flags=re.I)
    s = re.sub(r"^payment\s+from\s+", "", s, flags=re.I)
    s = re.sub(r"^(mr|mrs|ms|miss|dr)\.?\s+", "", s, flags=re.I)
    s = re.sub(r"\b(CD|CARD)\s*\d{3,}\b", "", s, flags=re.I)
    s = re.sub(r"\bON \d{1,2} [A-Z]{3}\b", "", s, flags=re.I)
    s = re.sub(r"^\w*\d{5,}\w*\s+", "", s)
    s = re.sub(r"\bDWP UC\b", "DWP Universal Credit", s, flags=re.I)
    s = re.sub(r"\s-\s*\d+\s*$", "", s)
    s = re.sub(r"\s\d{4,}\b", "", s)
    s = re.sub(r"\b(LTD|LIMITED|PLC)\b\.?", "", s, flags=re.I)
    s = re.sub(r"\s{2,}", " ", s).strip(" -*")
    return s.title() if s.isupper() else s


# ---------------------------------------------------------------- importers
# Each returns a list of dicts: date, pence, payee_raw, type, balance_pence (or None).

def parse_lloyds_pdf_text(text: str) -> list[dict]:
    """Lloyds accessible statement text: labelled blocks per transaction."""
    pat = re.compile(
        r"Date\s*\n\s*(\d{2} \w{3} \d{2})\.\s*\n\s*Description\s*\n(.*?)\n\s*Type\s*\n(.*?)\n\s*"
        r"Money In \(£\)\s*\n(.*?)\n\s*Money Out \(£\)\s*\n(.*?)\n\s*Balance \(£\)\s*\n(.*?)\n", re.S)
    rows = []
    for d, desc, typ, mi, mo, bal in pat.findall(text + "\n"):
        pin, pout = to_pence(mi), to_pence(mo)
        pence = (pin or 0) - (pout or 0)
        rows.append({"date": parse_date(d), "pence": pence, "payee_raw": " ".join(desc.split()).rstrip("."),
                     "type": typ.strip().rstrip("."), "balance_pence": to_pence(bal)})
    return rows


_MONEY = r"-?[\d,]+\.\d{2}"


def parse_tide_pdf_text(text: str) -> list[dict]:
    """Tide statement text: newest first, one amount and a running balance per row, with no in/out column.
    The direction comes from the running balance; the opening balance comes from the summary."""
    if "Tide" not in text or "Transactions" not in text:
        return []
    body = text.split("Transactions", 1)[1]
    # The summary is a run of figures just before the first "Balance (£) on" label; the first is the opening balance.
    summ = re.search(r"((?:\n[ \t]*" + _MONEY + r"[ \t]*)+)\n\s*Balance \(£\) on", body)
    m_open = re.match(r"\s*(" + _MONEY + r")", summ.group(1)) if summ else None
    body = body[:summ.start()] if summ else body
    blocks = re.split(r"\n(?=\d{1,2} [A-Z][a-z]{2} \d{4} )", "\n" + body)
    raw = []
    for b in blocks:
        hd = re.match(r"(\d{1,2} [A-Z][a-z]{2} \d{4}) (.*)", b.strip(), re.S)
        if hd is None:
            continue
        tail = re.match(r"(.*?)\s(" + _MONEY + r")\s+(" + _MONEY + r")\s*$", hd.group(2), re.S)
        if tail is None:
            continue
        amount, bal = to_pence(tail.group(2)), to_pence(tail.group(3))
        rest = re.sub(r"\s+", " ", tail.group(1)).strip()
        rest = re.sub(r"Fee \(£\): [\d.]+|Tide Card: [* \d]+", "", rest).strip()
        typ = next((k for k in ("Own Account Transfer", "Domestic Transfer", "Card Transaction", "Direct Debit", "Standing Order", "Fee") if rest.startswith(k)), "")
        details = rest[len(typ):].strip()
        payee = details.split(" / ref:")[0].split(" - ")[0].strip()
        raw.append({"date": parse_date(hd.group(1)), "amount": abs(amount), "balance_pence": bal, "type": typ, "payee_raw": payee or details})
    raw.reverse()  # oldest first
    prev = to_pence(m_open.group(1)) if m_open else None
    rows = []
    for r in raw:
        if prev is None:
            prev = r["balance_pence"] - r["amount"]
        pence = r["balance_pence"] - prev
        if abs(pence) != r["amount"]:
            raise ValueError(f"Tide statement row on {r['date']} does not add up; please export a CSV instead.")
        rows.append({"date": r["date"], "pence": pence, "payee_raw": r["payee_raw"], "type": r["type"], "balance_pence": r["balance_pence"]})
        prev = r["balance_pence"]
    return rows


def parse_pdf_bytes(data: bytes) -> list[dict]:
    import pypdf  # optional dependency, needed only for PDF statements
    reader = pypdf.PdfReader(io.BytesIO(data))
    text = "\n".join((p.extract_text() or "") for p in reader.pages)
    rows = parse_lloyds_pdf_text(text) or parse_tide_pdf_text(text)
    if not rows:
        raise ValueError("This PDF layout is not recognised yet. Download a CSV from the bank app instead.")
    return rows


def _pick(headers: list[str], *names: str) -> str | None:
    low = {h.lower().strip(): h for h in headers}
    for n in names:
        if n in low:
            return low[n]
    for n in names:
        for k, h in low.items():
            if n in k:
                return h
    return None


def parse_csv_text(text: str) -> list[dict]:
    """Heuristic CSV reader covering Lloyds, Monzo, Revolut, Tide and most UK bank exports."""
    text = text.lstrip("﻿")
    reader = csv.DictReader(io.StringIO(text))
    headers = reader.fieldnames or []
    c_date = _pick(headers, "transaction date", "completed date", "date")
    c_desc = _pick(headers, "name", "transaction description", "description", "payee", "merchant", "reference")
    c_amt = _pick(headers, "amount")
    c_in = _pick(headers, "paid in", "money in", "credit amount", "credit")
    c_out = _pick(headers, "paid out", "money out", "debit amount", "debit")
    c_bal = _pick(headers, "running balance", "balance")
    c_type = _pick(headers, "transaction type", "type")
    c_state = _pick(headers, "state")
    c_fee = _pick(headers, "fee")
    c_prod = _pick(headers, "product")
    c_note = _pick(headers, "notes and #tags", "notes", "note")
    if c_date is None or c_desc is None or (c_amt is None and c_in is None and c_out is None):
        raise ValueError("Could not find date, description and amount columns in this CSV.")
    rows = []
    products = set()
    for r in reader:
        if c_state and (r.get(c_state) or "").strip().upper() not in ("", "COMPLETED"):
            continue
        d = parse_date(r.get(c_date, ""))
        if d is None:
            continue
        if c_amt and (r.get(c_amt) or "").strip():
            pence = to_pence(r[c_amt]) or 0
        else:
            pence = (to_pence(r.get(c_in)) or 0) - abs(to_pence(r.get(c_out)) or 0)
        if c_fee:
            pence -= abs(to_pence(r.get(c_fee)) or 0)
        desc = (r.get(c_desc) or "").strip()
        if c_desc != _pick(headers, "description") and not desc:
            desc = (r.get(_pick(headers, "description") or "", "") or "").strip()
        if c_prod:
            products.add((r.get(c_prod) or "").strip())
        rows.append({"date": d, "pence": pence, "payee_raw": desc,
                     "type": (r.get(c_type) or "").strip() if c_type else "",
                     "balance_pence": to_pence(r.get(c_bal)) if c_bal else None,
                     "note": (r.get(c_note) or "").strip()[:2000] if c_note else ""})
    if len(products) > 1:
        # Revolut exports keep a separate running balance per product (current account, each pocket),
        # so no single column is the account balance. Drop it; a known balance anchors the account instead.
        for row in rows:
            row["balance_pence"] = None
    rows.sort(key=lambda r: r["date"])
    return rows


# ---------------------------------------------------------------- import pipeline

def _tx_id(account: str, row: dict, occurrence: int) -> str:
    key = f"{account}|{row['date']}|{row['pence']}|{row['payee_raw']}|{row['balance_pence']}|{occurrence}"
    return hashlib.sha1(key.encode()).hexdigest()[:16]


def _named(payee: str, names: list[str]) -> bool:
    p = re.sub(r"\b(ltd|limited)\b\.?", "", payee.lower()).strip()
    return any(p == n.lower() or p.startswith(n.lower()) for n in names if n)


def suggest(con, account_row, payee_clean: str, own_names: list[str], pence: int = 0,
            company_names: list[str] | None = None, platform_lanes: dict | None = None) -> tuple[str, str, str]:
    """Return (lane, category, suggested_by). Money between the owner and their own company is a
    director's loan (or salary or dividend), never 'moving your own money'. Outside platforms that
    pay the owner (config platform_lanes: payer text to lane) suggest their lane for money in."""
    r = con.execute("SELECT lane, category FROM rules WHERE LOWER(payee_clean)=LOWER(?) AND (account IS NULL OR account='' OR account=?) "
                    "ORDER BY (account IS NULL OR account='') ASC, id DESC LIMIT 1", (payee_clean, account_row["id"])).fetchone()
    if r:
        return r["lane"] or "", r["category"] or "", "rule"
    is_company_acc = account_row["owner"] == "company"
    if _named(payee_clean, own_names):
        if is_company_acc:
            return account_row["default_lane"] or "", "Director's loan in" if pence > 0 else "Director's loan out", "director"
        return "transfer", "Transfer between own accounts", "own name"
    if company_names and is_company_acc is False and _named(payee_clean, company_names):
        return account_row["default_lane"] or "", "Director's loan out" if pence < 0 else "Director's loan in", "director"
    for payer, lane in (platform_lanes or {}).items():
        if pence > 0 and payer.strip() and payer.lower() in payee_clean.lower():
            return lane, "", "platform"
    return account_row["default_lane"] or "", "", "account"


def import_rows(con, account: str, rows: list[dict], filename: str, source: str, own_names: list[str],
                company_names: list[str] | None = None, platform_lanes: dict | None = None) -> dict:
    acc = con.execute("SELECT * FROM accounts WHERE id=?", (account,)).fetchone()
    if acc is None:
        raise ValueError(f"Unknown account {account}")
    cur = con.execute("INSERT INTO imports(account,filename,rows,added,at) VALUES(?,?,?,?,?)",
                      (account, filename, len(rows), 0, now()))
    import_id = cur.lastrowid
    seen: dict[tuple, int] = {}
    added = notes_added = 0
    for seq, row in enumerate(rows):
        k = (row["date"], row["pence"], row["payee_raw"], row["balance_pence"])
        seen[k] = seen.get(k, 0) + 1
        tid = _tx_id(account, row, seen[k])
        note = row.get("note", "")
        existing = con.execute("SELECT note FROM transactions WHERE id=?", (tid,)).fetchone()
        if existing:
            if note and not (existing["note"] or "").strip() and not con.execute(
                "SELECT 1 FROM audit WHERE tx=? AND field='note' LIMIT 1", (tid,)
            ).fetchone():
                con.execute("UPDATE transactions SET note=? WHERE id=?", (note, tid))
                con.execute("INSERT INTO audit(tx,field,old,new,at) VALUES(?,?,?,?,?)", (tid, "note", existing["note"], note, now()))
                notes_added += 1
            continue
        notes_added += bool(note)
        pc = clean_payee(row["payee_raw"])
        lane, cat, by = suggest(con, acc, pc, own_names, row["pence"], company_names, platform_lanes)
        typ, raw_low = (row.get("type") or "").strip().lower(), row["payee_raw"].lower()
        if typ in ("pot transfer", "own account transfer") or "pocket" in raw_low or (typ == "topup" and "top-up" in raw_low):
            # pots and pockets, and topping up from your own card or bank, are your own money moving
            # money moving between the account and its own pot is never income or spending
            lane, cat, by = "transfer", "Transfer between own accounts", "pot"
        con.execute("INSERT INTO transactions(id,account,date,pence,payee_raw,payee_clean,type,balance_pence,source,provenance,"
                    "lane,category,note,suggested_by,status,import_id,seq) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                    (tid, account, row["date"], row["pence"], row["payee_raw"], pc, row.get("type", ""),
                     row["balance_pence"], f"{source}:{filename}", "TIER A VERIFIED STATEMENT",
                     lane, cat, note, by, "new", import_id, seq))
        added += 1
    con.execute("UPDATE imports SET added=? WHERE id=?", (added, import_id))
    _set_anchor(con, account)
    pair_transfers(con)
    con.commit()
    return {"import_id": import_id, "rows": len(rows), "added": added, "skipped": len(rows) - added, "notes_added": notes_added}


def import_file(con, account: str, filename: str, data: bytes, own_names: list[str], company_names: list[str] | None = None,
                platform_lanes: dict | None = None) -> dict:
    if filename.lower().endswith(".pdf") or data[:4] == b"%PDF":
        return import_rows(con, account, parse_pdf_bytes(data), filename, "pdf", own_names, company_names, platform_lanes)
    return import_rows(con, account, parse_csv_text(data.decode("utf-8-sig", errors="replace")), filename, "csv", own_names,
                       company_names, platform_lanes)


def _set_anchor(con, account: str) -> None:
    """Opening balance just before the earliest imported transaction that carries a running balance."""
    if con.execute("SELECT 1 FROM audit WHERE tx=? AND field='known_balance'", (f"account:{account}",)).fetchone():
        return  # the owner set a known balance; statement rows without balances never override it
    first = con.execute("SELECT MIN(date) FROM transactions WHERE account=? AND balance_pence IS NOT NULL", (account,)).fetchone()[0]
    if first is None:
        return
    day = con.execute("SELECT pence, balance_pence FROM transactions WHERE account=? AND date=? AND balance_pence IS NOT NULL "
                      "ORDER BY import_id, seq", (account, first)).fetchall()
    # Files list a day's rows in either order. The day's opening balance is the "balance before" of the
    # one row whose starting point is not another row's closing balance that day.
    after = {r["balance_pence"] for r in day}
    befores = [r["balance_pence"] - r["pence"] for r in day]
    opening = next((b for b in befores if b not in after), befores[0])
    anchor_date = (date.fromisoformat(first) - timedelta(days=1)).isoformat()
    con.execute("UPDATE accounts SET anchor_date=?, anchor_pence=? WHERE id=?", (anchor_date, opening, account))


def set_known_balance(con, account: str, day: str, pence: int) -> dict:
    """For exports without a running balance: the owner states the balance at the end of a day,
    and the opening balance before the first imported transaction is worked back from it."""
    first = con.execute("SELECT MIN(date) FROM transactions WHERE account=?", (account,)).fetchone()[0]
    if first is None:
        raise ValueError("Import this account's transactions first.")
    moved = con.execute("SELECT IFNULL(SUM(pence),0) FROM transactions WHERE account=? AND date<=?", (account, day)).fetchone()[0]
    anchor_date = (date.fromisoformat(first) - timedelta(days=1)).isoformat()
    con.execute("UPDATE accounts SET anchor_date=?, anchor_pence=? WHERE id=?", (anchor_date, pence - moved, account))
    con.execute("INSERT INTO audit(tx,field,old,new,at) VALUES(?,?,?,?,?)", (f"account:{account}", "known_balance", "", f"{day}={pence}", now()))
    con.commit()
    return {"anchor_date": anchor_date, "anchor_pence": pence - moved}


def pair_transfers(con) -> int:
    """Pair own-account transfers across two accounts: opposite amounts within 3 days."""
    rows = con.execute("SELECT id, account, date, pence FROM transactions WHERE lane='transfer' AND transfer_pair IS NULL").fetchall()
    paired = 0
    used = set()
    for a in rows:
        if a["id"] in used:
            continue
        for b in rows:
            if b["id"] in used or b["id"] == a["id"] or b["account"] == a["account"] or b["pence"] != -a["pence"]:
                continue
            if abs((date.fromisoformat(a["date"]) - date.fromisoformat(b["date"])).days) <= 3:
                con.execute("UPDATE transactions SET transfer_pair=? WHERE id=?", (b["id"], a["id"]))
                con.execute("UPDATE transactions SET transfer_pair=? WHERE id=?", (a["id"], b["id"]))
                used.update((a["id"], b["id"]))
                paired += 1
                break
    return paired


# ---------------------------------------------------------------- review actions

EDITABLE = ("lane", "category", "note", "status")


def update_tx(con, tid: str, changes: dict) -> dict:
    tx = con.execute("SELECT * FROM transactions WHERE id=?", (tid,)).fetchone()
    if tx is None:
        raise KeyError(tid)
    if tx["status"] == "reconciled" and changes.get("status") != "new" and changes.keys() != {"note"}:
        raise PermissionError("This transaction is in a locked, reconciled period. Reopen it first.")
    for f in EDITABLE:
        if f in changes and changes[f] is not None and changes[f] != tx[f]:
            if f == "status" and changes[f] not in STATUSES:
                raise ValueError("bad status")
            con.execute(f"UPDATE transactions SET {f}=? WHERE id=?", (changes[f], tid))
            con.execute("INSERT INTO audit(tx,field,old,new,at) VALUES(?,?,?,?,?)", (tid, f, tx[f], changes[f], now()))
            if f in ("lane", "category"):
                con.execute("UPDATE transactions SET suggested_by='you' WHERE id=?", (tid,))
    if changes.get("status") == "checked":
        con.execute("UPDATE transactions SET checked_at=? WHERE id=?", (now(), tid))
    if changes.get("status") == "new" and tx["status"] == "reconciled":
        con.execute("UPDATE transactions SET reconciled_at=NULL, checked_at=NULL WHERE id=?", (tid,))
    con.commit()
    return dict(con.execute("SELECT * FROM transactions WHERE id=?", (tid,)).fetchone())


def add_rule(con, payee_clean: str, lane: str, category: str, account: str | None = None) -> int:
    con.execute("DELETE FROM rules WHERE LOWER(payee_clean)=LOWER(?) AND IFNULL(account,'')=IFNULL(?, '')", (payee_clean, account))
    cur = con.execute("INSERT INTO rules(payee_clean,account,lane,category,created_at) VALUES(?,?,?,?,?)",
                      (payee_clean, account, lane, category, now()))
    # Re-suggest on unchecked rows only; never overrides the owner's own choices.
    con.execute("UPDATE transactions SET lane=?, category=?, suggested_by='rule' WHERE LOWER(payee_clean)=LOWER(?) AND status IN ('new','flagged') "
                "AND suggested_by != 'you' AND (? IS NULL OR account=?)", (lane, category, payee_clean, account, account))
    con.commit()
    return cur.lastrowid


# ---------------------------------------------------------------- reconciliation

def reconcile_preview(con, account: str, period_end: str) -> dict:
    acc = con.execute("SELECT * FROM accounts WHERE id=?", (account,)).fetchone()
    if acc is None or acc["anchor_date"] is None:
        return {"ok": False, "reason": "Import a statement with running balances for this account first."}
    cleared = acc["anchor_pence"] + (con.execute(
        "SELECT IFNULL(SUM(pence),0) FROM transactions WHERE account=? AND date>? AND date<=? AND status IN ('checked','reconciled')",
        (account, acc["anchor_date"], period_end)).fetchone()[0])
    unchecked = con.execute("SELECT COUNT(*) FROM transactions WHERE account=? AND date<=? AND status IN ('new','flagged')",
                            (account, period_end)).fetchone()[0]
    hint = con.execute("SELECT balance_pence FROM transactions WHERE account=? AND date<=? AND balance_pence IS NOT NULL "
                       "ORDER BY date DESC, import_id DESC, seq DESC LIMIT 1", (account, period_end)).fetchone()
    return {"ok": True, "anchor_date": acc["anchor_date"], "anchor_pence": acc["anchor_pence"], "cleared_pence": cleared,
            "unchecked": unchecked, "statement_hint_pence": hint[0] if hint else None}


def reconcile_lock(con, account: str, period_end: str, statement_pence: int) -> dict:
    p = reconcile_preview(con, account, period_end)
    if p.get("ok") is False:
        return p
    diff = statement_pence - p["cleared_pence"]
    if diff != 0 or p["unchecked"] > 0:
        return {**p, "locked": False, "difference_pence": diff}
    ts = now()
    n = con.execute("UPDATE transactions SET status='reconciled', reconciled_at=? WHERE account=? AND date<=? AND status='checked'",
                    (ts, account, period_end)).rowcount
    con.execute("INSERT INTO reconciliations(account,period_end,statement_pence,cleared_pence,locked_at) VALUES(?,?,?,?,?)",
                (account, period_end, statement_pence, p["cleared_pence"], ts))
    con.execute("INSERT INTO audit(tx,field,old,new,at) VALUES(?,?,?,?,?)", (f"account:{account}", "reconciled", "", period_end, ts))
    con.commit()
    return {**p, "locked": True, "difference_pence": 0, "reconciled": n}


# ---------------------------------------------------------------- read models

def state(con) -> dict:
    accounts = []
    for a in con.execute("SELECT * FROM accounts ORDER BY rowid"):
        counts = {s: 0 for s in STATUSES}
        for r in con.execute("SELECT status, COUNT(*) n FROM transactions WHERE account=? GROUP BY status", (a["id"],)):
            counts[r["status"]] = r["n"]
        last = con.execute("SELECT date, balance_pence FROM transactions WHERE account=? AND balance_pence IS NOT NULL "
                           "ORDER BY date DESC, import_id DESC, seq DESC LIMIT 1", (a["id"],)).fetchone()
        rec = con.execute("SELECT period_end, locked_at FROM reconciliations WHERE account=? ORDER BY period_end DESC LIMIT 1",
                          (a["id"],)).fetchone()
        accounts.append({**dict(a), "counts": counts,
                         "latest_balance_pence": last["balance_pence"] if last else None,
                         "latest_date": last["date"] if last else None,
                         "reconciled_to": rec["period_end"] if rec else None})
    ventures = [dict(v) for v in con.execute("SELECT * FROM ventures ORDER BY ord")]
    lanes = [dict(l) for l in con.execute("SELECT * FROM lanes ORDER BY ord")]
    lane_counts = {r["lane"]: {"total": r["t"], "done": r["d"], "in": r["i"], "out": r["o"]} for r in con.execute(
        "SELECT lane, COUNT(*) t, SUM(status IN ('checked','reconciled')) d, "
        "SUM(CASE WHEN pence>0 THEN pence ELSE 0 END) i, SUM(CASE WHEN pence<0 THEN -pence ELSE 0 END) o "
        "FROM transactions WHERE id NOT IN (SELECT tx FROM stripe_splits) GROUP BY lane")}
    # A split payout counts once per lane, at the share each lane contributed (Stripe lanes spec 1.3)
    for r in con.execute("SELECT s.lane, s.net, t.status FROM stripe_splits s JOIN transactions t ON t.id=s.tx"):
        c = lane_counts.setdefault(r["lane"], {"total": 0, "done": 0, "in": 0, "out": 0})
        c["total"] += 1
        c["done"] += r["status"] in ("checked", "reconciled")
        c["in" if r["net"] > 0 else "out"] += abs(r["net"])
    imports = [dict(r) for r in con.execute("SELECT * FROM imports ORDER BY id DESC LIMIT 5")]
    return {"accounts": accounts, "ventures": ventures, "lanes": lanes, "lane_counts": lane_counts,
            "categories": CATEGORIES, "imports": imports}


def list_tx(con, status: str | None = None, account: str | None = None, lane: str | None = None,
            venture: str | None = None, payee: str | None = None, limit: int = 500, search: str | None = None,
            start: str | None = None, end: str | None = None, category: str | None = None, spend_categories=None, account_ids=None) -> list[dict]:
    q, args = "SELECT t.* FROM transactions t LEFT JOIN lanes l ON l.id=t.lane WHERE 1=1", []
    if status == "open":
        q += " AND t.status IN ('new','flagged')"
    elif status == "done":
        q += " AND t.status IN ('checked','reconciled')"
    elif status:
        q += " AND t.status=?"; args.append(status)
    if account:
        q += " AND t.account=?"; args.append(account)
    if lane:
        q += " AND t.lane=?"; args.append(lane)
    if venture:
        q += " AND l.venture=?"; args.append(venture)
    if payee:
        q += " AND t.payee_clean=?"; args.append(payee)
    if start:
        q += " AND t.date>=?"; args.append(start)
    if end:
        q += " AND t.date<=?"; args.append(end)
    if category == "Unclassified":
        q += " AND COALESCE(t.category, '')=''"
    elif category:
        q += " AND t.category=?"; args.append(category)
    if spend_categories is not None:
        q += " AND t.pence<0 AND COALESCE(t.transfer_pair,'')='' AND COALESCE(t.lane,'')!='transfer'"
        q += " AND COALESCE(NULLIF(t.category,''),'Unclassified') IN (" + ",".join("?" for _ in spend_categories) + ")"
        args.extend(spend_categories)
    if account_ids is not None:
        q += " AND t.account IN (" + ",".join("?" for _ in account_ids) + ")"
        args.extend(account_ids)
    if search:
        q += " AND (instr(lower(COALESCE(t.note, '')), lower(?)) > 0 OR instr(lower(t.payee_clean), lower(?)) > 0)"
        args.extend((search, search))
    q += " ORDER BY t.date DESC, t.import_id DESC, t.seq DESC LIMIT ?"; args.append(limit)
    return [dict(r) for r in con.execute(q, args)]


def audit_for(con, tid: str) -> list[dict]:
    return [dict(r) for r in con.execute("SELECT * FROM audit WHERE tx=? ORDER BY id", (tid,))]


def decode_upload(body: dict) -> bytes:
    if body.get("content_b64"):
        return base64.b64decode(body["content_b64"])
    return (body.get("content") or "").encode("utf-8")


def read_config(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))
