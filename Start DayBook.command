#!/bin/sh
# DayBook for Mac: double-click to start. The first time only, macOS may say it cannot check this
# file, because this early release is not yet signed: Control-click it and choose Open.
cd "$(dirname "$0")" || exit 1
ok=no
if command -v python3 >/dev/null 2>&1 && python3 -c 'import sys; sys.exit(0 if sys.version_info >= (3, 10) else 1)' 2>/dev/null; then ok=yes; fi
if [ "$ok" = yes ]; then
  python3 launch.py "$@"
else
  echo "DayBook needs Python 3.10 or later, which is free."
  echo "Opening the download page now. Install it, then double-click Start DayBook again."
  open "https://www.python.org/downloads/macos/"
fi
printf "\nYou can close this window. DayBook stops when you do.\n"
read -r _
