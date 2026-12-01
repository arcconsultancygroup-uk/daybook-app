#!/bin/sh
# DayBook for Linux: run  sh start-daybook.sh  from this folder. Needs Python 3.10 or later.
cd "$(dirname "$0")" || exit 1
exec python3 launch.py "$@"
