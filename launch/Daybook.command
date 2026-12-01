#!/bin/sh
# macOS: double-click to start Daybook. The first time, macOS may ask you to confirm opening it
# (Control-click, then Open), because this download is not yet signed by a registered developer.
cd "$(dirname "$0")/.." || exit 1
if command -v python3 >/dev/null 2>&1; then
  python3 launch.py "$@"
else
  echo "Daybook needs Python 3.10 or later. Install it from python.org, then double-click this again."
fi
printf "\nPress Return to close this window."
read -r _
