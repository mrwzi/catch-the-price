#!/usr/bin/env bash
set -euo pipefail
umask 077

root="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
cd "$root"
app="$root/app"
state="${XDG_STATE_HOME:-$HOME/.local/state}/catch-the-price"
venv="${XDG_DATA_HOME:-$HOME/.local/share}/catch-the-price/venv"
port="${CTP_PORT:-5077}"
url="http://127.0.0.1:${port}/"
mkdir -p "$state"
log="$state/server.log"

if ! command -v python3 >/dev/null 2>&1; then
  printf 'Python 3.9 or newer is required. Install python3 and run this file again.\n' >&2
  exit 1
fi
if ! python3 -c 'import sys; assert sys.version_info >= (3, 9)' 2>/dev/null; then
  printf 'Python 3.9 or newer is required.\n' >&2
  exit 1
fi

app_ready() {
  python3 - "$url" <<'PY'
import json
import sys
from urllib.request import urlopen
try:
    with urlopen(sys.argv[1] + 'api/state', timeout=1) as response:
        state = json.load(response)
    sys.exit(0 if 'products' in state and 'capabilities' in state else 1)
except Exception:
    sys.exit(1)
PY
}

open_browser() {
  if [ "${CTP_NO_BROWSER:-0}" = "1" ]; then
    printf 'Catch The Price is ready at %s\n' "$url"
    return
  fi
  if command -v xdg-open >/dev/null 2>&1; then
    xdg-open "$url" >/dev/null 2>&1 &
  elif command -v gio >/dev/null 2>&1; then
    gio open "$url" >/dev/null 2>&1 &
  else
    printf 'Open %s in your browser.\n' "$url"
  fi
}

if app_ready; then
  open_browser
  exit 0
fi

if [ ! -x "$venv/bin/python" ]; then
  printf 'Preparing Catch The Price for Linux…\n'
  if ! python3 -m venv "$venv" >>"$log" 2>&1; then
    printf 'Could not create the Python environment. Install python3-venv and try again. See %s\n' "$log" >&2
    exit 1
  fi
fi
if ! "$venv/bin/python" -c 'import flask, requests, bs4, plyer' >/dev/null 2>&1; then
  printf 'Installing required packages…\n'
  if ! "$venv/bin/python" -m pip install --disable-pip-version-check -r "$app/requirements.txt" >>"$log" 2>&1; then
    printf 'Package setup failed. See %s\n' "$log" >&2
    exit 1
  fi
fi

CTP_NO_BROWSER=1 nohup "$venv/bin/python" "$app/run.py" >>"$log" 2>&1 </dev/null &
pid=$!
for ((attempt=0; attempt<80; attempt++)); do
  if app_ready; then
    open_browser
    exit 0
  fi
  if ! kill -0 "$pid" 2>/dev/null; then break; fi
  sleep 0.25
done
printf 'The local server did not start. See %s\n' "$log" >&2
exit 1
