"""Daybook Analysis, factual housing calculation, and 4-tier budget calculator.

All money is integer pence. Own-account transfers and owner-company movements
stay separate from personal/business income and spending. Nothing here moves
money or invents bank entries.
"""
from __future__ import annotations

import calendar
from datetime import date, timedelta

import daily
import recurring

OWNER_COMPANY_CATEGORIES = (
    "Director's loan in",
    "Director's loan out",
    "Salary from the company",
    "Dividend",
)

HOUSING_ROUTES = ("direct_to_landlord", "to_tenant")

BUDGET_TIERS = (
    ("income", "Income", [
        ("wages", "Take-home pay"),
        ("universal_credit", "Universal Credit and benefits"),
        ("other_income", "Other regular income"),
    ]),
    ("fixed", "Fixed costs and priority bills", [
        ("housing", "Rent or housing top-up"),
        ("council_tax", "Council tax"),
        ("utilities", "Gas, electricity and water"),
        ("care_health", "Care, children and health"),
        ("transport", "Essential transport"),
        ("insurance", "Insurance and licences"),
    ]),
    ("flexible", "Flexible everyday spending", [
        ("food", "Food and housekeeping"),
        ("family_pets", "Family and pets"),
        ("comms", "Phone, broadband and media"),
        ("personal", "Clothing, leisure and personal"),
    ]),
    ("commitments", "Debt and commitments", [
        ("debt_minimums", "Debt repayments"),
        ("arrears", "Priority arrears"),
        ("savings", "Savings buffer"),
    ]),
)


# ------------------------------------------------------------------ scope & dates

def _accounts_in_scope(con, scope: str) -> list[dict]:
    rows = [dict(r) for r in con.execute("SELECT * FROM accounts ORDER BY owner, name")]
    if scope in ("", "all"):
        return rows
    if scope == "personal":
        return [r for r in rows if r["owner"] == "you" and r["venture"] in ("you", "")]
    if scope.startswith("venture:"):
        vid = scope.split(":", 1)[1]
        return [r for r in rows if r["venture"] == vid]
    if scope.startswith("account:"):
        aid = scope.split(":", 1)[1]
        return [r for r in rows if r["id"] == aid]
    raise ValueError("Choose a valid scope.")


def _date_bounds(con, account_ids: list[str]) -> tuple[str | None, str | None]:
    if not account_ids:
        return None, None
    ph = ",".join("?" for _ in account_ids)
    row = con.execute(
        f"SELECT MIN(date) AS lo, MAX(date) AS hi FROM transactions WHERE account IN ({ph})",
        account_ids,
    ).fetchone()
    return (row["lo"], row["hi"]) if row else (None, None)


def _shift_month(d: date, months: int) -> date:
    m = d.month - 1 + months
    y = d.year + m // 12
    m = m % 12 + 1
    last_day = calendar.monthrange(y, m)[1]
    return date(y, m, min(d.day, last_day))


def _resolve_period(con, account_ids: list[str], period: str, start: str, end: str) -> dict:
    lo, hi = _date_bounds(con, account_ids)
    if start and end:
        s_date = date.fromisoformat(start)
        e_date = date.fromisoformat(end)
        span = (e_date - s_date).days + 1
        prev_end = s_date - timedelta(days=1)
        prev_start = prev_end - timedelta(days=span - 1)
        return {
            "period": "custom", "start": start, "end": end,
            "prev_start": prev_start.isoformat(), "prev_end": prev_end.isoformat(),
            "partial": False, "through": end,
        }
    if not hi:
        return {
            "period": period, "start": "", "end": "",
            "prev_start": "", "prev_end": "",
            "partial": False, "through": "",
        }
    hi_date = date.fromisoformat(hi)
    if period == "all":
        return {
            "period": "all", "start": lo, "end": hi,
            "prev_start": "", "prev_end": "",
            "partial": False, "through": hi,
        }
    if period == "30":
        s_date = hi_date - timedelta(days=29)
        prev_end = s_date - timedelta(days=1)
        prev_start = prev_end - timedelta(days=29)
        return {
            "period": "30", "start": s_date.isoformat(), "end": hi,
            "prev_start": prev_start.isoformat(), "prev_end": prev_end.isoformat(),
            "partial": False, "through": hi,
        }
    # Default: latest imported month
    s_date = hi_date.replace(day=1)
    month_end_day = calendar.monthrange(hi_date.year, hi_date.month)[1]
    partial = hi_date.day < month_end_day
    prev_start_d = _shift_month(s_date, -1)
    if partial:
        prev_end_d = _shift_month(hi_date, -1)
    else:
        prev_end_d = prev_start_d.replace(day=calendar.monthrange(prev_start_d.year, prev_start_d.month)[1])
    return {
        "period": "month", "start": s_date.isoformat(), "end": hi,
        "prev_start": prev_start_d.isoformat(), "prev_end": prev_end_d.isoformat(),
        "partial": partial, "through": hi,
    }


# ------------------------------------------------------------------ ledger aggregation

def _is_transfer(row: dict) -> bool:
    if row.get("transfer_pair"):
        return True
    if (row.get("lane") or "") == "transfer":
        return True
    return (row.get("category") or "") == "Transfer between own accounts"


def _is_owner_company(row: dict) -> bool:
    return (row.get("category") or "") in OWNER_COMPANY_CATEGORIES


def _aggregate_period(con, account_ids: list[str], start: str, end: str) -> dict:
    empty = {
        "tx_count": 0, "money_in_pence": 0, "money_out_pence": 0, "net_pence": 0,
        "transfers_pence": 0, "owner_company_pence": 0, "owner_company_by_cat": {},
        "provisional_count": 0, "provisional_pence": 0,
        "spending_by_cat": {}, "income_by_lane": {}, "spending_by_lane": {},
        "counterparties": {},
    }
    if not account_ids or not start or not end:
        return empty
    ph = ",".join("?" for _ in account_ids)
    rows = [dict(r) for r in con.execute(
        f"SELECT id, account, date, pence, payee_clean, lane, category, status, transfer_pair "
        f"FROM transactions WHERE account IN ({ph}) AND date>=? AND date<=?",
        (*account_ids, start, end),
    )]
    splits_by_tx: dict[str, list[dict]] = {}
    tx_ids = [r["id"] for r in rows if r["pence"] > 0]
    for i in range(0, len(tx_ids), 500):
        batch = tx_ids[i:i + 500]
        sph = ",".join("?" for _ in batch)
        for s in con.execute(f"SELECT tx, lane, net FROM stripe_splits WHERE tx IN ({sph})", batch):
            splits_by_tx.setdefault(s["tx"], []).append(dict(s))

    out = dict(empty)
    out["owner_company_by_cat"] = {}
    out["spending_by_cat"] = {}
    out["income_by_lane"] = {}
    out["spending_by_lane"] = {}
    out["counterparties"] = {}

    for r in rows:
        out["tx_count"] += 1
        pence = r["pence"]
        if r["status"] in ("new", "flagged"):
            out["provisional_count"] += 1
            out["provisional_pence"] += abs(pence)
        if _is_transfer(r):
            out["transfers_pence"] += abs(pence)
            continue
        if _is_owner_company(r):
            cat = r["category"] or "Other"
            out["owner_company_pence"] += pence
            out["owner_company_by_cat"][cat] = out["owner_company_by_cat"].get(cat, 0) + pence
            continue

        payee = r["payee_clean"] or "Unknown"
        if pence > 0:
            out["money_in_pence"] += pence
            splits = splits_by_tx.get(r["id"])
            if splits:
                for sp in splits:
                    lane = sp["lane"] or r["lane"] or "unassigned"
                    out["income_by_lane"][lane] = out["income_by_lane"].get(lane, 0) + sp["net"]
            else:
                lane = r["lane"] or "unassigned"
                out["income_by_lane"][lane] = out["income_by_lane"].get(lane, 0) + pence
            cp = out["counterparties"].setdefault(payee, {"in_pence": 0, "out_pence": 0, "count": 0})
            cp["in_pence"] += pence
            cp["count"] += 1
        elif pence < 0:
            amt = -pence
            out["money_out_pence"] += amt
            cat = r["category"] or "Unclassified"
            lane = r["lane"] or "unassigned"
            out["spending_by_cat"][cat] = out["spending_by_cat"].get(cat, 0) + amt
            out["spending_by_lane"][lane] = out["spending_by_lane"].get(lane, 0) + amt
            cp = out["counterparties"].setdefault(payee, {"in_pence": 0, "out_pence": 0, "count": 0})
            cp["out_pence"] += amt
            cp["count"] += 1

    out["net_pence"] = out["money_in_pence"] - out["money_out_pence"]
    return out


def _category_changes(cur_cats: dict[str, int], prev_cats: dict[str, int], limit: int = 6) -> list[dict]:
    all_cats = set(cur_cats) | set(prev_cats)
    items = []
    for cat in all_cats:
        c = cur_cats.get(cat, 0)
        p = prev_cats.get(cat, 0)
        items.append({"category": cat, "current_pence": c, "previous_pence": p, "delta_pence": c - p})
    items.sort(key=lambda x: (-abs(x["delta_pence"]), x["category"]))
    if len(items) <= limit:
        return items
    head = items[:limit]
    tail = items[limit:]
    head.append({
        "category": "Other", "categories": [x["category"] for x in tail],
        "current_pence": sum(x["current_pence"] for x in tail),
        "previous_pence": sum(x["previous_pence"] for x in tail),
        "delta_pence": sum(x["delta_pence"] for x in tail),
    })
    return head


def period_coverage(con, accounts: list[dict], start: str, end: str) -> dict | None:
    """Describe ledger evidence for one window without inferring statement dates from activity."""
    if not start or not end:
        return None
    by_account = []
    for account in accounts:
        aid = account["id"]
        row = con.execute(
            """SELECT MIN(date) AS first_date, MAX(date) AS last_date, COUNT(*) AS line_count,
                      COUNT(CASE WHEN status IN ('new','flagged') THEN 1 END) AS open_count,
                      COUNT(CASE WHEN status IS NULL OR status != 'reconciled' THEN 1 END) AS unlocked_count
               FROM transactions WHERE account=? AND date BETWEEN ? AND ?""",
            (aid, start, end),
        ).fetchone()
        through = con.execute("SELECT MAX(period_end) FROM reconciliations WHERE account=?", (aid,)).fetchone()[0]
        anchor = account["anchor_date"]
        reconciled = bool(anchor and anchor < start and through and through >= end and row["unlocked_count"] == 0)
        status = "reconciled" if reconciled else "partial" if row["line_count"] else "missing"
        by_account.append({
            "id": aid, "name": account["name"], "status": status, "first_date": row["first_date"],
            "last_date": row["last_date"], "line_count": row["line_count"], "open_count": row["open_count"],
            "reconciled_through": through,
        })
    return {
        "start": start, "end": end, "accounts": by_account,
        "account_count": len(by_account),
        "reconciled_count": sum(a["status"] == "reconciled" for a in by_account),
        "missing_count": sum(a["status"] == "missing" for a in by_account),
        "open_count": sum(a["open_count"] for a in by_account),
    }


def fully_reconciled(coverage: dict | None) -> bool:
    return bool(coverage and coverage["account_count"] > 0 and coverage["reconciled_count"] == coverage["account_count"])


def overview(con, config: dict, scope: str = "all", period: str = "month",
             start: str = "", end: str = "") -> dict:
    """Complete DB-level Analysis overview for a scope and period (integer pence)."""
    accounts = _accounts_in_scope(con, scope)
    account_ids = [a["id"] for a in accounts]
    win = _resolve_period(con, account_ids, period, start, end)
    cur = _aggregate_period(con, account_ids, win["start"], win["end"])

    has_prev = bool(win["prev_start"] and win["prev_end"])
    prev = _aggregate_period(con, account_ids, win["prev_start"], win["prev_end"]) if has_prev else None
    current_coverage = period_coverage(con, accounts, win["start"], win["end"])
    previous_coverage = period_coverage(con, accounts, win["prev_start"], win["prev_end"])
    comparison_available = bool(prev and (prev["tx_count"] > 0 or fully_reconciled(previous_coverage)))
    comparison_reconciled = fully_reconciled(current_coverage) and fully_reconciled(previous_coverage)
    comparison_reason = ""
    if not has_prev:
        comparison_reason = "No prior period for All time."
    elif not comparison_available:
        comparison_reason = f"No imported transactions found for {win['prev_start']} to {win['prev_end']}."

    changes = _category_changes(cur["spending_by_cat"], prev["spending_by_cat"]) if comparison_available else []
    top_cp = sorted(
        [{"payee": k, **v} for k, v in cur["counterparties"].items()],
        key=lambda x: (-(x["out_pence"] + x["in_pence"]), x["payee"]),
    )[:12]

    housing = get_housing(con)
    budget = get_budget(con, config)

    return {
        "scope": scope,
        "window": win,
        "current": cur,
        "previous": prev if comparison_available else None,
        "comparison_available": comparison_available,
        "comparison_reason": comparison_reason,
        "comparison_reconciled": comparison_reconciled,
        "changes": changes,
        "counterparties": top_cp,
        "coverage": {"current": current_coverage, "previous": previous_coverage},
        "budget_actual": budget_actual(con),
        "housing": housing,
        "budget": budget,
    }


# ------------------------------------------------------------------ factual housing calculation

def calculate_housing(data: dict | None) -> dict | None:
    """Factual UK housing element / LHA / APA calculation. Never invents bank entries."""
    if not data:
        return None
    raw = data.get("contract_rent_pence")
    rent = None if raw in (None, "") else int(raw)
    lha_raw = data.get("lha_rate_pence")
    lha = int(lha_raw) if lha_raw is not None and lha_raw != "" else None
    deductions = int(data.get("deductions_pence") or 0)
    route = data.get("payment_route") or "direct_to_landlord"
    if route not in HOUSING_ROUTES:
        raise ValueError("Choose direct to landlord or to tenant.")
    full_cover = bool(data.get("full_cover_reported"))

    if full_cover and lha is None and route == "direct_to_landlord":
        element = None
        topup = 0
        bank_due = 0
        status_label = "Covered through provider"
    elif rent is None or lha is None:
        element = topup = None
        bank_due = rent if route == "to_tenant" else None
        status_label = "Housing figures incomplete"
    else:
        eligible = min(rent, lha)
        element = max(0, eligible - deductions)
        topup = max(0, rent - element)
        if route == "direct_to_landlord":
            bank_due = topup
            status_label = "Covered through provider" if topup == 0 else "Partial cover (direct to landlord)"
        else:
            bank_due = rent
            status_label = "Paid to you (full rent due from bank)"

    return {
        "contract_rent_pence": rent,
        "lha_rate_pence": lha,
        "deductions_pence": deductions,
        "payment_route": route,
        "full_cover_reported": full_cover,
        "housing_element_pence": element,
        "tenant_topup_pence": topup,
        "bank_rent_due_pence": bank_due,
        "status_label": status_label,
        "lha_tier": data.get("lha_tier") or "",
        "eligibility_basis": data.get("eligibility_basis") or "",
        "effective_from": data.get("effective_from") or "",
        "source_note": data.get("source_note") or "",
        "reported_at": data.get("reported_at") or "",
    }


def get_housing(con) -> dict | None:
    return calculate_housing(daily.get_setting(con, "housing-arrangement"))


def save_housing(con, body: dict) -> dict:
    """Save a dated housing arrangement, preserving prior revisions in history."""
    calc = calculate_housing({
        "contract_rent_pence": body.get("contract_rent_pence"),
        "lha_rate_pence": body.get("lha_rate_pence"),
        "deductions_pence": int(body.get("deductions_pence") or 0),
        "payment_route": body.get("payment_route") or "direct_to_landlord",
        "full_cover_reported": bool(body.get("full_cover_reported")),
        "lha_tier": str(body.get("lha_tier") or "").strip(),
        "eligibility_basis": str(body.get("eligibility_basis") or "").strip(),
        "effective_from": str(body.get("effective_from") or "").strip(),
        "source_note": str(body.get("source_note") or "Owner record").strip(),
        "reported_at": str(body.get("reported_at") or daily.today()).strip(),
    })
    prev = daily.get_setting(con, "housing-arrangement")
    if prev:
        history = daily.get_setting(con, "housing-history") or []
        history.append(prev)
        daily.set_setting(con, "housing-history", history)
    daily.set_setting(con, "housing-arrangement", calc)
    return calc


# ------------------------------------------------------------------ 4-tier budget calculator

BUDGET_SPENDING_TIERS = {
    "Housing": "fixed", "Bills": "fixed", "Transport": "fixed", "Children": "fixed", "Health": "fixed",
    "Food and shopping": "flexible", "Subscriptions": "flexible", "Other spending": "flexible",
    "Debt payment": "commitments",
}


def budget_actual(con) -> dict:
    """Classified bank activity in the latest imported personal calendar month."""
    accounts = _accounts_in_scope(con, "personal")
    ids = [a["id"] for a in accounts]
    win = _resolve_period(con, ids, "month", "", "")
    cov = period_coverage(con, accounts, win["start"], win["end"])
    totals = {key: 0 for key, _, _ in BUDGET_TIERS}
    uncategorised = 0
    if cov:
        placeholders = ",".join("?" for _ in ids)
        rows = con.execute(
            f"SELECT pence,lane,category,transfer_pair FROM transactions "
            f"WHERE account IN ({placeholders}) AND date BETWEEN ? AND ?",
            (*ids, win["start"], win["end"]),
        )
        for item in rows:
            row = dict(item)
            if _is_transfer(row) or row["category"] in ("Director's loan in", "Director's loan out"):
                continue
            amount = row["pence"]
            if amount > 0:
                totals["income"] += amount
            elif amount < 0:
                tier = BUDGET_SPENDING_TIERS.get(row["category"])
                if tier:
                    totals[tier] -= amount
                else:
                    uncategorised -= amount
    return {"window": win, "coverage": cov, "tiers": totals, "uncategorised_pence": uncategorised}


def suggest_budget_defaults(con, config: dict) -> dict:
    """Pre-fill monthly budget suggestions from Daybook housing, recurring, and last 30 days of personal ledger."""
    housing = get_housing(con)
    items: dict[str, int] = {}
    if housing:
        items["housing"] = housing["bank_rent_due_pence"]
    personal_ids = [r["id"] for r in _accounts_in_scope(con, "personal")]
    win = _resolve_period(con, personal_ids, "30", "", "")
    if win["start"] and win["end"]:
        ph = ",".join("?" for _ in personal_ids)
        rows = [dict(r) for r in con.execute(
            f"SELECT pence, COALESCE(category, '') AS cat, COALESCE(payee_clean, '') AS payee, "
            f"COALESCE(lane, '') AS lane, transfer_pair FROM transactions "
            f"WHERE account IN ({ph}) AND date>=? AND date<=? AND status IN ('checked','reconciled')",
            (*personal_ids, win["start"], win["end"]),
        )]
        cat_map = {
            "Housing": "housing", "Bills": "utilities", "Food and shopping": "food",
            "Transport": "transport", "Children": "care_health", "Health": "care_health",
            "Subscriptions": "comms", "Other spending": "personal", "Debt payment": "debt_minimums",
        }
        for r in rows:
            if _is_transfer(r) or r["cat"] in OWNER_COMPANY_CATEGORIES:
                continue
            p = r["pence"]
            cat = r["cat"]
            payee = r["payee"].lower()
            if p > 0:
                if cat == "Wages" or any(w in payee for w in ("salary", "wages", "payroll")):
                    items["wages"] = items.get("wages", 0) + p
                elif cat == "Universal Credit" or "universal credit" in payee or "dwp" in payee:
                    items["universal_credit"] = items.get("universal_credit", 0) + p
                elif cat in ("Reimbursement", "Gift", "Refund", "Other income"):
                    items["other_income"] = items.get("other_income", 0) + p
            elif p < 0:
                amt = -p
                if cat in cat_map:
                    key = cat_map[cat]
                    if key == "housing" and housing is not None:
                        continue
                    items[key] = items.get(key, 0) + amt
                elif "council" in payee:
                    items["council_tax"] = items.get("council_tax", 0) + amt
                elif any(w in payee for w in ("energy", "octopus", "british gas", "eon", "edf", "water", "severn", "thames")):
                    items["utilities"] = items.get("utilities", 0) + amt
                elif any(w in payee for w in ("tesco", "sainsbury", "aldi", "lidl", "asda", "waitrose", "co-op", "morrisons", "marks", "iceland")):
                    items["food"] = items.get("food", 0) + amt
                elif any(w in payee for w in ("rail", "train", "uber", "tfl", "bus", "national express", "petrol", "shell", "bp")):
                    items["transport"] = items.get("transport", 0) + amt
                elif any(w in payee for w in ("vodafone", "ee ", "o2", "three", "virgin", "bt ", "sky", "giffgaff", "apple", "spotify", "netflix")):
                    items["comms"] = items.get("comms", 0) + amt
                elif any(w in payee for w in ("rent", "letting", "housing")) and housing is None:
                    items["housing"] = items.get("housing", 0) + amt

    if housing and housing["payment_route"] == "to_tenant" and housing["housing_element_pence"] is not None:
        items.setdefault("universal_credit", housing["housing_element_pence"])

    # Seed debt minimums from active recurring items if higher/present
    rec_items = recurring.payload(con, config)
    debt_sum = 0
    for r in rec_items:
        if r.get("status") != "active":
            continue
        if r.get("category") == "Debt payment":
            debt_sum += abs(r.get("monthly_pence") or 0)
    if debt_sum > 0:
        items["debt_minimums"] = max(items.get("debt_minimums", 0), debt_sum)
    return items


def calculate_budget(items: dict[str, int], saved: bool = False) -> dict:
    tiers = []
    totals = {}
    for tid, label, fields in BUDGET_TIERS:
        tier_rows = []
        tier_sum = 0
        for fid, flabel in fields:
            val = max(0, int(items.get(fid) or 0))
            tier_sum += val
            tier_rows.append({"id": fid, "label": flabel, "pence": None if fid == "housing" and items.get(fid) is None else val})
        totals[tid] = tier_sum
        tiers.append({"id": tid, "label": label, "total_pence": tier_sum, "fields": tier_rows})

    income = totals["income"]
    outgoings = totals["fixed"] + totals["flexible"] + totals["commitments"]
    return {
        "saved": saved,
        "tiers": tiers,
        "total_income_pence": income,
        "total_outgoings_pence": outgoings,
        "surplus_or_shortfall_pence": None if items.get("housing") is None else income - outgoings,
        "items": {fid: None if fid == "housing" and items.get(fid) is None else max(0, int(items.get(fid) or 0)) for _, _, fields in BUDGET_TIERS for fid, _ in fields},
    }


def get_budget(con, config: dict, refresh: bool = False) -> dict:
    saved = None if refresh else daily.get_setting(con, "budget-plan")
    if saved and isinstance(saved, dict) and "items" in saved:
        out = calculate_budget(saved["items"], saved=True)
        out["updated_at"] = saved.get("updated_at", "")
        return out
    defaults = suggest_budget_defaults(con, config)
    out = calculate_budget(defaults, saved=False)
    out["updated_at"] = ""
    return out


def save_budget(con, config: dict, body: dict) -> dict:
    raw_items = body.get("items") or {}
    clean = {}
    for _, _, fields in BUDGET_TIERS:
        for fid, _ in fields:
            if fid == "housing" and raw_items.get(fid) is None:
                clean[fid] = None
                continue
            val = int(raw_items.get(fid) or 0)
            if val < 0:
                raise ValueError("Budget amounts cannot be negative.")
            clean[fid] = val
    record = {"items": clean, "updated_at": daily.today()}
    daily.set_setting(con, "budget-plan", record)
    out = calculate_budget(clean, saved=True)
    out["updated_at"] = record["updated_at"]
    return out


def setup_summary(con, config: dict) -> dict:
    """Simple 3-step account, housing, and budget setup checklist."""
    accounts = [dict(r) for r in con.execute("SELECT id, name, owner, venture, default_lane FROM accounts ORDER BY owner, name")]
    imported = {r["account"] for r in con.execute("SELECT DISTINCT account FROM transactions")}
    housing = get_housing(con)
    budget = get_budget(con, config)
    return {
        "steps": [
            {
                "id": "accounts",
                "title": "1. Accounts and roles",
                "done": len(accounts) > 0 and len(imported) > 0,
                "detail": f"{len(accounts)} accounts configured, {len(imported)} with imported statements.",
            },
            {
                "id": "housing",
                "title": "2. Housing arrangement",
                "done": housing is not None,
                "detail": housing["status_label"] if housing else "Not configured yet.",
            },
            {
                "id": "budget",
                "title": "3. Monthly budget",
                "done": bool(budget.get("saved")),
                "detail": "Saved" if budget.get("saved") else "Using suggested baseline.",
            },
        ],
        "accounts": accounts,
        "housing": housing,
        "budget": budget,
    }
