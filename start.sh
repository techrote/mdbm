#!/bin/sh
set -eu
app_dir=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)
if [ ! -x "$app_dir/.venv/bin/python" ]; then
    printf '%s\n' 'Create the environment first: python3 -m venv .venv && .venv/bin/python -m pip install -r requirements.txt' >&2
    exit 1
fi
exec "$app_dir/.venv/bin/python" -I "$app_dir/mdbm.py" "$@"
