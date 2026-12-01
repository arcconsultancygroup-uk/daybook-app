#!/usr/bin/env python3
"""Start Daybook for everyday use: one command, one window.

First run: creates your data folder (default ~/Daybook), uses a daybook-starter.json from the DayBook
setup if it finds one, asks you to choose a Daybook password, then opens Daybook in your browser.
Later runs: just opens Daybook. Your data stays in the data folder on this computer.

    python3 launch.py                         # default data folder ~/Daybook
    python3 launch.py --data /path/to/folder  # another folder
    python3 launch.py --starter ~/Downloads/daybook-starter.json
"""
from __future__ import annotations

import argparse
import getpass
import hmac
import os
import socket
import sys
import threading
import webbrowser
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

if sys.version_info < (3, 10):
    sys.exit("Daybook needs Python 3.10 or later. Install it from python.org, then run this again.")

import access  # noqa: E402
import server  # noqa: E402
import starter  # noqa: E402


def find_starter(explicit: str | None) -> Path | None:
    if explicit:
        return Path(explicit).expanduser()
    for place in (HERE / "daybook-starter.json", Path.home() / "Downloads" / "daybook-starter.json"):
        if place.is_file():
            return place
    return None


def port_in_use(port: int) -> bool:
    with socket.socket() as s:
        return s.connect_ex(("127.0.0.1", port)) == 0


def choose_password(data: Path) -> None:
    print("\nChoose a Daybook password. It protects Daybook on this computer and is stored only as a scrambled hash in your data folder.")
    for _ in range(3):
        pw = getpass.getpass("New password (at least 10 characters): ")
        if hmac.compare_digest(pw.encode(), getpass.getpass("Repeat it: ").encode()) is False:
            print("The two passwords differ. Try again.")
            continue
        try:
            access.Access(data).write_password(pw)
            print("Password saved.\n")
            return
        except ValueError as e:
            print(e)
    sys.exit("No password saved. Run Daybook again when you are ready.")


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="Start Daybook.")
    ap.add_argument("--data", default=os.environ.get("DAYBOOK_DATA", str(Path.home() / "Daybook")))
    ap.add_argument("--starter", help="a daybook-starter.json from the DayBook setup (first run only)")
    ap.add_argument("--port", type=int, default=9410)
    ap.add_argument("--no-browser", action="store_true")
    a = ap.parse_args(argv)

    data = Path(a.data).expanduser()
    url = f"http://127.0.0.1:{a.port}"
    if port_in_use(a.port):
        print(f"Daybook already seems to be running. Opening {url}")
        if a.no_browser is False:
            webbrowser.open(url)
        return 0

    first_run = (data / "config.json").exists() is False
    found = find_starter(a.starter) if first_run else None
    try:
        how = starter.prepare_data_dir(data, found)
    except (OSError, ValueError) as e:
        print(f"Daybook could not use the starter file {found}: {e}")
        print("Starting with a blank setup instead. You can set everything up inside Daybook.")
        found = None
        how = starter.prepare_data_dir(data, None)
    print(f"Your Daybook data folder: {data} ({'config ' + how})")
    if found and first_run:
        print("Set up from your answers.")
        if found.resolve().parent != HERE:
            print(f"You can delete {found} now; Daybook has copied what it needs.")

    if access.Access(data).password_set() is False:
        if sys.stdin.isatty() is False:
            sys.exit("Run Daybook from a terminal window the first time, so you can choose a password.")
        choose_password(data)

    print(f"Daybook is running at {url}. Keep this window open while you use it; close it to stop Daybook.")
    if a.no_browser is False:
        threading.Timer(1.0, webbrowser.open, args=(url,)).start()
    return server.main(["--data", str(data), "--port", str(a.port)]) or 0


if __name__ == "__main__":
    sys.exit(main())
