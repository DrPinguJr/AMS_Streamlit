"""Execution journal: pending -> in-flight -> terminal, persisted before every click.

Community Cloud storage is ephemeral, so the journal is also offered as a
downloadable checkpoint that can be imported later. Exactly-once execution after
a crash is NOT promised: an in-flight entry found on load becomes UNKNOWN and must
be reconciled against QuickHR before anything else is attempted.
"""

from __future__ import annotations

import json
import os
import tempfile
import threading
from dataclasses import asdict, dataclass
from pathlib import Path

from .approval import now_sgt

# Execution statuses reported to the operator.
READY = "READY"
BLOCKED = "BLOCKED"
PREVIEW = "PREVIEW"
SKIPPED_EXISTING = "SKIPPED_EXISTING"
ASSIGNED_VERIFIED = "ASSIGNED_VERIFIED"
CONFLICT = "CONFLICT"
NEEDS_MANUAL_ADD = "NEEDS_MANUAL_ADD"
FAILED = "FAILED"
UNKNOWN = "UNKNOWN"
CANCELLED = "CANCELLED"
ALL_STATUSES = (READY, BLOCKED, PREVIEW, SKIPPED_EXISTING, ASSIGNED_VERIFIED, CONFLICT, NEEDS_MANUAL_ADD, FAILED, UNKNOWN, CANCELLED)

# Journal states.
PENDING = "PENDING"
IN_FLIGHT = "IN_FLIGHT"
TERMINAL = "TERMINAL"

DONE = {SKIPPED_EXISTING, ASSIGNED_VERIFIED}  # never attempted again
NEEDS_RECONCILE = {UNKNOWN}

JOURNAL_DIR = Path(tempfile.gettempdir()) / "quickhr_journals"
_FORMAT = "quickhr-roster-journal/1"


@dataclass
class Entry:
    key: str
    state: str = PENDING
    status: str = READY
    note: str = ""
    updated_at: str = ""
    attempts: int = 0  # number of Assign clicks recorded


class Journal:
    def __init__(self, company_id: str, path: Path | None = None):
        self.company_id = company_id
        self.path = path
        self.entries: dict[str, Entry] = {}
        self._lock = threading.Lock()

    # -- persistence ------------------------------------------------------------------------------
    def to_json(self) -> str:
        with self._lock:
            body = {"format": _FORMAT, "company_id": self.company_id, "saved_at": now_sgt(),
                    "entries": [asdict(e) for e in self.entries.values()]}
        return json.dumps(body, indent=2, ensure_ascii=False)

    def save(self) -> None:
        if self.path is None:
            return
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(self.to_json(), encoding="utf-8")
        os.replace(tmp, self.path)  # atomic on POSIX

    @classmethod
    def from_json(cls, text: str, company_id: str, path: Path | None = None) -> "Journal":
        raw = json.loads(text)
        if raw.get("format") != _FORMAT:
            raise ValueError("Not a roster importer checkpoint")
        if raw.get("company_id") != company_id:
            raise ValueError("Checkpoint belongs to a different company")
        journal = cls(company_id, path)
        for item in raw.get("entries", []):
            entry = Entry(**{k: item[k] for k in ("key", "state", "status", "note", "updated_at", "attempts")})
            if entry.state == IN_FLIGHT:  # crashed between intent and result
                entry.state, entry.status = TERMINAL, UNKNOWN
                entry.note = (entry.note + " | in-flight at checkpoint; reconcile before any retry").strip(" |")
            journal.entries[entry.key] = entry
        return journal

    def merge(self, other: "Journal") -> None:
        """Import a checkpoint. Results already known in this session win unless the import is stronger."""
        with self._lock:
            for k, incoming in other.entries.items():
                mine = self.entries.get(k)
                if mine is None or mine.status in (READY, PREVIEW, CANCELLED) or incoming.status in DONE | NEEDS_RECONCILE:
                    self.entries[k] = incoming
        self.save()

    # -- transitions ------------------------------------------------------------------------------
    def get(self, key: str) -> Entry | None:
        return self.entries.get(key)

    def record_intent(self, key: str) -> None:
        """Persist that a write is about to be attempted. Must happen before clicking Assign."""
        with self._lock:
            entry = self.entries.setdefault(key, Entry(key))
            entry.state, entry.status, entry.attempts = IN_FLIGHT, UNKNOWN, entry.attempts + 1
            entry.note, entry.updated_at = "Assign about to be clicked", now_sgt()
        self.save()

    def record(self, key: str, status: str, note: str = "") -> None:
        with self._lock:
            entry = self.entries.setdefault(key, Entry(key))
            entry.state = TERMINAL if status not in (READY, PREVIEW) else PENDING
            entry.status, entry.note, entry.updated_at = status, note, now_sgt()
        self.save()

    def needs_reconcile(self, keys: list[str]) -> list[str]:
        return [k for k in keys if (e := self.entries.get(k)) and (e.state == IN_FLIGHT or e.status in NEEDS_RECONCILE)]

    def delete_file(self) -> None:
        if self.path and self.path.exists():
            self.path.unlink()
