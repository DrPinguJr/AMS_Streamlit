"""Ask for the QuickHR login in Terminal and save it to .streamlit/secrets.toml (git-ignored).

Run by "Start QuickHR" (.command on Mac, .bat on Windows) the first time, and by "Change QuickHR login".
"""

from __future__ import annotations

import getpass
import json
import os
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SECRETS = ROOT / ".streamlit" / "secrets.toml"
KEYS = ("QUICKHR_EMAIL", "QUICKHR_PASSWORD", "QUICKHR_COMPANY_ID", "QUICKHR_ALLOW_LIVE")


def toml_string(value: str) -> str:
    return json.dumps(value)  # JSON string escapes are valid TOML basic-string escapes


def main() -> int:
    print("\nQuickHR login setup (saved only on this computer, in .streamlit/secrets.toml)\n")
    email = input("QuickHR email: ").strip()
    password = getpass.getpass("QuickHR password (typing is hidden): ")
    if not email or not password:
        print("Email and password are both needed. Nothing was saved.")
        return 1
    answer = input("Allow it to write shifts into QuickHR? [Y/n]: ").strip().lower()
    allow = "false" if answer in ("n", "no") else "true"

    kept = []
    if SECRETS.exists():
        pattern = re.compile(r"^\s*(" + "|".join(KEYS) + r")\s*=")
        kept = [line for line in SECRETS.read_text(encoding="utf-8").splitlines() if not pattern.match(line)]
    lines = [*kept, f"QUICKHR_EMAIL = {toml_string(email)}", f"QUICKHR_PASSWORD = {toml_string(password)}",
             'QUICKHR_COMPANY_ID = "sel_244537"', f"QUICKHR_ALLOW_LIVE = {allow}"]
    SECRETS.parent.mkdir(exist_ok=True)
    SECRETS.write_text("\n".join(lines) + "\n", encoding="utf-8")
    try:
        os.chmod(SECRETS, 0o600)  # owner-only on macOS/Linux; Windows keeps the user's folder permissions
    except OSError:
        pass
    print(f"Saved. Writing to QuickHR is {'ON' if allow == 'true' else 'OFF'}.\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
