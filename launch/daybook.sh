#!/bin/sh
# Linux and other Unix systems: run  sh launch/daybook.sh  from the Daybook folder.
cd "$(dirname "$0")/.." || exit 1
exec python3 launch.py "$@"
