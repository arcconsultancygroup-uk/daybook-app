#!/usr/bin/env python3
"""Daybook quality gate. Every agent and every commit must pass it.

    python3 scripts/check.py                 # code checks
    DAYBOOK_DATA=<private folder> python3 scripts/check.py   # also scans for the owner's personal details

Exit code 0 means every check passed. Anything else names what failed.
"""
from __future__ import annotations

import json
import os
import py_compile
import re
import subprocess
import sys
from pathlib import Path

APP = Path(__file__).resolve().parents[1]
STATIC = APP / "static"
FAILS: list[str] = []
# Ordinary words and public institutions that may appear in product code even when they also appear in the owner's config
GENERIC = {"personal", "monzo", "lloyds", "revolut", "tide", "court fine", "everyday", "transfer"}


def fail(msg: str) -> None:
    FAILS.append(msg)


def tracked_files() -> list[Path]:
    out = subprocess.run(["git", "ls-files", "--cached", "--others", "--exclude-standard"], cwd=APP, capture_output=True, text=True)
    return [APP / f for f in out.stdout.splitlines() if f and not f.startswith("example/")]


def check_tests() -> None:
    r = subprocess.run([sys.executable, "-m", "unittest", "discover", "-s", "tests"], cwd=APP, capture_output=True, text=True)
    if r.returncode:
        fail("Tests fail:\n" + r.stderr[-1500:])


def check_compile() -> None:
    for f in APP.glob("*.py"):
        try:
            py_compile.compile(str(f), doraise=True)
        except py_compile.PyCompileError as e:
            fail(f"{f.name} does not compile: {e}")


def check_voice() -> None:
    """Interface text and docs: no exclamation in prose, at most one negation per code line (house voice rule)."""
    for f in [*STATIC.glob("*.html"), *STATIC.glob("*.js"), APP / "README.md", APP / "AGENTS.md"]:
        if f.exists() is False:
            continue
        for n, line in enumerate(f.read_text(encoding="utf-8").splitlines(), 1):
            if line.count("!") > 1:
                fail(f"{f.name}:{n} has more than one '!' (rewrite with === false or a named condition)")
    for f in (APP / "README.md", APP / "AGENTS.md"):
        if f.exists() and re.search(r"[A-Za-z]!(\s|$)", f.read_text(encoding="utf-8")):
            fail(f"{f.name} uses an exclamation mark in prose")


def check_design() -> None:
    html = (STATIC / "index.html").read_text(encoding="utf-8")
    nav = re.search(r'<nav class="tabs".*?</nav>', html, re.S)
    tabs = re.findall(r'<button data-v="([^"]+)"', nav.group(0)) if nav else []
    if tabs != ["today", "review", "ventures", "debts", "analysis", "plan"]:
        fail("The phone bar must have Today, Review, Map, Debts, Analysis and Plan in that order.")
    for f in [*STATIC.glob("*.html"), *STATIC.glob("*.js")]:
        text = f.read_text(encoding="utf-8")
        for m in re.finditer(r"""(?:src|href)=["'](https?://[^"']+)""", text):
            url = m.group(1)
            if any(ok in url for ok in ("cdnjs.cloudflare.com", "gov.uk", "help.", "dashboard.stripe.com")):
                continue
            fail(f"{f.name} loads or links an outside address: {url}. Data stays local; justify it in AGENTS.md first.")
        if re.search(r"localStorage\.setItem\([^)]*(tx|ledger|balance|debt)", text, re.I):
            fail(f"{f.name} stores financial data in the browser; it belongs in the server database.")


def check_personal() -> None:
    """The product never contains the owner's details. Names come from the private config when DAYBOOK_DATA is set."""
    words: set[str] = set()
    data = os.environ.get("DAYBOOK_DATA")
    if data:
        cfg = json.loads((Path(data) / "config.json").read_text(encoding="utf-8"))
        words |= {cfg.get("owner_name", "")} | set(cfg.get("own_names", []))
        words |= {v["name"] for v in cfg.get("ventures", []) if v.get("owner") != "you"}
        words |= {d["c"].split(" (")[0] for d in cfg.get("debts", [])}
        words |= {a["name"] for a in cfg.get("accounts", [])}
        hp = cfg.get("hire_planner") or {}
        words |= {hp.get("platform", ""), hp.get("payee", "")}
    words = {w.strip() for w in words if w and len(w.strip()) >= 4 and w.strip().lower() not in GENERIC}
    patterns = [re.compile(r"\b\d{2}-\d{2}-\d{2}\b"), re.compile(r"\b[A-Z]{1,2}\d{1,2}[A-Z]?\s\d[A-Z]{2}\b"),
                re.compile(r"[\w.+-]+@[\w-]+\.[\w.]+")]
    for f in tracked_files():
        if f.suffix not in (".py", ".js", ".html", ".css", ".md", ".json") or f.name == "check.py":
            continue
        text = f.read_text(encoding="utf-8", errors="ignore")
        for w in words:
            if re.search(r"\b" + re.escape(w) + r"\b", text, re.I):
                fail(f"{f.relative_to(APP)} contains a personal name or detail ('{w}'). Move it to the private config.")
        for p in patterns:
            for m in p.finditer(text):
                if "example" in m.group(0) or "noreply" in m.group(0):
                    continue
                fail(f"{f.relative_to(APP)} contains what looks like a sort code, postcode or email: {m.group(0)}")


def main() -> int:
    for check in (check_compile, check_tests, check_voice, check_design, check_personal):
        check()
    if FAILS:
        print("Daybook quality gate: FAILED\n")
        for f in FAILS:
            print(" -", f)
        return 1
    print("Daybook quality gate: passed (compile, tests, voice, design, personal data"
          + ("" if os.environ.get("DAYBOOK_DATA") else "; set DAYBOOK_DATA to scan for the owner's names") + ")")
    return 0


if __name__ == "__main__":
    sys.exit(main())
