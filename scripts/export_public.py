#!/usr/bin/env python3
"""Export the current commit to the public repository, with fresh history.

    DAYBOOK_DATA=<private folder> python3 scripts/export_public.py [--to ../daybook-app-public]

This private repository's early history contains the owner's personal details, so it must never be
pushed to a public remote. This script copies only the files committed at HEAD into a separate
repository and commits them there as one new commit. The first run creates that repository with its
remote set to the public GitHub address. It never pushes: review the commit, then push it yourself.
"""
from __future__ import annotations

import argparse
import os
import shutil
import subprocess
import sys
import tarfile
import io
from pathlib import Path

APP = Path(__file__).resolve().parents[1]
PUBLIC_REMOTE = "https://github.com/arcconsultancygroup-uk/daybook-app.git"


def run(*args: str, cwd: Path, capture: bool = True) -> str:
    return subprocess.run(args, cwd=cwd, check=True, capture_output=capture, text=True).stdout if capture else ""


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--to", default=str(APP.parent / "daybook-app-public"))
    a = ap.parse_args()
    target = Path(a.to).resolve()
    if target == APP or APP in target.parents:
        print("Choose a folder outside this repository.")
        return 1
    if run("git", "status", "--porcelain", cwd=APP).strip():
        print("Commit your changes first: only committed files are exported.")
        return 1
    if os.environ.get("DAYBOOK_DATA") is None:
        print("Set DAYBOOK_DATA to the private data folder so the personal-details scan runs before anything goes public.")
        return 1
    if subprocess.run([sys.executable, "scripts/check.py"], cwd=APP).returncode:
        print("The quality gate failed; nothing exported.")
        return 1

    fresh = (target / ".git").exists() is False
    if fresh:
        target.mkdir(parents=True, exist_ok=True)
        run("git", "init", "-q", "-b", "main", cwd=target)
        run("git", "remote", "add", "origin", PUBLIC_REMOTE, cwd=target)
    for item in target.iterdir():
        if item.name == ".git":
            continue
        shutil.rmtree(item) if item.is_dir() else item.unlink()
    archive = subprocess.run(["git", "archive", "--format=tar", "HEAD"], cwd=APP, check=True, capture_output=True).stdout
    with tarfile.open(fileobj=io.BytesIO(archive)) as tar:
        tar.extractall(target, filter="data")

    version = (APP / "VERSION").read_text().strip()
    run("git", "add", "-A", cwd=target)
    if run("git", "status", "--porcelain", cwd=target).strip() == "":
        print(f"{target}: already up to date.")
        return 0
    message = f"DayBook {version}" if fresh else f"DayBook {version}: update"
    run("git", "commit", "-q", "-m", message, cwd=target)
    print(f"{target}: committed '{message}'. Review it, then push it yourself:  git -C '{target}' push -u origin main")
    return 0


if __name__ == "__main__":
    sys.exit(main())
