"""Frozen approval: workbook digest + mappings + rules + exact selected keys.

Any change to the inputs produces a different digest, which invalidates the approval.
"""

from __future__ import annotations

import hashlib
import json
import uuid
from dataclasses import dataclass
from datetime import datetime
from zoneinfo import ZoneInfo

from .identity import Alias, Directory
from .rules import DateRule, rules_to_json
from .templates import TEMPLATES

SGT = ZoneInfo("Asia/Singapore")


def now_sgt() -> str:
    return datetime.now(SGT).strftime("%Y-%m-%d %H:%M:%S %Z")


def workbook_digest(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def inputs_digest(
    workbook_sha: str,
    sheet: str,
    year: int | None,
    directory: Directory | None,
    aliases: list[Alias],
    rules: dict[str, DateRule],
    label_overrides: dict[str, str],
    company_id: str,
    selected_keys: list[str] | tuple[str, ...],
    shift_names: dict[str, str] | None = None,
) -> str:
    payload = {
        "workbook": workbook_sha,
        "sheet": sheet,
        "year": year,
        "directory": sorted((e.staff_id, e.name) for e in (directory.employees if directory else [])),
        "aliases": sorted((a.source_name, a.staff_id, a.quickhr_name) for a in aliases),
        "rules": rules_to_json(rules),
        "labels": sorted(label_overrides.items()),
        "templates": sorted((t.code, t.name, t.start, t.end) for t in TEMPLATES.values()),
        "shift_names": sorted((shift_names or {}).items()),
        "company": company_id,
        "selected": sorted(selected_keys),
    }
    return hashlib.sha256(json.dumps(payload, sort_keys=True, ensure_ascii=False).encode()).hexdigest()


@dataclass(frozen=True)
class Approval:
    approval_id: str
    digest: str
    company_id: str
    keys: tuple[str, ...]
    provisional_dates: tuple[str, ...]
    created_at: str

    @property
    def count(self) -> int:
        return len(self.keys)


def freeze(digest: str, company_id: str, keys: list[str], provisional_dates: list[str]) -> Approval:
    return Approval(uuid.uuid4().hex, digest, company_id, tuple(sorted(keys)), tuple(sorted(provisional_dates)), now_sgt())


def approval_valid(approval: Approval | None, current_digest: str, company_id: str) -> bool:
    return approval is not None and approval.digest == current_digest and approval.company_id == company_id and approval.count > 0
