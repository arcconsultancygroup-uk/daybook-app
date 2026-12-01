"""Daybook net worth: a personal balance sheet in layers, plus an intellectual property pipeline.

Headline = cash + owed to you + things you own + business interests - what you owe.
Intellectual property counts only at evidenced value (a sale, licence, signed offer or earnings);
its cost to recreate is shown as a guide, never as value. Contingent items and family money stay out.
Design notes: README, sections Routing and Stripe, and Net worth.
"""
from __future__ import annotations

from datetime import date

import core as M
import daily as D

SCHEMA = """
CREATE TABLE IF NOT EXISTS assets(
  id INTEGER PRIMARY KEY, kind TEXT, name TEXT, owner TEXT, used_by TEXT, value_pence INTEGER, basis TEXT,
  evidence TEXT, valued_on TEXT, confidence TEXT, note TEXT, at TEXT);
CREATE TABLE IF NOT EXISTS ip_assets(
  id INTEGER PRIMARY KEY, name TEXT, owner TEXT, venture TEXT, kind TEXT, stage TEXT, protection TEXT,
  reference_hours REAL, evidence TEXT, evidenced_pence INTEGER, earned_pence INTEGER, next_step TEXT, note TEXT, at TEXT);
"""
ASSET_KINDS = ["Equipment", "Computer and phone", "Vehicle", "Valuable", "Receivable", "Pension", "Other"]
BASES = ["Resale value (sold listings)", "Purchase price", "Agreed amount", "Provider statement", "Estimate"]
CONFIDENCE = ["High", "Medium", "Low"]
IP_KINDS = ["Software", "Framework or method", "Brand", "Creative work", "Data or archive", "Course or teaching", "Domain"]
# Capturing to earning: how an idea becomes an asset that pays
IP_STAGES = ["Captured", "Protected", "Packaged", "Published", "Earning"]
IP_PROTECTION = ["Copyright (automatic)", "Trade mark applied", "Trade mark registered", "Domain held", "Licence written", "None yet"]


def init(con) -> None:
    con.executescript(SCHEMA)
    with con:
        con.execute("BEGIN IMMEDIATE")
        columns = {r["name"] for r in con.execute("PRAGMA table_info(assets)")}
        for name, definition in (("quantity", "INTEGER NOT NULL DEFAULT 1 CHECK(quantity > 0)"),
                                 ("paid_pence", "INTEGER"), ("paid_on", "TEXT")):
            if name not in columns:
                con.execute(f"ALTER TABLE assets ADD COLUMN {name} {definition}")


def _age_years(day: str | None) -> float:
    try:
        return (date.today() - date.fromisoformat(day)).days / 365.25
    except (TypeError, ValueError):
        return 99.0


def payload(con, config: dict) -> dict:
    accounts = {a["id"]: a for a in config.get("accounts", [])}
    ventures = {v["id"]: v for v in config.get("ventures", [])}
    bals = D.balances(con, config)
    layers: dict[str, dict] = {}

    def layer(key, title, items, counted=True, note=""):
        total = sum(i["pence"] for i in items if i.get("pence") is not None)
        layers[key] = {"title": title, "items": items, "total": total, "counted": counted, "note": note}

    # 1. Cash: personal and sole-trade balances in credit (overdrafts are owed, layer 6, so nothing counts twice)
    cash = [{"name": b["name"], "pence": b["pence"], "source": b["src"], "date": b["date"]}
            for b in bals if b["owner"] == "you" and b["pence"] is not None and b["pence"] > 0]
    layer("cash", "Cash", cash)

    # 2. Owed to you: receivables from config, and director's loans each company owes you
    owed = [{"name": r["name"], "pence": r["pence"], "source": r.get("source", "Recorded"), "date": r.get("date")}
            for r in config.get("receivables", []) if r.get("counted", True)]
    dl = {}
    for t in con.execute("SELECT t.account, t.pence, t.category FROM transactions t WHERE t.category IN "
                         "(\"Director's loan in\", \"Director's loan out\")"):
        a = accounts.get(t["account"], {})
        if a.get("owner") == "company":  # in the company's books: money in from you raises what it owes you
            dl[a.get("venture")] = dl.get(a.get("venture"), 0) + t["pence"]
    for v, p in dl.items():
        if p:
            owed.append({"name": f"Director's loan: {ventures.get(v, {}).get('name', v)} owes you", "pence": p,
                         "source": "Confirmed director's loan entries", "date": None})
    layer("owed", "Owed to you", owed)

    # 3. Things you own (including kit you own and lend to a venture)
    things = [dict(a) for a in con.execute("SELECT * FROM assets WHERE owner='you' AND kind NOT IN ('Pension','Receivable')")]
    owned = [{"name": a["name"] + (f" (used by {ventures.get(a['used_by'], {}).get('name', a['used_by'])})" if a["used_by"] else ""),
              "quantity": a["quantity"], "paid_pence": a["paid_pence"],
              "pence": None if a["value_pence"] is None else a["quantity"] * a["value_pence"], "source": a["basis"] or "No value yet", "date": a["valued_on"],
              "stale": _age_years(a["valued_on"]) > 0.5, "id": a["id"]} for a in things]
    layer("owned", "Things you own", owned, note="Valued at what they would sell for today, not what they cost.")

    # 4. Business interests: your share of each company's net assets
    shares = config.get("shareholdings", {})
    biz = []
    for vid, v in ventures.items():
        if v.get("owner") != "company":
            continue
        pct = shares.get(vid)
        co_cash = sum(b["pence"] for b in bals if b["venture"] == vid and b["pence"] is not None)
        co_assets = sum((a["value_pence"] or 0) * a["quantity"] for a in con.execute("SELECT value_pence, quantity FROM assets WHERE owner=?", (vid,)))
        nav = co_cash + co_assets - max(0, dl.get(vid, 0))
        if pct is None:
            biz.append({"name": f"{v['name']}: shareholding not recorded", "pence": None, "source": "Add your % in config", "date": None})
        elif v.get("limited_by_guarantee"):
            biz.append({"name": f"{v['name']}: limited by guarantee, members own no share of its value", "pence": 0, "source": "Company type", "date": None})
        else:
            biz.append({"name": f"{v['name']} ({pct}% of net assets {nav / 100:,.2f})", "pence": round(max(0, nav) * pct / 100),
                        "source": "Share of company cash and assets less what it owes you", "date": None})
    layer("biz", "Business interests", biz)

    # 5. Intellectual property: evidenced value only
    ips = [dict(r) for r in con.execute("SELECT * FROM ip_assets ORDER BY id")]
    rate = config.get("ip_reference_rate_pence", 60000)  # a day rate for the cost-to-recreate guide
    ip_items = [{"name": i["name"], "pence": i["evidenced_pence"] or 0, "stage": i["stage"], "reference": round((i["reference_hours"] or 0) / 7.5 * rate),
                 "earned": i["earned_pence"] or 0, "source": i["evidence"] or "No market evidence yet", "id": i["id"]} for i in ips]
    layer("ip", "Intellectual property (evidenced)", ip_items,
          note="Counts only a sale, licence, signed offer or earnings. The cost to recreate is a guide, not value.")

    # 6. What you owe: the debt list, overdrafts included once
    debts = [{"name": d["c"], "pence": -d["b"], "source": "Debt list", "date": None} for d in config.get("debts", [])]
    layer("owe", "What you owe", debts)

    # 7. Contingent: shown as "if" lines
    cover_yes = sum(d["b"] for d in config.get("debts", []) if d.get("cover") == "yes")
    contingent = []
    if config.get("student_loan_pence"):
        contingent.append({"name": "Student loan (repaid only above an income threshold)", "pence": -config["student_loan_pence"], "source": "Debt register", "date": None})
    if cover_yes:
        contingent.append({"name": "If a Debt Relief Order is approved: qualifying debts written off", "pence": cover_yes, "source": "Debt list, cover = yes", "date": None})
    for c in config.get("contingent", []):
        contingent.append({"name": c["name"], "pence": c.get("pence"), "source": c.get("source", "Recorded"), "date": c.get("date")})
    layer("ifs", "What changes if", contingent, counted=False)

    # 8. Pensions, shown apart (cannot be spent now)
    pens = [{"name": a["name"], "pence": None if a["value_pence"] is None else a["value_pence"] * a["quantity"], "source": a["basis"], "date": a["valued_on"]}
            for a in con.execute("SELECT * FROM assets WHERE kind='Pension' AND owner='you'")]
    layer("pension", "Pensions", pens, counted=False)

    headline = sum(layers[k]["total"] for k in ("cash", "owed", "owned", "biz", "owe"))
    with_ip = headline + layers["ip"]["total"]
    missing = sum(1 for i in owned if i["pence"] is None) + sum(1 for i in biz if i["pence"] is None)
    return {"inventory_version": 1, "headline": headline, "with_ip": with_ip, "if_dro": headline + cover_yes, "layers": layers,
            "ip_reference_total": sum(i["reference"] for i in ip_items), "ip_earned_total": sum(i["earned"] for i in ip_items),
            "missing_values": missing,
            "lists": {"asset_kinds": ASSET_KINDS, "bases": BASES, "confidence": CONFIDENCE, "ip_kinds": IP_KINDS,
                      "ip_stages": IP_STAGES, "ip_protection": IP_PROTECTION}}


def save_asset(con, a: dict) -> int:
    f = ("kind", "name", "owner", "used_by", "value_pence", "basis", "evidence", "valued_on", "confidence", "note")
    if (a.get("name") or "").strip() == "" or a.get("kind") not in ASSET_KINDS:
        raise ValueError("Give the item a name and a kind.")
    if "quantity" in a and (type(a["quantity"]) is not int or a["quantity"] < 1):
        raise ValueError("Quantity must be a positive whole number.")
    if a.get("paid_pence") is not None and (type(a["paid_pence"]) is not int or a["paid_pence"] < 0):
        raise ValueError("Enter a valid purchase price.")
    if a.get("paid_on"):
        date.fromisoformat(a["paid_on"])
    f += tuple(key for key in ("quantity", "paid_pence", "paid_on") if key in a)
    if a.get("id"):
        f = tuple(key for key in f if key in a)
    vals = [a.get(k) for k in f]
    if a.get("id"):
        con.execute(f"UPDATE assets SET {', '.join(k + '=?' for k in f)}, at=? WHERE id=?", vals + [M.now(), a["id"]])
        con.commit()
        return a["id"]
    cur = con.execute(f"INSERT INTO assets({', '.join(f)}, at) VALUES({', '.join('?' * len(f))}, ?)", vals + [M.now()])
    con.commit()
    return cur.lastrowid


def save_ip(con, i: dict) -> int:
    f = ("name", "owner", "venture", "kind", "stage", "protection", "reference_hours", "evidence", "evidenced_pence", "earned_pence", "next_step", "note")
    if (i.get("name") or "").strip() == "" or i.get("stage") not in IP_STAGES:
        raise ValueError("Give the IP a name and a stage.")
    if i.get("evidenced_pence") and (i.get("evidence") or "").strip() == "":
        raise ValueError("A value needs its evidence: a sale, licence, signed offer or earnings.")
    vals = [i.get(k) for k in f]
    if i.get("id"):
        con.execute(f"UPDATE ip_assets SET {', '.join(k + '=?' for k in f)}, at=? WHERE id=?", vals + [M.now(), i["id"]])
        con.commit()
        return i["id"]
    cur = con.execute(f"INSERT INTO ip_assets({', '.join(f)}, at) VALUES({', '.join('?' * len(f))}, ?)", vals + [M.now()])
    con.commit()
    return cur.lastrowid
