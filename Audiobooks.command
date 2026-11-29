#!/bin/bash
# Double-click: starts Audiobooks in this Terminal window. No server, no ports, no internet.
cd "$(dirname "$0")" || exit 1
printf '\033]0;Audiobooks\007'  # window title
UV="$(command -v uv || echo "$HOME/.local/bin/uv")"
exec "$UV" run --quiet --no-sync python audiobooks.py "$@"
