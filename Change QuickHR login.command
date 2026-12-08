#!/bin/bash
# Double-click to change the QuickHR email/password saved on this Mac.
cd "$(dirname "$0")" || exit 1
.venv/bin/python -m QuickHR.roster_importer.setup_secrets
read -n 1 -s -r -p "Done. Press any key to close this window."; echo
