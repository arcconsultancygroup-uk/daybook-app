"""Read-only, month-scoped statement and forecast evidence for the spending calendar."""
from calendar import monthrange
from datetime import date

import analysis
import planner


def month(con, config, month_key="", account="", today=None):
    today = today or date.today()
    first = date.fromisoformat(month_key + "-01") if month_key else today.replace(day=1)
    last = first.replace(day=monthrange(first.year, first.month)[1])
    if account and not con.execute("SELECT 1 FROM accounts WHERE id=?", (account,)).fetchone():
        raise ValueError("Choose a known account.")
    records = []
    query = """SELECT t.date,t.pence,t.payee_clean,t.account,t.source,t.status,t.lane,
                      t.category,t.transfer_pair FROM transactions t
               WHERE date BETWEEN ? AND ? AND (?='' OR account=?)
               ORDER BY date,import_id,seq"""
    for row in con.execute(query, (first.isoformat(), last.isoformat(), account, account)):
        tx = dict(row)
        if not tx["pence"] or analysis._is_transfer(tx) or analysis._is_owner_company(tx):
            continue
        records.append(dict(day=tx["date"], name=tx["payee_clean"], account=tx["account"],
                            amount=abs(tx["pence"]), kind="spent" if tx["pence"] < 0 else "income",
                            source=tx["source"] or "Imported ledger", status=tx["status"]))
    horizon = planner.month_add(today.replace(day=1), 3, 1)
    if first < horizon and last >= today:
        plan = planner.inputs(con, config, today)
        for event in plan["events"]:
            if event["pence"] >= 0 or account and event["account"] != account:
                continue
            if first.isoformat() <= event["date"] <= last.isoformat():
                records.append(dict(day=event["date"], name=event["label"], account=event["account"],
                                    amount=-event["pence"], kind="forecast", source=event["evidence"]))
    return dict(month=first.strftime("%Y-%m"), days=last.day, offset=first.weekday(),
                today=today.isoformat(), forecast_end=date.fromordinal(horizon.toordinal()-1).isoformat(),
                records=records)
