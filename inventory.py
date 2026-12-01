"""Physical inventory and custody history alongside the existing asset register."""
from datetime import date, timedelta


KINDS = ("Equipment", "Computer and phone", "Vehicle", "Valuable", "Other")
CONDITIONS = ("Good", "Fair", "Needs repair")
AVAILABILITY = ("Available", "Awaiting repair")
LOAN_TYPES = ("Loan", "Hire")

SCHEMA = """
CREATE TABLE IF NOT EXISTS inventory_details(
    asset_id INTEGER PRIMARY KEY REFERENCES assets(id),
    location TEXT NOT NULL DEFAULT '',
    condition TEXT NOT NULL DEFAULT '',
    availability TEXT NOT NULL DEFAULT ''
);
CREATE TABLE IF NOT EXISTS inventory_loans(
    id INTEGER PRIMARY KEY,
    asset_id INTEGER NOT NULL REFERENCES assets(id),
    kind TEXT NOT NULL, holder TEXT NOT NULL, out_on TEXT NOT NULL,
    due_on TEXT, returned_on TEXT, returned_condition TEXT, returned_location TEXT
);
CREATE UNIQUE INDEX IF NOT EXISTS inventory_one_open_loan ON inventory_loans(asset_id) WHERE returned_on IS NULL;
CREATE TABLE IF NOT EXISTS inventory_bundles(id INTEGER PRIMARY KEY, name TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS inventory_bundle_items(
    bundle_id INTEGER NOT NULL REFERENCES inventory_bundles(id),
    asset_id INTEGER NOT NULL REFERENCES assets(id),
    PRIMARY KEY(bundle_id, asset_id)
);
"""


def init(con):
    con.executescript(SCHEMA)


def _item(con, asset_id):
    row = con.execute("SELECT id, kind FROM assets WHERE id=?", (asset_id,)).fetchone()
    if row is None or row["kind"] not in KINDS:
        raise ValueError("Choose an item from Inventory.")
    return row


def _text(value, limit):
    if not isinstance(value, str) or len(value.strip()) > limit:
        raise ValueError(f"Enter text of up to {limit} characters.")
    return value.strip()


def _details(con, asset_id, body):
    location = _text(body.get("location", ""), 160)
    condition = body.get("condition", "")
    availability = body.get("availability", "")
    if condition not in ("", *CONDITIONS) or availability not in ("", *AVAILABILITY):
        raise ValueError("Choose a listed condition and availability.")
    con.execute(
        """INSERT INTO inventory_details(asset_id,location,condition,availability) VALUES(?,?,?,?)
           ON CONFLICT(asset_id) DO UPDATE SET location=excluded.location, condition=excluded.condition,
                                               availability=excluded.availability""",
        (asset_id, location, condition, availability),
    )
    return condition, location


def _membership(con, bundle_id, ids):
    con.execute("DELETE FROM inventory_bundle_items WHERE bundle_id=?", (bundle_id,))
    con.executemany("INSERT INTO inventory_bundle_items(bundle_id,asset_id) VALUES(?,?)",
                    ((bundle_id, aid) for aid in ids))


def save_bundle(con, body):
    name = _text(body.get("name", ""), 80)
    raw = body.get("items")
    if not name or not isinstance(raw, list) or not raw or any(type(i) is not int for i in raw):
        raise ValueError("Enter a bundle name and choose its items.")
    ids = sorted(set(raw))
    for aid in ids:
        _item(con, aid)
    with con:
        bid = body.get("id")
        if bid is None:
            bid = con.execute("INSERT INTO inventory_bundles(name) VALUES(?)", (name,)).lastrowid
        elif not con.execute("UPDATE inventory_bundles SET name=? WHERE id=?", (name, bid)).rowcount:
            raise ValueError("That bundle could not be found.")
        _membership(con, bid, ids)
    return bid


def change_item(con, body, today=None):
    today = today or date.today()
    aid = _item(con, body.get("id"))["id"]
    action = body.get("action")
    with con:
        active = con.execute("SELECT * FROM inventory_loans WHERE asset_id=? AND returned_on IS NULL", (aid,)).fetchone()
        if action == "details":
            _details(con, aid, body)
        elif action == "lend":
            if active:
                raise ValueError("Record this item’s return before lending it again.")
            condition = con.execute("SELECT availability FROM inventory_details WHERE asset_id=?", (aid,)).fetchone()
            if condition and condition["availability"] == "Awaiting repair":
                raise ValueError("Update this item’s availability before lending it.")
            kind = body.get("kind")
            holder = _text(body.get("holder", ""), 120)
            if kind not in LOAN_TYPES or not holder:
                raise ValueError("Choose loan or hire and enter who has the item.")
            due = date.fromisoformat(body["due_on"]) if body.get("due_on") else None
            if due and due < today:
                raise ValueError("The due date must be today or later.")
            con.execute("INSERT INTO inventory_loans(asset_id,kind,holder,out_on,due_on) VALUES(?,?,?,?,?)",
                        (aid, kind, holder, today.isoformat(), due.isoformat() if due else None))
        elif action == "return":
            if active is None:
                raise ValueError("This item has no open loan or hire.")
            if body.get("availability") not in AVAILABILITY:
                raise ValueError("Set availability on return.")
            condition, location = _details(con, aid, body)
            con.execute("UPDATE inventory_loans SET returned_on=?, returned_condition=?, returned_location=? WHERE id=?",
                        (today.isoformat(), condition, location, active["id"]))
        else:
            raise ValueError("Choose a listed inventory action.")


def _valuation(item, today):
    value = item["value_pence"]
    recorded = None if value is None else value * item["quantity"]
    try:
        valued_on = date.fromisoformat(item["valued_on"])
    except (TypeError, ValueError):
        valued_on = None
    supported = recorded is not None and item["basis"] == "Resale value (sold listings)" and bool(
        (item["evidence"] or "").strip()) and valued_on is not None and valued_on <= today
    return recorded, supported, bool(valued_on and valued_on < today - timedelta(days=183))


def payload(con, today=None):
    today = today or date.today()
    histories = {}
    for row in con.execute("SELECT * FROM inventory_loans ORDER BY id DESC"):
        histories.setdefault(row["asset_id"], []).append(dict(row))
    placeholders = ",".join("?" for _ in KINDS)
    rows = con.execute(
        f"""SELECT a.*, d.location, d.condition, d.availability,
                   o.name AS owner_name, v.name AS user_name
            FROM assets a LEFT JOIN inventory_details d ON d.asset_id=a.id
            LEFT JOIN ventures o ON o.id=a.owner LEFT JOIN ventures v ON v.id=a.used_by
            WHERE a.kind IN ({placeholders}) ORDER BY a.name COLLATE NOCASE, a.id""", KINDS)
    items = []
    for row in rows:
        item = dict(row)
        history = histories.get(item["id"], [])
        active = next((h for h in history if h["returned_on"] is None), None)
        recorded, supported, stale = _valuation(item, today)
        status = ("Out on hire" if active["kind"] == "Hire" else "On loan") if active else item["availability"] or "Status unknown"
        item.update(history=history, active=active, status=status, recorded_pence=recorded,
                    evidenced_pence=recorded if supported else None, stale=stale,
                    due=bool(active and active["due_on"] and active["due_on"] <= today.isoformat()))
        items.append(item)
    by_id = {item["id"]: item for item in items}
    members = {}
    for row in con.execute("SELECT bundle_id,asset_id FROM inventory_bundle_items ORDER BY asset_id"):
        if row["asset_id"] in by_id:
            members.setdefault(row["bundle_id"], []).append(row["asset_id"])
    bundles = [dict(row, items=members.get(row["id"], [])) for row in
               con.execute("SELECT id,name FROM inventory_bundles ORDER BY name COLLATE NOCASE,id")]
    return {"items": items, "bundles": bundles, "today": today.isoformat(),
            "conditions": CONDITIONS, "availability": AVAILABILITY}
