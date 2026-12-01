"""Local data for Daybook's cashflow scenarios. Planning never changes the ledger."""
from calendar import monthrange
from datetime import date, timedelta

import daily
import recurring


def month_add(day, count, anchor):
    year, month = divmod(day.year * 12 + day.month - 1 + count, 12)
    month += 1
    return date(year, month, min(anchor, monthrange(year, month)[1]))


def inputs(con, config, today=None):
    today = today or date.today()
    horizon = month_add(today.replace(day=1), 3, 1)
    items = recurring.payload(con, config, today)
    reviewed = {item["id"]: item["review"] for item in items}
    events = []
    posted_today = {(a, p, _match(n)) for a, p, n in con.execute(
        "SELECT account,pence,payee_clean FROM transactions WHERE date=?", (today.isoformat(),)
    )}
    keys = set()

    def add(key, account, day, pence, label, evidence):
        natural = (account, pence, _match(label))
        if today <= day < horizon and (day != today or natural not in posted_today) and (day, natural) not in keys:
            keys.add((day, natural))
            events.append(dict(id=f"{key}:{day}", account=account, date=day.isoformat(), pence=pence,
                               label=label, evidence=evidence))

    for i, item in enumerate(config.get("due", [])):
        if item["pence"] < 0 and "date" not in item:
            schedule = next((entry for entry in items if entry["source"].startswith("Scheduled") and
                             entry["account"] == (item.get("account") or "") and entry["name"] == item["label"] and
                             entry["source"] == f"Scheduled · day {item['day']}"), None)
            if schedule and reviewed[schedule["id"]].get("action") in ("Ended", "Dismiss"):
                continue
        dates = [date.fromisoformat(item["date"])] if "date" in item else [
            month_add(today, offset, item["day"]) for offset in range(3)
        ]
        for day in dates:
            add(f"scheduled:{i}", item.get("account") or "", day, item["pence"], item["label"], "Daybook schedule")

    omitted = []
    for item in items:
        review = item["review"]
        if item["source"].startswith("Scheduled") or review.get("action") in ("Ended", "Dismiss"):
            continue
        if not review.get("confirmed") or not item.get("last") or not item["current"]:
            omitted.append({"account": item["account"], "name": item["name"], "reason": "Date or recurrence needs confirmation"})
            continue
        day = anchor = date.fromisoformat(item["last"])
        cadence = item["cadence"]
        while day < horizon:
            if day > anchor:
                add(item["id"], item["account"], day, -item["pence"], item["name"], "Confirmed pattern · estimated date")
            day = day + timedelta(days=7 if cadence == "Weekly" else 14) if cadence in ("Weekly", "Fortnightly") else month_add(
                day, {"Monthly": 1, "Quarterly": 3, "Yearly": 12}[cadence], anchor.day)
    return {"today":today.isoformat(), "end":(horizon - timedelta(days=1)).isoformat(),
            "balances":daily.balances(con,config), "events":sorted(events,key=lambda row: (row["date"],row["pence"])),
            "omitted":omitted}


def _match(value):
    return "".join(c for c in value.casefold() if c.isalnum())
