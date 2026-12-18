#!/bin/zsh
set -eu

dashboard_dir="$(cd -- "${0:h}" && pwd -P)"
dashboard_url="http://127.0.0.1:8793/"
dashboard_python="$(command -v python3)"

dashboard_ready() {
  curl --noproxy '*' -fs --max-time 1 "${dashboard_url}api/dashboard/overview" |
    "$dashboard_python" -c 'import json,sys; d=json.load(sys.stdin); sys.exit(d.get("application") != "content-operations-dashboard")' 2>/dev/null
}

if ! dashboard_ready; then
  "$dashboard_python" - "$dashboard_dir" <<'PY'
from pathlib import Path
import subprocess
import sys

folder = Path(sys.argv[1])
logs = Path.home() / "Library/Logs/ContentDashboard"
logs.mkdir(parents=True, exist_ok=True)
with (logs / "server.log").open("ab") as output, (logs / "server-error.log").open("ab") as errors:
    subprocess.Popen(
        [sys.executable, "-B", str(folder / "server.py")], cwd=folder, start_new_session=True,
        stdin=subprocess.DEVNULL, stdout=output, stderr=errors,
    )
PY
  for attempt in {1..25}; do
    if dashboard_ready; then break; fi
    sleep 0.25
  done
  if ! dashboard_ready; then
    printf '%s\n' "看板未响应。日志位于 ~/Library/Logs/ContentDashboard/" >&2
    exit 1
  fi
fi
if [[ "${1:-}" != "--no-open" ]]; then
  open "$dashboard_url"
fi
printf '%s\n' "$dashboard_url"
