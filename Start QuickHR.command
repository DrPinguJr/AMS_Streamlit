#!/bin/bash
# Double-click in Finder to start the AMS Workspace on this Mac and open the QuickHR Roster Importer.
cd "$(dirname "$0")" || exit 1
URL="http://localhost:8501/roster-importer"
pause() { read -n 1 -s -r -p "Press any key to close this window."; echo; }

# Replace any older copy of this app still running on port 8501, so the newest version opens.
for pid in $(lsof -t -nP -iTCP:8501 -sTCP:LISTEN 2>/dev/null); do
  if ps -o command= -p "$pid" | grep -q "streamlit run app.py"; then
    echo "Restarting the AMS Workspace that was already running..."
    kill "$pid" 2>/dev/null
    sleep 2
  else
    echo "Port 8501 is used by another program. Close it and try again."
    pause
    exit 1
  fi
done

echo "Getting the latest version..."
git pull --ff-only --quiet 2>/dev/null || echo "(Could not update from GitHub - using the copy on this Mac.)"

if [ ! -x .venv/bin/python ]; then
  PY=""
  for c in python3.13 python3.12 python3.11 python3.10 /opt/homebrew/bin/python3.12 /usr/local/bin/python3.12; do
    if command -v "$c" >/dev/null 2>&1 && "$c" -c 'import sys; sys.exit(sys.version_info < (3, 10))'; then PY="$c"; break; fi
  done
  if [ -z "$PY" ]; then echo "Python 3.10 or newer is needed. In Terminal run:  brew install python@3.12"; pause; exit 1; fi
  echo "First run: setting up (takes a minute)..."
  "$PY" -m venv .venv || { pause; exit 1; }
fi

echo "Checking requirements..."
.venv/bin/python -m pip install --quiet --disable-pip-version-check -r requirements.txt || { echo "Install failed."; pause; exit 1; }

if [ ! -f .streamlit/secrets.toml ] || ! grep -q '^QUICKHR_PASSWORD' .streamlit/secrets.toml; then
  .venv/bin/python -m QuickHR.roster_importer.setup_secrets || { pause; exit 1; }
fi

echo
echo "Opening $URL"
echo "Keep this window open while you use QuickHR. Close it (or press Ctrl+C) to stop."
(sleep 5; open "$URL") &
REQUIRE_LOGIN=0 exec .venv/bin/python -m streamlit run app.py --server.headless true --server.port 8501
