"""Read-only recurring-payment detection and locally recorded review decisions."""
from collections import defaultdict
from datetime import date
from hashlib import sha256
import json
import re
from statistics import median
from uuid import uuid4

import daily

CADENCES = {"Weekly": (5, 9, 52), "Fortnightly": (12, 16, 26), "Monthly": (26, 34, 12),
            "Quarterly": (85, 98, 4), "Yearly": (355, 375, 1)}
PRIORITIES = ("Protect", "Maintain", "Review", "Unclassified")
ACTIONS = ("", "Keep", "Compare alternatives", "Reduce", "Check cancellation terms", "Ended", "Dismiss")


def _name(s):
    return " ".join(re.findall(r"\w+", s.casefold()))


def _key(*parts):
    return sha256(repr(parts).encode()).hexdigest()[:24]


def _suggest(label, category):
    text = f"{label} {category}".lower()
    if re.search(r"\b(rent|mortgage|council tax|electricity|gas bill|water bill|childcare|court fine)\b", text):
        return "Protect", "Its name or category suggests a household obligation."
    if re.search(r"\b(insurance|debt|loan|broadband|mobile phone|accounting)\b", text):
        return "Maintain", "Its name or category suggests a contract or operating cost."
    if re.search(r"\b(subscription|subscriptions|streaming|membership|netflix|spotify|adobe)\b", text):
        return "Review", "Its name or category suggests a subscription. Check what relies on it."
    return "Unclassified", "The statement alone does not establish what depends on this payment."


def payload(con, config, today=None):
    today = today or date.today()
    accounts = {a["id"]: a for a in config["accounts"]}
    grouped = defaultdict(list)
    for row in con.execute("""SELECT account, date, pence, payee_clean, category
        FROM transactions WHERE pence < 0 AND COALESCE(lane,'') <> 'transfer'
        ORDER BY date, import_id, seq"""):
        grouped[row["account"], _name(row["payee_clean"])].append(row)
    items = []
    scheduled = set()
    for due in config.get("due", []):
        if due["pence"] >= 0 or "date" in due or "day" not in due:
            continue
        key = (due.get("account") or "", _name(due["label"]), -due["pence"])
        if key in scheduled:
            continue
        scheduled.add(key)
        items.append(dict(id=_key("plan", *key[:2], due["day"]), name=due["label"], account=key[0],
                          pence=key[2], cadence="Monthly", source=f"Scheduled · day {due['day']}", current=True))
    for (account, payee), rows in grouped.items():
        clusters = []
        for row in rows:
            amount = -row["pence"]
            cluster = next((c for c in clusters if abs(amount + c[0]["pence"]) <= -c[0]["pence"] * .15), None)
            if cluster is None:
                clusters.append([row])
            else:
                cluster.append(row)
        for cluster in clusters:
            by_date = {r["date"]: r for r in cluster}
            dates = [date.fromisoformat(d) for d in by_date]
            gaps = [(b - a).days for a, b in zip(dates, dates[1:])]
            if not gaps:
                continue
            cadence = next((name for name, (lo, hi, _) in CADENCES.items() if lo <= gaps[-1] <= hi), None)
            if not cadence:
                continue
            lo, hi, _ = CADENCES[cadence]
            run = 1
            for gap in reversed(gaps):
                if not lo <= gap <= hi:
                    break
                run += 1
            latest = cluster[-1]
            amount = round(median(-by_date[d.isoformat()]["pence"] for d in dates[-run:]))
            if (account, payee, amount) in scheduled:
                continue
            current = (today - dates[-1]).days <= hi * 2
            items.append(dict(id=_key("statement", account, payee, -cluster[0]["pence"]), account=account,
                              name=latest["payee_clean"], category=latest["category"], pence=amount, cadence=cadence,
                              source=f"Statement pattern · {run} payments" + ("" if current else " · needs reconfirming"),
                              current=current, count=run, last=latest["date"]))
    for row in con.execute("SELECT value FROM settings WHERE key LIKE 'recurring:manual:%'"):
        item = json.loads(row["value"])
        items.append(dict(item, source="Added manually", current=True))
    reviews = {r["key"].removeprefix("recurring:review:"): json.loads(r["value"])
               for r in con.execute("SELECT key,value FROM settings WHERE key LIKE 'recurring:review:%'")}
    for item in items:
        account = accounts.get(item["account"], {})
        item["venture"] = account.get("venture", "")
        item["owner"] = account.get("owner", "")
        item["priority"], item["reason"] = _suggest(item["name"], item.pop("category", "") or "")
        item["review"] = reviews.get(item["id"], {})
        item["yearly"] = item["pence"] * CADENCES[item["cadence"]][2]
    return items


def save(con, config, body):
    if body.get("manual"):
        name = str(body.get("name", "")).strip()
        account, cadence, pence = body.get("account"), body.get("cadence"), body.get("pence")
        if not name or account not in {a["id"] for a in config["accounts"]} or cadence not in CADENCES:
            raise ValueError("Enter a name and choose an account and frequency.")
        if type(pence) is not int or not 0 < pence <= 100_000_000_000:
            raise ValueError("Enter a payment amount greater than zero.")
        ident = uuid4().hex
        daily.set_setting(con, "recurring:manual:" + ident,
                          dict(id=ident, name=name[:160], account=account, cadence=cadence, pence=pence))
        return
    ident, priority, action = body.get("id", ""), body.get("priority", ""), body.get("action", "")
    target = body.get("target")
    if not re.fullmatch(r"[0-9a-f]{24}|[0-9a-f]{32}", ident) or priority not in ("", *PRIORITIES) or action not in ACTIONS:
        raise ValueError("Invalid outgoing review.")
    if target is not None and (type(target) is not int or not 0 <= target <= 100_000_000_000):
        raise ValueError("Enter a valid comparison amount.")
    daily.set_setting(con, "recurring:review:" + ident, dict(priority=priority, action=action, target=target,
                      note=str(body.get("note", ""))[:1000], confirmed=body.get("confirmed") is True))
