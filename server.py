"""Daybook server: serves the app and a small JSON API over the local SQLite ledger.

Run:  python3 server.py --data "<private Daybook folder>" [--host 127.0.0.1] [--port 9410]
Binds to localhost by default. Nothing here sends, pays or files anything (A4).
"""
from __future__ import annotations

import access
import argparse
import hmac
import json
import mimetypes
import secrets
import subprocess
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, unquote, urlparse

import core as M
import daily as D
import credit as C
import networth as N
import inventory as I
import payouts as P
import personal_settings as PS
import recurring as R
import analysis as A
import ledger_view as LV
import stripe_read
import planner
import spending_calendar
import starter

HERE = Path(__file__).resolve().parent
STATIC = HERE / "static"
LOCK = threading.Lock()
KEYCHAIN_SERVICE = "daybook-device-key"
LOCAL = ("127.0.0.1", "::1")


def device_key() -> str:
    """Pairing key for devices on the mesh. Lives in the macOS Keychain, never in a file."""
    r = subprocess.run(["security", "find-generic-password", "-a", "daybook", "-s", KEYCHAIN_SERVICE, "-w"],
                       capture_output=True, text=True)
    if r.returncode == 0 and r.stdout.strip():
        return r.stdout.strip()
    key = secrets.token_urlsafe(24)
    subprocess.run(["security", "add-generic-password", "-a", "daybook", "-s", KEYCHAIN_SERVICE, "-w", key, "-U"],
                   check=True, capture_output=True)
    return key


class App:
    def __init__(self, data_dir: Path):
        self.access = access.Access(data_dir)
        self.data_dir = data_dir
        self.config = M.read_config(data_dir / "config.json")
        self.con = M.connect(data_dir / "daybook.sqlite3")
        M.load_config(self.con, self.config)
        D.init(self.con)
        C.init(self.con)
        N.init(self.con)
        I.init(self.con)
        P.init(self.con)
        self.lessons = D.load_lessons(STATIC)
        self.own_names = self.config.get("own_names", [])
        # Older single-file pages (Debts, simulators) live one level up from the data folder.
        self.legacy_dir = data_dir.parent
        self.key = None
        self.mesh_url = None


def make_handler(app: App):
    class H(BaseHTTPRequestHandler):
        server_version = "MoneyPicture/1"

        def log_message(self, fmt, *args):  # keep the terminal quiet; errors still raise
            pass

        def _json(self, obj, code=200, session=None):
            body = json.dumps(obj).encode()
            self.send_response(code)
            self.send_header("Content-Type", "application/json")
            self.send_header("Cache-Control", "no-store")
            self.send_header("Content-Length", str(len(body)))
            if session is not None:
                age = access.SESSION_SECONDS if session else 0
                self.send_header("Set-Cookie", f"{access.COOKIE}={session}; Path=/; HttpOnly; SameSite=Strict; Max-Age={age}")
            self.end_headers()
            self.wfile.write(body)

        def _file(self, path: Path, *, allow_frame=False):
            if path.is_file() is False:
                return self._json({"error": "not found"}, 404)
            data = path.read_bytes()
            self._allow_same_origin_frame = allow_frame
            self.send_response(200)
            self.send_header("Content-Type", mimetypes.guess_type(path.name)[0] or "application/octet-stream")
            self.send_header("Cache-Control", "no-store")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def _body(self) -> dict:
            n = int(self.headers.get("Content-Length") or 0)
            if not 0 <= n <= 20_000_000:
                raise ValueError("upload too large")
            return json.loads(self.rfile.read(n) or b"{}")

        def _safe(self, base: Path, rel: str) -> Path | None:
            p = (base / unquote(rel)).resolve()
            return p if p.is_relative_to(base.resolve()) else None

        def end_headers(self):
            self.send_header("X-Frame-Options", "SAMEORIGIN" if getattr(self, "_allow_same_origin_frame", False) else "DENY")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Referrer-Policy", "no-referrer")
            super().end_headers()

        def _trusted_host(self):
            host = self.headers.get("Host", "").lower()
            bound_host, port = self.server.server_address[:2]
            names = {bound_host.lower()}
            if bound_host in LOCAL:
                names.update(("localhost", "127.0.0.1", "[::1]"))
            return host in {f"{name}:{port}" for name in names} or port == 80 and host in names

        def _session(self):
            for pair in self.headers.get("Cookie", "").split(";"):
                name, _, value = pair.strip().partition("=")
                if name == access.COOKIE:
                    return value
            return ""

        def _auth_request(self, path, body):
            gate = app.access
            peer = self.client_address[0]
            token = self._session()
            if path == "/api/auth/password":
                return self._json({"ok": True}, session=gate.password_login(body.get("password"), peer))
            if path == "/api/auth/device":
                if peer not in LOCAL or not access.native_available():
                    return self._json({"error": "Device sign-in is available on the host Mac."}, 403)
                return self._json({"ok": True}, session=gate.device_login(peer))
            if path == "/api/auth/redeem":
                return self._json({"ok": True}, session=gate.redeem(body.get("token")))
            if path == "/api/auth/logout":
                gate.logout(token)
                return self._json({"ok": True}, session="")
            if not gate.valid(token):
                return self._json({"error": "Sign in to Daybook."}, 401)
            if path == "/api/auth/set-password":
                with gate.lock:
                    if not gate.fresh(token):
                        return self._json({"error": "Sign in again with your password or device to change your password."}, 403)
                    gate.write_password(body.get("password"))
                    replacement = gate.issue("password")
                return self._json({"ok": True}, session=replacement)
            if path == "/api/auth/link":
                base = app.mesh_url if body.get("target") == "paired" else "http://" + self.headers["Host"]
                if not base:
                    raise ValueError("The paired-device address is unavailable.")
                return self._json({"url": base + "/signin#signin=" + gate.magic_link(token)})
            return self._json({"error": "Unknown sign-in action."}, 404)

        def _authorised(self, q: dict) -> bool:
            """Network pairing is checked independently of the owner session."""
            if self.client_address[0] in LOCAL:
                return True
            if app.key is None:
                return False
            cookies = dict(c.strip().split("=", 1) for c in (self.headers.get("Cookie") or "").split(";") if "=" in c)
            if hmac.compare_digest(cookies.get("mpk", ""), app.key):
                return True
            if hmac.compare_digest(q.get("key", ""), app.key):
                self.send_response(303)
                self.send_header("Set-Cookie", f"mpk={app.key}; Max-Age=31536000; Path=/; HttpOnly; SameSite=Strict")
                self.send_header("Location", "/")
                self.end_headers()
                return None  # redirected
            return False

        def _deny(self):
            body = ("<!doctype html><meta name=viewport content='width=device-width'><body style='font:16px -apple-system,sans-serif;"
                    "padding:24px'><h2>This device is not paired</h2><p>Open Daybook on the computer that runs it and scan the pairing "
                    "code on its Home screen.</p></body>").encode()
            self.send_response(401)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self):
            u = urlparse(self.path)
            q = {k: v[0] for k, v in parse_qs(u.query).items()}
            if not self._trusted_host():
                return self._json({"error": "Unknown Daybook address."}, 403)
            ok = self._authorised(q)
            if ok is None:
                return
            if ok is False:
                return self._deny()
            try:
                logged_in = app.access.valid(self._session())
                if u.path == "/api/auth/status":
                    return self._json({"signed_in": logged_in, "password": app.access.password_set(),
                                       "device": self.client_address[0] in LOCAL and access.native_available(),
                                       "paired": logged_in and bool(app.mesh_url)})
                if u.path in ("/signin", "/security"):
                    return self._file(STATIC / "signin.html")
                if u.path in ("/static/daybook.css", "/static/access-screen.css", "/static/daybook-mark.svg", "/static/daybook-lockup.svg"):
                    return self._file(STATIC / u.path.removeprefix("/static/"))
                if not logged_in:
                    if u.path in ("/", "/index.html"):
                        return self._file(STATIC / "signin.html")
                    return self._json({"error": "Sign in to Daybook."}, 401)
                if u.path == "/api/pair":
                    if self.client_address[0] in LOCAL and app.mesh_url:
                        return self._json({"url": f"{app.mesh_url}/?key={app.key}", "base": app.mesh_url})
                    return self._json({"url": None})
                if u.path in ("/", "/index.html"):
                    return self._file(STATIC / "index.html")
                if u.path.startswith("/static/"):
                    p = self._safe(STATIC, u.path[len("/static/"):])
                    return self._file(p) if p else self._json({"error": "bad path"}, 400)
                if u.path.startswith("/legacy/"):
                    p = self._safe(app.legacy_dir, u.path[len("/legacy/"):])
                    if p is None or p.suffix.lower() != ".html":
                        return self._json({"error": "bad path"}, 400)
                    return self._file(p, allow_frame=True)
                if u.path == "/api/stripe/payouts":
                    venture = q.get("venture")
                    if venture not in {v["id"] for v in app.config["ventures"]}:
                        raise ValueError("Choose a known venture.")
                    return self._json(stripe_read.recent_payouts(P.stripe_account(app.config, venture)))
                if u.path == "/api/stripe/payout":
                    venture = q.get("venture")
                    if venture not in {v["id"] for v in app.config["ventures"]}:
                        raise ValueError("Choose a known venture.")
                    acct = P.stripe_account(app.config, venture)
                    found = [p for p in stripe_read.recent_payouts(acct)["payouts"] if p["id"] == q.get("id")]
                    if found == []:
                        raise ValueError("That payout is not among the last ten for this venture.")
                    lines = stripe_read.payout_lines(acct, found[0]["id"])
                    with LOCK:
                        return self._json(P.preview(app.con, app.config, venture, found[0], lines))
                if u.path == "/api/receipt-plan":
                    venture = q.get("venture")
                    if venture not in {v["id"] for v in app.config["ventures"]}:
                        raise ValueError("Choose a known venture.")
                    with LOCK:
                        return self._json(P.receipt_plan(app.con, venture))
                if u.path == "/api/ledger":
                    with LOCK:
                        return self._json(LV.ledger(app.con, q.get("account", ""), q.get("month", "")))
                if u.path == "/api/analysis/receipts":
                    with LOCK:
                        return self._json(P.receipt_totals(app.con, q.get("account", ""), q.get("start", ""), q.get("end", "")))
                if u.path == "/api/analysis/calendar":
                    with LOCK:
                        return self._json(spending_calendar.month(app.con, app.config, q.get("month", ""), q.get("account", "")))
                if u.path == "/api/analysis/overview":
                    with LOCK:
                        return self._json(A.overview(app.con, app.config, q.get("scope", "all"), q.get("period", "month"),
                                                     q.get("start", ""), q.get("end", "")))
                if u.path == "/api/housing":
                    with LOCK:
                        return self._json({"housing": A.get_housing(app.con)})
                if u.path == "/api/budget":
                    with LOCK:
                        return self._json(A.get_budget(app.con, app.config, refresh=q.get("refresh") == "1"))
                if u.path == "/api/setup/summary":
                    with LOCK:
                        return self._json(A.setup_summary(app.con, app.config))
                if u.path == "/api/stripe/lanes":
                    with LOCK:
                        return self._json(P.lane_totals(app.con, q.get("venture", "")))
                with LOCK:
                    if u.path == "/api/state":
                        return self._json(M.state(app.con))
                    if u.path == "/api/tx":
                        return self._json(P.transactions_with_splits(
                            app.con, q.get("status"), q.get("account"), q.get("lane"),
                            q.get("venture"), q.get("payee"), int(q.get("limit", 500)), q.get("search"),
                            start=q.get("start"), end=q.get("end"), category=q.get("category"),
                            spend_categories=json.loads(q["spendCategories"]) if "spendCategories" in q else None,
                            account_ids=[a["id"] for a in A._accounts_in_scope(app.con, q["scope"])] if "scope" in q else None))
                    if u.path.startswith("/api/audit/"):
                        return self._json(M.audit_for(app.con, u.path.rsplit("/", 1)[1]))
                    if u.path == "/api/reconcile":
                        return self._json(M.reconcile_preview(app.con, q["account"], q["end"]))
                    if u.path == "/api/directory":
                        return self._json(PS.directory(app))
                    if u.path == "/api/profile":
                        c = app.config
                        return self._json({"photo": D.get_setting(app.con, "profile-photo"), "archived_accounts": [a["id"] for a in c["accounts"] if a.get("archived")], **{k: c.get(k) for k in ("owner_name", "letters_note", "blueprint_inflows", "simulators", "debt_advice", "use_rules", "hire_planner")}})
                    if u.path == "/api/today":
                        return self._json(D.today_payload(app.con, app.config, app.lessons))
                    if u.path == "/api/debts":
                        return self._json(D.debts(app.con, app.config))
                    if u.path == "/api/inventory":
                        return self._json(I.payload(app.con))
                    if u.path == "/api/networth":
                        return self._json(N.payload(app.con, app.config))
                    if u.path == "/api/networth/items":
                        return self._json({"assets": [dict(r) for r in app.con.execute("SELECT * FROM assets")],
                                           "ip": [dict(r) for r in app.con.execute("SELECT * FROM ip_assets")]})
                    if u.path == "/api/credit":
                        return self._json(C.payload(app.con, app.config))
                    if u.path.startswith("/api/credit/dispute/"):
                        return self._json({"text": C.dispute_text(app.con, int(u.path.rsplit("/", 1)[1]), app.config.get("owner_name", ""))})
                    if u.path == "/api/accounts":
                        return self._json(D.accounts_payload(app.con, app.config))
                    if u.path == "/api/planner":
                        return self._json(planner.inputs(app.con, app.config))
                    if u.path == "/api/recurring":
                        return self._json({"items": R.payload(app.con, app.config), "cadences": list(R.CADENCES),
                                           "priorities": R.PRIORITIES, "actions": R.ACTIONS})
                    if u.path == "/api/settings":
                        return self._json({"value": D.get_setting(app.con, q.get("key", ""))})
                    if u.path == "/api/config/due":
                        return self._json(app.config.get("due", []))
                return self._json({"error": "not found"}, 404)
            except Exception as e:  # report, never crash the server
                return self._json({"error": str(e)}, 400)

        def do_POST(self):
            u = urlparse(self.path)
            if not self._trusted_host():
                return self._json({"error": "Unknown Daybook address."}, 403)
            origin = self.headers.get("Origin")
            if origin and origin != "http://" + self.headers["Host"]:
                return self._json({"error": "Use the Daybook page on this device."}, 403)
            if self.headers.get_content_type() != "application/json":
                return self._json({"error": "Send a JSON request."}, 415)
            if self._authorised({}) is not True:
                return self._json({"error": "not paired"}, 401)
            try:
                if u.path.startswith("/api/auth/"):
                    return self._auth_request(u.path, self._body())
                if not app.access.valid(self._session()):
                    return self._json({"error": "Sign in to Daybook."}, 401)
                body = self._body()
                if u.path == "/api/ask":
                    with LOCK:
                        evidence = LV.evidence(app.con, app.config, body.get("scope", "personal"),
                                               body.get("period", "month"))
                    return self._json(LV.ask(body.get("question"), evidence))
                with LOCK:
                    if u.path == "/api/directory":
                        PS.change(app, body)
                        return self._json({"ok": True})
                    if u.path == "/api/import":
                        if any(a["id"] == body.get("account") and a.get("archived") for a in app.config["accounts"]):
                            raise ValueError("Restore this account before importing statements.")
                        companies = [v["name"] for v in app.config.get("ventures", []) if v.get("owner") == "company"]
                        return self._json(M.import_file(app.con, body["account"], body.get("filename", "upload"),
                                                        M.decode_upload(body), app.own_names, companies,
                                                        app.config.get("platform_lanes", {})))
                    if u.path == "/api/tx/bulk":
                        out = [M.update_tx(app.con, t, body.get("changes", {})) for t in body.get("ids", [])]
                        return self._json({"updated": len(out)})
                    if u.path.startswith("/api/tx/"):
                        return self._json(M.update_tx(app.con, u.path.rsplit("/", 1)[1], body))
                    if u.path == "/api/rules":
                        return self._json({"id": M.add_rule(app.con, body["payee_clean"], body.get("lane", ""),
                                                            body.get("category", ""), body.get("account"))})
                    if u.path == "/api/checkin":
                        bal = {k: int(v) for k, v in (body.get("balances") or {}).items() if v is not None}
                        return self._json(D.checkin(app.con, body["kind"], bal, body.get("note", ""), body.get("feeling", "")))
                    if u.path.startswith("/api/moves/"):
                        D.set_move(app.con, u.path.rsplit("/", 1)[1], bool(body.get("done")))
                        return self._json({"ok": True})
                    if u.path == "/api/debts/status":
                        D.set_creditor(app.con, body["creditor"], body["status"], body.get("day", ""), body.get("note", ""))
                        return self._json({"ok": True})
                    if u.path == "/api/venture-routing":
                        venture = body.get("venture")
                        if venture not in {v["id"] for v in app.config["ventures"]}:
                            raise ValueError("Unknown venture.")
                        roles, routes = body["roles"], body["routes"]
                        accounts = {a["id"]: a for a in app.config["accounts"]}
                        allowed_roles = ("Money in", "Money out", "Main account · in and out", "Reserve", "Tax", "Debt payments")
                        if any(a not in accounts or accounts[a].get("venture") != venture or role not in allowed_roles
                               for a, role in roles.items()):
                            raise ValueError("Choose an account and a valid role for this venture.")
                        for route in routes:
                            path = route.get("accounts") or [value for value in (route.get("landing"), route.get("onward")) if value]
                            if (not route["source"].strip() or len(route["source"]) > 100 or not 1 <= len(path) <= 8
                                or len(set(path)) != len(path) or any(a not in accounts for a in path)
                                or route["status"] not in ("Planned", "Confirmed by you")):
                                raise ValueError("Enter a payment source and choose distinct accounts for the route.")
                            route["accounts"] = path
                            route["landing"], route["onward"] = path[0], path[1] if len(path) > 1 else ""
                        D.set_setting(app.con, "venture-routing:" + venture, {"roles": roles, "routes": routes})
                        return self._json({"ok": True})
                    if u.path == "/api/recurring":
                        R.save(app.con, app.config, body)
                        return self._json({"ok": True})
                    if u.path == "/api/housing":
                        return self._json({"housing": A.save_housing(app.con, body)})
                    if u.path == "/api/budget":
                        return self._json(A.save_budget(app.con, app.config, body))
                    if u.path == "/api/receipt-plan":
                        venture = body.get("venture")
                        if venture not in {v["id"] for v in app.config["ventures"]}:
                            raise ValueError("Choose a known venture.")
                        P.save_shares(app.con, venture, body.get("shares"))
                        return self._json(P.receipt_plan(app.con, venture))
                    if u.path == "/api/settings":
                        for k, v in body.items():
                            if k in ("dro_spare_pence", "migrated_snapshot", "blueprint", "scenario-month", "scenario-hire", "scenario-subscriptions") or k in {
                                "blueprint:" + venture["id"] for venture in app.config["ventures"]
                            }:
                                D.set_setting(app.con, k, v)
                        return self._json({"ok": True})
                    if u.path == "/api/lesson":
                        D.answer_lesson(app.con, body["id"], bool(body.get("ok")))
                        return self._json({"ok": True})
                    if u.path == "/api/credit/report":
                        return self._json({"id": C.add_report(app.con, app.data_dir, body["agency"], body["day"], body.get("score"), body.get("note", ""),
                                                              body.get("filename", ""), body.get("content_b64", ""))})
                    if u.path == "/api/stripe/split":
                        return self._json(P.confirm(app.con, app.config, body["venture"], body["payout"], body["tx"], body.get("lanes", [])))
                    if u.path == "/api/inventory":
                        I.change_item(app.con, body)
                        return self._json({"ok": True})
                    if u.path == "/api/inventory/bundle":
                        return self._json({"id": I.save_bundle(app.con, body)})
                    if u.path == "/api/networth/asset":
                        return self._json({"id": N.save_asset(app.con, body)})
                    if u.path == "/api/networth/ip":
                        return self._json({"id": N.save_ip(app.con, body)})
                    if u.path == "/api/credit/item":
                        return self._json({"id": C.save_item(app.con, body)})
                    if u.path == "/api/credit/profile":
                        C.set_profile(app.con, body)
                        return self._json({"ok": True})
                    if u.path == "/api/known-balance":
                        return self._json(M.set_known_balance(app.con, body["account"], body["day"], int(body["pence"])))
                    if u.path == "/api/reconcile":
                        return self._json(M.reconcile_lock(app.con, body["account"], body["end"], int(body["statement_pence"])))
                return self._json({"error": "not found"}, 404)
            except PermissionError as e:
                return self._json({"error": str(e)}, 409)
            except Exception as e:
                return self._json({"error": str(e)}, 400)

    return H


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--data", required=True, help="private Daybook folder holding config.json")
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--mesh-host", help="this Mac's ZeroTier address; serves paired devices on the mesh too")
    ap.add_argument("--port", type=int, default=9410)
    ap.add_argument("--starter", help="first run only: a daybook-starter.json from the DayBook setup, used when the data folder has no config yet")
    a = ap.parse_args(argv)
    try:
        how = starter.prepare_data_dir(Path(a.data).expanduser(), Path(a.starter).expanduser() if a.starter else None)
    except (OSError, ValueError) as e:
        print(f"Daybook could not prepare {a.data}: {e}", file=sys.stderr)
        return 2
    print(f"Data folder {a.data}: config {how}", flush=True)
    app = App(Path(a.data).expanduser())
    handler = make_handler(app)
    servers = [ThreadingHTTPServer((a.host, a.port), handler)]
    print(f"Daybook on http://{a.host}:{a.port}", flush=True)
    if a.mesh_host:
        try:
            servers.append(ThreadingHTTPServer((a.mesh_host, a.port), handler))
            app.key = device_key()
            app.mesh_url = f"http://{a.mesh_host}:{a.port}"
            print(f"Also on the mesh at {app.mesh_url} (paired devices only)", flush=True)
        except OSError as e:
            print(f"Mesh address not available ({e}); running on this Mac only", flush=True)
    for s in servers[1:]:
        threading.Thread(target=s.serve_forever, daemon=True).start()
    try:
        servers[0].serve_forever()
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    sys.exit(main())
