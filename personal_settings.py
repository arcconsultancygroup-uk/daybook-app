"""Private Daybook profile, financial account directory, cards and shortcuts."""
import base64
import json
import os
import re
import tempfile
import uuid

import core
import daily

VIEWS = {"today", "review", "ventures", "debts", "analysis", "plan", "ask", "ledger"}


def label(value):
    if not isinstance(value, str) or not 0 < len(value.strip()) <= 80:
        raise ValueError("Enter a name of up to 80 characters.")
    return value.strip()


def directory(app):
    cfg = app.config
    return {"name": cfg.get("owner_name") or "", "accounts": [
        {key: a.get(key) for key in ("id", "name", "owner", "provider", "venture", "archived")}
        for a in cfg["accounts"]], "cards": daily.get_setting(app.con, "profile-cards") or [],
        "shortcuts": daily.get_setting(app.con, "profile-shortcuts") or [],
        "photo": daily.get_setting(app.con, "profile-photo") or ""}


def write_config(app, config):
    path = app.data_dir / "config.json"
    with tempfile.NamedTemporaryFile(mode="w", dir=path.parent, delete=False) as f:
        try:
            json.dump(config, f, ensure_ascii=False, indent=2)
            f.write("\n")
            f.flush()
            os.fsync(f.fileno())
            os.replace(f.name, path)
        finally:
            if os.path.exists(f.name):
                os.unlink(f.name)
    app.config = config
    core.load_config(app.con, config)


def change(app, body):
    kind, action = body.get("kind"), body.get("action", "save")
    if kind == "photo":
        photo = body.get("value", "")
        if photo:
            prefix = "data:image/jpeg;base64,"
            if not isinstance(photo, str) or len(photo) > 110000 or not photo.startswith(prefix):
                raise ValueError("Choose a smaller photo.")
            raw = base64.b64decode(photo[len(prefix):], validate=True)
            if not raw.startswith(b"\xff\xd8\xff") or not raw.endswith(b"\xff\xd9"):
                raise ValueError("Choose a valid photo.")
        daily.set_setting(app.con, "profile-photo", photo)
        return
    if kind == "name":
        config = core.read_config(app.data_dir / "config.json")
        config["owner_name"] = label(body.get("name"))
        write_config(app, config)
        return
    if kind not in ("account", "card", "shortcut") or action not in ("save", "remove", "restore"):
        raise ValueError("Unknown profile update.")
    config = core.read_config(app.data_dir / "config.json")
    key = "profile-" + kind + "s"
    rows = config["accounts"] if kind == "account" else daily.get_setting(app.con, key) or []
    item = next((r for r in rows if r["id"] == body.get("id")), None)
    if item is None:
        if body.get("id") or action != "save":
            raise ValueError("This entry could not be found.")
        item = {"id": uuid.uuid4().hex}
        rows.append(item)
    if action != "save":
        if kind == "shortcut":
            rows.remove(item)
        else:
            item["archived"] = action == "remove"
    else:
        item["name"] = label(body.get("name"))
        if kind == "account":
            if "owner" not in item:
                venture = next((v for v in config["ventures"] if v["id"] == body.get("venture")), None)
                if not venture:
                    raise ValueError("Choose the venture or personal owner.")
                item.update(venture=venture["id"], owner="company" if venture["owner"] == "company" else "you",
                            default_lane=next((l["id"] for l in config["lanes"] if l["venture"] == venture["id"]), ""))
            provider = body.get("provider", "").strip()
            item["provider"] = label(provider) if provider else ""
        elif kind == "card":
            if re.search(r"(?:\d[ -]?){12,19}", item["name"]):
                raise ValueError("Enter a nickname for this card.")
            account = next((a for a in config["accounts"] if a["id"] == body.get("account")), None)
            if not account or (account.get("archived") and item.get("account") != account["id"]):
                raise ValueError("Choose an active account.")
            item["account"] = account["id"]
        elif body.get("view") in VIEWS:
            item["view"] = body["view"]
        else:
            raise ValueError("Choose a feature.")
    if kind == "account":
        write_config(app, config)
    else:
        daily.set_setting(app.con, key, rows)
