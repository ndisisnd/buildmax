#!/bin/sh
# Stands in for any program. Tests link a program's name to this file, and write what it does in
# NAME.script beside the link. macOS checks each new executable when it first starts, which takes
# 200 ms, so this one file serves all tests. It notes its arguments in NAME.calls.
echo "$@" >> "$0.calls"
[ ! -e "$0.script" ] || . "$0.script"
