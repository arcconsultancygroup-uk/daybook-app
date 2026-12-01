"""First run: turn a starter file into a new private config.

The DayBook website's setup quest saves `daybook-starter.json` on the person's own device. It holds
choices only (which banks, whose money, goals), never balances, account numbers or credentials.
This module reads that file, keeps only the choices it recognises, and writes a first `config.json`
in a new data folder. An existing config is never overwritten.
"""
from __future__ import annotations

import json
from pathlib import Path

FORMAT = "daybook-starter"
VERSION = 1

BANKS = {"lloyds": "Lloyds", "monzo": "Monzo", "revolut": "Revolut", "tide": "Tide", "other": "Other bank"}
SHAPES = {"just_me", "me_sole", "me_company", "me_sole_company", "household"}
HOMES = {"rent", "mortgage", "own", "family", "other", "skip"}
DEBTS = {"none", "few", "many", "skip"}
CHECK_INS = {"early", "morning", "lunch", "evening"}
PLATFORMS = {"mac", "windows", "linux", "phone_only"}

# Goal → (first move, lesson tracks to bring forward). Tracks match static/lessons.json.
GOALS = {
    "debts": ({"id": "s-debts", "t": "List every debt you owe", "d": "Open Debts and add each creditor. Amounts can be rough to start.", "xp": 20},
              ["Debt rights", "Behaviour"]),
    "overdraft": ({"id": "s-overdraft", "t": "Find the day money runs short", "d": "Import last month and look for the lowest balance in Review.", "xp": 20},
                  ["Behaviour"]),
    "separate": ({"id": "s-separate", "t": "Give each account an owner", "d": "In Map, Accounts, mark each account personal, sole trade or company.", "xp": 15},
                 ["Bookkeeping"]),
    "tax": ({"id": "s-tax", "t": "Mark one month of work income", "d": "Check every work payment in Review so tax totals start from real lines.", "xp": 20},
            ["Tax", "Bookkeeping"]),
    "save": ({"id": "s-save", "t": "Pick one amount to keep each month", "d": "Write it in Plan. Small and steady beats large and missed.", "xp": 15},
             ["Saving and investing basics"]),
    "understand": ({"id": "s-understand", "t": "Read one month in Analysis", "d": "After your first import, open Analysis and find your largest category.", "xp": 15},
                   ["Behaviour"]),
    "benefits": ({"id": "s-benefits", "t": "Note your Universal Credit dates", "d": "Add the payment day to your due dates so Today can show it.", "xp": 15},
                 ["Universal Credit"]),
}

HOME_MOVES = {
    "rent": {"id": "s-home", "t": "Add your rent to due dates", "d": "Today warns you when a payment would leave an account short.", "xp": 10},
    "mortgage": {"id": "s-home", "t": "Add your mortgage to due dates", "d": "Today warns you when a payment would leave an account short.", "xp": 10},
}

# Statutory Debt Relief Order limits for England and Wales (from 28 June 2024). Shown as a test, never advice.
DRO_LIMITS = {"debt_pence": 5000000, "spare_pence": 7500, "assets_pence": 200000, "car_pence": 400000}


def _one(value, allowed: set, default: str) -> str:
    return value if isinstance(value, str) and value in allowed else default


def _many(values, allowed, limit: int = 10) -> list[str]:
    if isinstance(values, list) == False:
        return []
    seen: list[str] = []
    for v in values:
        if isinstance(v, str) and v in allowed and v not in seen:
            seen.append(v)
    return seen[:limit]


def _name(value) -> str:
    if isinstance(value, str) == False:
        return ""
    clean = "".join(ch for ch in value if ch.isprintable()).strip()
    return clean[:40]


def read_answers(starter: dict) -> dict:
    """Keep only the answers Daybook recognises. Anything else in the file is ignored."""
    if isinstance(starter, dict) == False or starter.get("format") != FORMAT:
        raise ValueError("This is not a Daybook starter file.")
    if starter.get("version") != VERSION:
        raise ValueError("This starter file comes from a newer version of the setup. Update Daybook and try again.")
    a = starter.get("answers") if isinstance(starter.get("answers"), dict) else {}
    return {
        "name": _name(a.get("name")),
        "check_in": _one(a.get("check_in"), CHECK_INS, "morning"),
        "banks": _many(a.get("banks"), BANKS),
        "money_shape": _one(a.get("money_shape"), SHAPES, "just_me"),
        "home": _one(a.get("home"), HOMES, "skip"),
        "goals": _many(a.get("goals"), GOALS, limit=3),
        "debts": _one(a.get("debts"), DEBTS, "skip"),
        "platform": _one(a.get("platform"), PLATFORMS, "mac"),
    }


def build_config(answers: dict) -> dict:
    """A first config from recognised answers. Neutral names; the owner renames anything in the app."""
    shape = answers["money_shape"]
    sole = shape in ("me_sole", "me_sole_company")
    company = shape in ("me_company", "me_sole_company")

    ventures = [{"id": "you", "name": "Personal", "owner": "you",
                 "note": "Shared household money" if shape == "household" else "Everyday money"}]
    lanes = [{"id": "personal", "venture": "you", "name": "Everyday", "rail": "Cards and bank"},
             {"id": "transfer", "venture": "you", "name": "Moving my own money", "rail": "Between own accounts"}]
    if shape == "household":
        lanes.append({"id": "household", "venture": "you", "name": "Household bills", "rail": "Direct debits"})
    if answers["debts"] in ("few", "many"):
        lanes.append({"id": "debt", "venture": "you", "name": "Debt payments", "rail": "Standing orders"})
    if sole:
        ventures.append({"id": "work", "name": "Sole trade", "owner": "sole", "note": "Your own business, taxed as you"})
        lanes.append({"id": "work-income", "venture": "work", "name": "Work income", "rail": "Invoice"})
    if company:
        ventures.append({"id": "company", "name": "Company", "owner": "company", "note": "A company; its money is its own"})
        lanes.append({"id": "company-sales", "venture": "company", "name": "Company sales", "rail": "Invoice"})

    accounts = [{"id": f"{b}-current", "name": f"{BANKS[b]} current account", "owner": "you", "venture": "you",
                 "provider": BANKS[b] if b != "other" else "", "default_lane": "personal"} for b in answers["banks"]]
    if sole:
        accounts.append({"id": "work-account", "name": "Work account", "owner": "you", "venture": "work",
                         "provider": "", "default_lane": "work-income"})
    if company:
        accounts.append({"id": "company-account", "name": "Company account", "owner": "company", "venture": "company",
                         "provider": "", "default_lane": "company-sales"})
    if accounts == []:
        accounts.append({"id": "current", "name": "Current account", "owner": "you", "venture": "you",
                         "provider": "", "default_lane": "personal"})

    moves = [{"id": "s-import", "t": "Import your first statement", "d": "Any CSV from your bank app. Importing the same file twice is safe.", "xp": 20}]
    tracks: list[str] = []
    for g in answers["goals"]:
        move, goal_tracks = GOALS[g]
        if all(m["id"] != move["id"] for m in moves):
            moves.append(move)
        tracks += [t for t in goal_tracks if t not in tracks]
    if answers["home"] in HOME_MOVES:
        moves.append(HOME_MOVES[answers["home"]])
    if answers["debts"] in ("few", "many") and "debts" not in answers["goals"]:
        moves.append(GOALS["debts"][0])

    name = answers["name"]
    return {
        "_note": "Made by Daybook from your starter file. Edit anything here or in the app.",
        "owner_name": name,
        "own_names": [name] if name else [],
        "letters_note": "",
        "ventures": ventures,
        "lanes": lanes,
        "accounts": accounts,
        "student_loan_pence": 0,
        "debts": [],
        "moves": moves,
        "due": [],
        "dro_limits": dict(DRO_LIMITS),
        "preferences": {"check_in": answers["check_in"], "goals": answers["goals"], "lesson_tracks": tracks,
                        "platform": answers["platform"], "source": f"{FORMAT}/{VERSION}"},
    }


def blank_config() -> dict:
    return build_config(read_answers({"format": FORMAT, "version": VERSION, "answers": {}}))


def prepare_data_dir(data_dir: Path, starter_path: Path | None = None) -> str:
    """Create the data folder and a first config when none exists. Returns what happened, for the console."""
    config_path = data_dir / "config.json"
    if config_path.exists():
        return "existing" if starter_path is None else "existing; starter file not applied because a config already exists"
    data_dir.mkdir(parents=True, exist_ok=True)
    if starter_path is not None:
        config = build_config(read_answers(json.loads(Path(starter_path).read_text(encoding="utf-8"))))
        how = "created from your starter file"
    else:
        config = blank_config()
        how = "created with a blank setup"
    config_path.write_text(json.dumps(config, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    try:
        config_path.chmod(0o600)
    except OSError:
        pass
    return how
