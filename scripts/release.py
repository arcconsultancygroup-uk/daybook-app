#!/usr/bin/env python3
"""Build the downloadable Daybook zip from committed files only.

    python3 scripts/release.py            # writes dist/daybook-<version>.zip and its SHA-256

Only files committed to git go in, so private data folders and untracked files cannot leak into a
release. The quality gate must pass first. Uploading the zip is the owner's act, never an agent's.
"""
from __future__ import annotations

import hashlib
import subprocess
import sys
import zipfile
from pathlib import Path

APP = Path(__file__).resolve().parents[1]
LEAVE_OUT = ("AGENTS.md", "scripts/", "tests/", ".gitignore")


def git(*args: str) -> str:
    return subprocess.run(["git", *args], cwd=APP, capture_output=True, text=True, check=True).stdout


def main() -> int:
    if git("status", "--porcelain").strip():
        print("Commit or set aside your changes first: a release is built from committed files only.")
        return 1
    gate = subprocess.run([sys.executable, "scripts/check.py"], cwd=APP)
    if gate.returncode:
        print("The quality gate failed; no release built.")
        return 1
    version = (APP / "VERSION").read_text().strip()
    sha = git("rev-parse", "--short", "HEAD").strip()
    files = [f for f in git("ls-files").splitlines() if f.startswith(LEAVE_OUT) is False]
    out = APP / "dist" / f"daybook-{version}.zip"
    out.parent.mkdir(exist_ok=True)
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as z:
        for f in sorted(files):
            info = zipfile.ZipInfo(f"Daybook/{f}", date_time=(2026, 1, 1, 0, 0, 0))
            executable = f in ("Start DayBook.command", "start-daybook.sh", "launch.py")
            info.external_attr = (0o755 if executable else 0o644) << 16
            info.compress_type = zipfile.ZIP_DEFLATED
            z.writestr(info, subprocess.run(["git", "show", f"HEAD:{f}"], cwd=APP, capture_output=True, check=True).stdout)
        z.writestr(zipfile.ZipInfo("Daybook/BUILD", date_time=(2026, 1, 1, 0, 0, 0)), f"version {version}\ncommit {sha}\n")
    digest = hashlib.sha256(out.read_bytes()).hexdigest()
    (out.parent / (out.name + ".sha256")).write_text(f"{digest}  {out.name}\n")
    print(f"{out.relative_to(APP)}  {len(files)} files  sha256 {digest}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
