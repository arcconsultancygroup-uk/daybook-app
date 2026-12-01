"""Daybook daily layer: open and close the day, balances, due dates, moves, debts, lessons.

Personal content (debts, moves, due dates, baselines) comes from the private config.
Lesson text is general education and lives in static/lessons.json.
"""
from __future__ import annotations

import calendar
import json
from datetime import date, timedelta
from pathlib import Path

import core as M

SCHEMA = """
CREATE TABLE IF NOT EXISTS checkins(
  id INTEGER PRIMARY KEY, day TEXT, kind TEXT, balances TEXT, note TEXT, feeling TEXT, at TEXT,
  UNIQUE(day, kind));
CREATE TABLE IF NOT EXISTS moves(id TEXT PRIMARY KEY, done INTEGER, at TEXT);
CREATE TABLE IF NOT EXISTS creditor_status(creditor TEXT PRIMARY KEY, status TEXT, day TEXT, note TEXT, at TEXT);
CREATE TABLE IF NOT EXISTS settings(key TEXT PRIMARY KEY, value TEXT);
CREATE TABLE IF NOT EXISTS lessons(id TEXT PRIMARY KEY, n_right INTEGER DEFAULT 0, n_wrong INTEGER DEFAULT 0, last_at TEXT, last_ok INTEGER);
"""
CRED_STATUSES = ["Not started", "Letter sent", "Reply due", "Reply received", "Disputed / on hold", "Agreed", "Cleared"]


def init(con) -> None:
    con.executescript(SCHEMA)
    con.commit()


def today() -> str:
    return date.today().isoformat()


# ---------------------------------------------------------------- balances

def balances(con, config: dict) -> list[dict]:
    """Latest known balance per account: the newest of check-in, imported statement and baseline."""
    out = []
    checks = [json.loads(r["balances"] or "{}") | {"_day": r["day"]} for r in
              con.execute("SELECT day, balances FROM checkins WHERE balances IS NOT NULL ORDER BY day DESC, id DESC")]
    for a in config["accounts"]:
        cands = []
        b = a.get("baseline")
        if b:
            cands.append((b["date"], 0, b["pence"], b["src"]))
        r = con.execute("SELECT date, balance_pence FROM transactions WHERE account=? AND balance_pence IS NOT NULL "
                        "ORDER BY date DESC, import_id DESC, seq DESC LIMIT 1", (a["id"],)).fetchone()
        if r:
            cands.append((r["date"], 1, r["balance_pence"], "Statement " + _short(r["date"])))
        for c in checks:
            if a["id"] in c and c[a["id"]] is not None:
                cands.append((c["_day"], 2, int(c[a["id"]]), "Your check-in " + _short(c["_day"])))
                break
        # A statement dated after today (banks sometimes forward-date) never outranks today's check-in.
        cands = [(min(c[0], today()),) + c[1:] for c in cands]
        best = max(cands) if cands else None
        out.append({"id": a["id"], "name": a["name"], "owner": a["owner"], "venture": a.get("venture", ""),
                    "pence": best[2] if best else None, "date": best[0] if best else None, "src": best[3] if best else "Not seen"})
    return out


def _short(d: str) -> str:
    return date.fromisoformat(d).strftime("%-d %b")


# ---------------------------------------------------------------- due dates

def upcoming(config: dict, bals: list[dict], days: int = 10) -> list[dict]:
    t0 = date.today()
    horizon = t0 + timedelta(days=days)
    bal = {b["id"]: b["pence"] for b in bals}
    items = []
    for d in config.get("due", []):
        if "date" in d:
            dates = [date.fromisoformat(d["date"])]
        else:
            dates = []
            for k in range(0, 2):
                y, m = (t0.year + (t0.month - 1 + k) // 12), (t0.month - 1 + k) % 12 + 1
                dates.append(date(y, m, min(d["day"], calendar.monthrange(y, m)[1])))
        for dt in dates:
            if t0 <= dt <= horizon:
                short = d["pence"] < 0 and bal.get(d.get("account")) is not None and bal[d["account"]] + d["pence"] < 0
                items.append({"label": d["label"], "date": dt.isoformat(), "pence": d["pence"], "account": d.get("account"),
                              "days": (dt - t0).days, "short": short})
    return sorted(items, key=lambda x: x["date"])


# ---------------------------------------------------------------- check-ins and streak

def checkin(con, kind: str, balances_in: dict | None, note: str, feeling: str) -> dict:
    if kind not in ("open", "close"):
        raise ValueError("kind must be open or close")
    con.execute("INSERT INTO checkins(day,kind,balances,note,feeling,at) VALUES(?,?,?,?,?,?) "
                "ON CONFLICT(day,kind) DO UPDATE SET balances=excluded.balances, note=excluded.note, feeling=excluded.feeling, at=excluded.at",
                (today(), kind, json.dumps(balances_in) if balances_in else None, note or "", feeling or "", M.now()))
    con.commit()
    return day_state(con)


def day_state(con) -> dict:
    rows = {r["kind"]: dict(r) for r in con.execute("SELECT * FROM checkins WHERE day=?", (today(),))}
    days = {r["day"]: r["n"] for r in con.execute("SELECT day, COUNT(*) n FROM checkins GROUP BY day")}
    streak, d = 0, date.today()
    if today() not in days:
        d -= timedelta(days=1)
    while d.isoformat() in days:
        streak += 1
        d -= timedelta(days=1)
    week = []
    for k in range(6, -1, -1):
        dd = (date.today() - timedelta(days=k)).isoformat()
        kinds = [r["kind"] for r in con.execute("SELECT kind FROM checkins WHERE day=?", (dd,))]
        week.append({"day": dd, "open": "open" in kinds, "close": "close" in kinds})
    return {"open": rows.get("open"), "close": rows.get("close"), "streak": streak, "week": week}


# ---------------------------------------------------------------- moves, debts, settings

def moves(con, config: dict) -> list[dict]:
    done = {r["id"]: r for r in con.execute("SELECT * FROM moves")}
    return [{**m, "done": bool(done[m["id"]]["done"]) if m["id"] in done else False,
             "at": done[m["id"]]["at"] if m["id"] in done else None} for m in config.get("moves", [])]


def set_move(con, mid: str, done: bool) -> None:
    con.execute("INSERT INTO moves(id,done,at) VALUES(?,?,?) ON CONFLICT(id) DO UPDATE SET done=excluded.done, at=excluded.at",
                (mid, int(done), M.now()))
    con.commit()


def debts(con, config: dict) -> dict:
    st = {r["creditor"]: dict(r) for r in con.execute("SELECT * FROM creditor_status")}
    items = [{**d, "status": st.get(d["c"], {}).get("status", "Not started"), "day": st.get(d["c"], {}).get("day", ""),
              "note": st.get(d["c"], {}).get("note", "")} for d in config.get("debts", [])]
    items.sort(key=lambda d: -d["b"])
    tot = sum(d["b"] for d in items)
    by = lambda k: sum(d["b"] for d in items if d["cover"] == k)
    return {"items": items, "total": tot, "yes": by("yes"), "ask": by("ask"), "no": by("no"),
            "student_loan": config.get("student_loan_pence"), "statuses": CRED_STATUSES,
            "limits": config.get("dro_limits", {}), "spare_pence": get_setting(con, "dro_spare_pence")}


def set_creditor(con, creditor: str, status: str, day: str, note: str = "") -> None:
    if status not in CRED_STATUSES:
        raise ValueError("bad status")
    old = con.execute("SELECT status FROM creditor_status WHERE creditor=?", (creditor,)).fetchone()
    con.execute("INSERT INTO creditor_status(creditor,status,day,note,at) VALUES(?,?,?,?,?) ON CONFLICT(creditor) DO UPDATE SET "
                "status=excluded.status, day=excluded.day, note=excluded.note, at=excluded.at", (creditor, status, day, note, M.now()))
    con.execute("INSERT INTO audit(tx,field,old,new,at) VALUES(?,?,?,?,?)",
                (f"creditor:{creditor}", "status", old["status"] if old else "Not started", status, M.now()))
    con.commit()


def get_setting(con, key: str):
    r = con.execute("SELECT value FROM settings WHERE key=?", (key,)).fetchone()
    return json.loads(r["value"]) if r else None


def set_setting(con, key: str, value) -> None:
    con.execute("INSERT INTO settings(key,value) VALUES(?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value", (key, json.dumps(value)))
    con.commit()


# ---------------------------------------------------------------- lessons

def lesson_of_day(con, lessons: list[dict], focus: list[str] | tuple = ()) -> dict | None:
    """Spaced lessons. Tracks in `focus` (the owner's chosen goals) come first among lessons not yet seen."""
    prog = {r["id"]: dict(r) for r in con.execute("SELECT * FROM lessons")}
    t0 = date.today()

    def due(l):
        p = prog.get(l["id"])
        if p is None:
            return True
        if p["last_ok"]:
            # spaced: right answers come back after 3, then 9, then 27 days
            gap = 3 ** min(p["n_right"], 4)
        else:
            gap = 2
        return date.fromisoformat(p["last_at"][:10]) + timedelta(days=gap) <= t0

    pool = [l for l in lessons if due(l)] or lessons
    pool.sort(key=lambda l: (l["id"] in prog, l.get("track") not in focus, prog.get(l["id"], {}).get("n_right", 0)))
    today_done = [l for l in lessons if prog.get(l["id"], {}).get("last_at", "")[:10] == t0.isoformat()]
    fresh_focus = [l for l in pool if l["id"] not in prog and l.get("track") in focus]
    pool = fresh_focus or pool
    pick = today_done[0] if today_done else pool[t0.toordinal() % min(3, len(pool))] if pool else None
    if pick is None:
        return None
    p = prog.get(pick["id"], {})
    return {**pick, "answered_today": p.get("last_at", "")[:10] == t0.isoformat(), "last_ok": p.get("last_ok"),
            "mastered": sum(1 for v in prog.values() if v["n_right"] >= 2), "total": len(lessons)}


def answer_lesson(con, lid: str, ok: bool) -> None:
    con.execute("INSERT INTO lessons(id,n_right,n_wrong,last_at,last_ok) VALUES(?,?,?,?,?) ON CONFLICT(id) DO UPDATE SET "
                "n_right=n_right+excluded.n_right, n_wrong=n_wrong+excluded.n_wrong, last_at=excluded.last_at, last_ok=excluded.last_ok",
                (lid, int(ok), int(not ok), M.now(), int(ok)))
    con.commit()


def load_lessons(static_dir: Path) -> list[dict]:
    return json.loads((static_dir / "lessons.json").read_text(encoding="utf-8"))


def today_payload(con, config: dict, lessons: list[dict]) -> dict:
    bals = balances(con, config)
    mine = [b for b in bals if b["owner"] == "you" and b["pence"] is not None]
    d = debts(con, config)
    open_tx = con.execute("SELECT COUNT(*) FROM transactions WHERE status='new'").fetchone()[0]
    flagged = con.execute("SELECT COUNT(*) FROM transactions WHERE status='flagged'").fetchone()[0]
    return {"date": today(), "balances": bals,
            "cash": sum(b["pence"] for b in mine if b["pence"] > 0),
            "overdrawn": sum(b["pence"] for b in mine if b["pence"] < 0),
            "owed": d["total"], "could_clear": d["yes"],
            "upcoming": upcoming(config, bals), "moves": moves(con, config), "day": day_state(con),
            "lesson": lesson_of_day(con, lessons, config.get("preferences", {}).get("lesson_tracks", [])), "to_check": open_tx, "flagged": flagged}


# ---------------------------------------------------------------- accounts screen

def account_history(con, config: dict) -> dict:
    """Balance over time per account: baseline, end-of-day statement balances, and check-ins. Dates clamp to today."""
    hist: dict[str, dict[str, int]] = {a["id"]: {} for a in config["accounts"]}
    for a in config["accounts"]:
        b = a.get("baseline")
        if b:
            hist[a["id"]][b["date"]] = b["pence"]
    for r in con.execute("SELECT account, date, balance_pence FROM transactions WHERE balance_pence IS NOT NULL "
                         "ORDER BY date, import_id, seq"):
        if r["account"] in hist:
            hist[r["account"]][min(r["date"], today())] = r["balance_pence"]
    for r in con.execute("SELECT day, balances FROM checkins WHERE balances IS NOT NULL ORDER BY day, id"):
        for acc, v in json.loads(r["balances"]).items():
            if acc in hist and v is not None:
                hist[acc][r["day"]] = int(v)
    return {k: sorted(v.items()) for k, v in hist.items()}


def accounts_payload(con, config: dict) -> dict:
    counts = {r["account"]: {"total": r["t"], "done": r["d"], "last": r["l"]} for r in con.execute(
        "SELECT account, COUNT(*) t, SUM(status IN ('checked','reconciled')) d, MAX(date) l FROM transactions GROUP BY account")}
    imports = {r["account"]: r["at"] for r in con.execute("SELECT account, MAX(at) at FROM imports GROUP BY account")}
    return {"balances": balances(con, config), "history": account_history(con, config), "counts": counts, "imports": imports,
            "providers": {a["id"]: a.get("provider", "") for a in config["accounts"]}}
