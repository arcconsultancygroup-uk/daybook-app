import io
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import access
import server


class AccessTests(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.time = 100.0
        self.lock = access.Access(self.folder.name, lambda: self.time)

    def test_password_is_salted_and_sessions_expire(self):
        self.lock.write_password("A private passphrase")
        record = self.lock.path.read_text()
        self.assertNotIn("A private passphrase", record)
        self.assertEqual(self.lock.path.stat().st_mode & 0o777, 0o600)
        session = self.lock.password_login("A private passphrase", "local")
        self.assertTrue(self.lock.valid(session))
        self.assertFalse(self.lock.valid("guess"))
        self.time += access.SESSION_SECONDS + 1
        self.assertFalse(self.lock.valid(session))

    def test_link_single_use_expiry_and_password_rotation(self):
        original = self.lock.issue("device")
        link = self.lock.magic_link(original)
        self.lock.logout(original)
        self.assertFalse(self.lock.valid(original))
        via_link = self.lock.redeem(link)
        self.assertFalse(self.lock.fresh(via_link))
        with self.assertRaises(ValueError):
            self.lock.redeem(link)
        second = self.lock.issue("device")
        expired = self.lock.magic_link(second)
        self.time += access.LINK_SECONDS + 1
        with self.assertRaises(ValueError):
            self.lock.redeem(expired)
        self.lock.write_password("A second passphrase")
        self.assertFalse(self.lock.valid(via_link))
        self.assertFalse(self.lock.valid(second))

    def test_device_auth_and_throttle(self):
        with patch.object(access, "verify_device", return_value=False):
            for _ in range(6):
                with self.assertRaisesRegex(ValueError, "cancelled"):
                    self.lock.device_login("local")
        with patch.object(access, "verify_device", return_value=True) as verify:
            with self.assertRaisesRegex(ValueError, "Too many attempts"):
                self.lock.device_login("local")
            verify.assert_not_called()
            self.time += 301
            self.assertTrue(self.lock.valid(self.lock.device_login("local")))


class Request:
    def __init__(self, wire):
        self.wire = wire
        self.result = bytearray()

    def makefile(self, *args):
        return io.BytesIO(self.wire)

    def sendall(self, data):
        self.result.extend(data)


class HttpAccessTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.data = Path(self.tmp.name)
        self.data.joinpath("config.json").write_text((server.HERE / "example/config.json").read_text())
        self.app = server.App(self.data)
        self.addCleanup(self.app.con.close)
        self.handler = server.make_handler(self.app)
        self.server = type("Server", (), {"server_address": ("127.0.0.1", 9410)})()

    def request(self, method, path, body=None, cookie="", peer="127.0.0.1", host="127.0.0.1:9410", origin=None):
        payload = json.dumps(body or {}).encode()
        headers = [f"{method} {path} HTTP/1.0", "Host: " + host, "Cookie: " + cookie,
                   "Content-Type: application/json", "Content-Length: " + str(len(payload))]
        if origin:
            headers.append("Origin: " + origin)
        req = Request(("\r\n".join(headers) + "\r\n\r\n").encode() + payload)
        self.handler(req, (peer, 12345), self.server)
        return bytes(req.result)

    def test_private_routes_require_session_and_logout_revokes_it(self):
        self.assertIn(b"<h1 id=\"title\">Sign in", self.request("GET", "/"))
        for path in ("/api/state", "/api/profile", "/api/pair", "/legacy/report.html", "/static/index.html"):
            self.assertIn(b"401 Unauthorized", self.request("GET", path))
        for path in ("/static/daybook.css", "/static/access-screen.css", "/static/daybook-mark.svg", "/static/daybook-lockup.svg"):
            self.assertIn(b"200 OK", self.request("GET", path))
        self.assertIn(b"401 Unauthorized", self.request("POST", "/api/settings", {}))
        self.assertIn(b"401 Unauthorized", self.request("POST", "/api/auth/set-password", {"password":"a new password"}))
        self.app.access.write_password("Temporary owner password")
        login = self.request("POST", "/api/auth/password", {"password":"Temporary owner password"})
        cookie = next(v for v in login.split(b"\r\n") if v.startswith(b"Set-Cookie: ")).split(b": ", 1)[1].split(b";")[0].decode()
        self.assertIn(b"200 OK", self.request("GET", "/api/state", cookie=cookie))
        self.assertIn(b"200 OK", self.request("POST", "/api/auth/logout", cookie=cookie))
        self.assertIn(b"401 Unauthorized", self.request("GET", "/api/state", cookie=cookie))

    def test_pairing_precedes_login_and_native_requires_localhost(self):
        self.app.key = "test-pairing-key"
        self.app.mesh_url = "http://10.0.0.1:9410"
        self.assertIn(b"401 Unauthorized", self.request("GET", "/signin", peer="10.0.0.2"))
        self.assertIn(b"303 See Other", self.request("GET", "/?key=test-pairing-key", peer="10.0.0.2"))
        self.assertIn(b"403 Forbidden", self.request("POST", "/api/auth/device", peer="10.0.0.2", cookie="mpk=test-pairing-key"))
        self.assertIn(b"403 Forbidden", self.request("POST", "/api/auth/device", origin="https://example.invalid"))
        self.assertIn(b"403 Forbidden", self.request("GET", "/api/state", host="example.invalid"))
