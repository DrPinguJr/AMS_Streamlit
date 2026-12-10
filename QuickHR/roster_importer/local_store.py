"""Remember the staff list, name fixes and renamed shifts on this computer only (git-ignored .quickhr_local/)."""

from __future__ import annotations

import csv
import io
import json
import os
from pathlib import Path

from .identity import Alias, Directory, Employee, aliases_to_csv, load_aliases_csv, load_directory_csv

LOCAL_DIR = Path(__file__).resolve().parents[2] / ".quickhr_local"
STAFF = LOCAL_DIR / "staff.csv"
ALIASES = LOCAL_DIR / "aliases.csv"
SHIFT_NAMES = LOCAL_DIR / "shift_names.json"


def _write(path: Path, data: bytes) -> None:
    LOCAL_DIR.mkdir(mode=0o700, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_bytes(data)
    os.chmod(tmp, 0o600)
    os.replace(tmp, path)


def load_staff() -> Directory | None:
    if not STAFF.exists():
        return None
    try:
        directory = load_directory_csv(STAFF.read_bytes(), "staff list saved on this computer")
    except ValueError:
        return None
    return directory if directory.employees else None


def save_staff(directory: Directory) -> None:
    buffer = io.StringIO()
    writer = csv.writer(buffer)
    writer.writerow(["Staff ID", "Full Name"])
    writer.writerows((e.staff_id, e.name) for e in directory.employees)
    _write(STAFF, buffer.getvalue().encode("utf-8"))


def load_aliases() -> list[Alias]:
    try:
        return load_aliases_csv(ALIASES.read_bytes()) if ALIASES.exists() else []
    except ValueError:
        return []


def save_aliases(aliases: list[Alias]) -> None:
    _write(ALIASES, aliases_to_csv(aliases))


def load_shift_names() -> dict[str, str]:
    """Shift code -> its name in QuickHR, only for shifts renamed there."""
    try:
        data = json.loads(SHIFT_NAMES.read_text(encoding="utf-8")) if SHIFT_NAMES.exists() else {}
    except (OSError, ValueError):
        return {}
    return {str(k): str(v) for k, v in data.items() if str(v).strip()} if isinstance(data, dict) else {}


def save_shift_names(names: dict[str, str]) -> None:
    _write(SHIFT_NAMES, json.dumps(names, ensure_ascii=False, indent=2).encode("utf-8"))


__all__ = ["Employee", "load_staff", "save_staff", "load_aliases", "save_aliases", "load_shift_names",
           "save_shift_names", "LOCAL_DIR"]
