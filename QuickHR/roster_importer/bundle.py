"""The zip that staff download from the website to run the importer on their own Windows PC or Mac.

Only files tracked in Git go in, so logins (.streamlit/secrets.toml), saved staff lists (.quickhr_local/),
journals and uploaded rosters can never be included. Old tools (archive/) and tests are left out.
"""

from __future__ import annotations

import io
import subprocess
import time
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
FOLDER = "QuickHR-Importer"  # the folder the zip unpacks into
LEAVE_OUT = ("archive/", "tests/")


def tracked_files(root: Path = ROOT) -> list[str]:
    """Paths Git tracks in this folder. Raises when Git or the repository is not available."""
    out = subprocess.run(["git", "-C", str(root), "ls-files", "-z"], capture_output=True, check=True, timeout=30)
    return sorted(p for p in out.stdout.decode("utf-8").split("\0") if p)


def _private(rel: str) -> bool:
    name = rel.rsplit("/", 1)[-1]
    return (name == "secrets.toml" or (name.startswith(".env") and not name.endswith(".example"))
            or rel.startswith((".quickhr_local/", ".venv")))


def build_zip(root: Path = ROOT, files: list[str] | None = None) -> bytes:
    files = tracked_files(root) if files is None else files
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
        for rel in files:
            path = root / rel
            if rel.startswith(LEAVE_OUT) or _private(rel) or not path.is_file():
                continue
            data = path.read_bytes()
            if rel.endswith(".bat"):  # Windows needs CRLF line endings in batch files
                data = data.replace(b"\r\n", b"\n").replace(b"\n", b"\r\n")
            info = zipfile.ZipInfo(f"{FOLDER}/{rel}", date_time=time.localtime(path.stat().st_mtime)[:6])
            info.compress_type = zipfile.ZIP_DEFLATED
            info.create_system = 3  # Unix, so a Mac keeps the "can run" permission on .command files
            info.external_attr = (0o100000 | (0o755 if rel.endswith(".command") else 0o644)) << 16
            archive.writestr(info, data)
    return buffer.getvalue()
