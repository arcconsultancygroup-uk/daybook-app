"""Single-owner Daybook access. Password material stays in the private data folder."""
from __future__ import annotations

import argparse
from base64 import b64decode, b64encode
from collections import deque
import getpass
import hashlib
import hmac
import json
import os
from pathlib import Path
import secrets
import shutil
import subprocess
import sys
import tempfile
import threading
import time


SESSION_SECONDS = 8 * 3600
LINK_SECONDS = 5 * 60
FRESH_SECONDS = 5 * 60
COOKIE = "daybook_session"


def native_available() -> bool:
    return sys.platform == "darwin" and shutil.which("swift") is not None


def verify_device() -> bool:
    """Only the operating system receives the owner's fingerprint or device password."""
    if not native_available():
        return False
    try:
        reply = subprocess.run(
            ["/usr/bin/swift", str(Path(__file__).with_name("device_access.swift"))],
            stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=120,
        )
    except (OSError, subprocess.TimeoutExpired):
        return False
    return reply.returncode == 0


def _digest(token: str) -> bytes:
    return hashlib.sha256(token.encode()).digest()


def _derive(password: str, salt: bytes) -> bytes:
    return hashlib.scrypt(password.encode(), salt=salt, n=2**15, r=8, p=1, dklen=32, maxmem=64*1024**2)


class Access:
    def __init__(self, data_dir, clock=time.monotonic):
        self.path = Path(data_dir) / "daybook-access.json"
        self.clock = clock
        self.lock = threading.RLock()
        self.native_prompt = threading.Lock()
        self.sessions = {}
        self.links = {}
        self.attempts = {}

    def password_set(self):
        return self.path.exists()

    def write_password(self, password):
        if not isinstance(password, str) or not 10 <= len(password) <= 256:
            raise ValueError("Choose a password of 10 to 256 characters.")
        salt = secrets.token_bytes(16)
        with self.lock:
            material = {"salt": b64encode(salt).decode(), "hash": b64encode(_derive(password, salt)).decode()}
            with tempfile.NamedTemporaryFile(mode="w", dir=self.path.parent, delete=False) as f:
                try:
                    json.dump(material, f)
                    f.flush()
                    os.fsync(f.fileno())
                    f.close()
                    os.replace(f.name, self.path)
                finally:
                    Path(f.name).unlink(missing_ok=True)
            self.sessions.clear()
            self.links.clear()
            self.attempts.clear()

    def _attempt(self, peer):
        now = self.clock()
        recent = self.attempts.setdefault(peer, deque())
        while recent and recent[0] <= now - 300:
            recent.popleft()
        if len(recent) >= 6:
            raise ValueError("Too many attempts. Try again in five minutes.")
        recent.append(now)

    def password_login(self, password, peer):
        with self.lock:
            self._attempt(peer)
            if self.password_set() and isinstance(password, str) and 0 < len(password) <= 256:
                record = json.loads(self.path.read_text())
                actual = _derive(password, b64decode(record["salt"]))
                if hmac.compare_digest(actual, b64decode(record["hash"])):
                    self.attempts.pop(peer, None)
                    return self.issue("password")
        raise ValueError("The password did not match.")

    def device_login(self, peer):
        if not self.native_prompt.acquire(blocking=False):
            raise ValueError("A device sign-in is already open on this Mac.")
        try:
            with self.lock:
                self._attempt(peer)
            if not verify_device():
                raise ValueError("Device verification was cancelled or unavailable. You can use your Daybook password.")
            with self.lock:
                self.attempts.pop(peer, None)
                return self.issue("device")
        finally:
            self.native_prompt.release()

    def _expire(self):
        now = self.clock()
        for store in (self.sessions, self.links):
            for key in [key for key, record in store.items() if record[0] <= now]:
                del store[key]

    def issue(self, method):
        with self.lock:
            self._expire()
            token = secrets.token_urlsafe(32)
            now = self.clock()
            self.sessions[_digest(token)] = (now + SESSION_SECONDS, method, now)
            return token

    def valid(self, token):
        with self.lock:
            self._expire()
            return _digest(token) in self.sessions

    def fresh(self, token):
        with self.lock:
            self._expire()
            record = self.sessions.get(_digest(token))
            return bool(record and record[1] in ("password", "device") and self.clock() - record[2] < FRESH_SECONDS)

    def logout(self, token):
        with self.lock:
            self.sessions.pop(_digest(token), None)

    def magic_link(self, session):
        with self.lock:
            if not self.fresh(session):
                raise ValueError("Sign in again with your password or device to make a link.")
            # Only the most recent link can be used.
            self.links.clear()
            token = secrets.token_urlsafe(32)
            self.links[_digest(token)] = (self.clock() + LINK_SECONDS, _digest(session))
            return token

    def redeem(self, token):
        with self.lock:
            self._expire()
            record = self.links.pop(_digest(token), None) if isinstance(token, str) else None
            if record:
                return self.issue("link")
        raise ValueError("This sign-in link has expired or has already been used.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Set the owner password from the private Daybook data folder.")
    parser.add_argument("--data", required=True, type=Path)
    args = parser.parse_args()
    if not (args.data / "config.json").is_file():
        parser.error("Choose your existing Daybook data folder.")
    if not sys.stdin.isatty():
        parser.error("Run this command in an interactive terminal.")
    pw = getpass.getpass("New Daybook password (at least 10 characters): ")
    if not hmac.compare_digest(pw.encode(), getpass.getpass("Repeat password: ").encode()):
        parser.error("The two passwords differ.")
    Access(args.data).write_password(pw)
    print("Password saved. Restart Daybook to end existing sessions.")
