"""Employee identity: directory, operator-reviewed aliases and conservative resolution.

IDs are always strings. A name resolves only through a reviewed alias or a unique
exact directory match after NFC/whitespace/casefold normalisation. Fuzzy matches
are suggestions shown to the operator, never used automatically.
"""

from __future__ import annotations

import csv
import difflib
import io
import re
from dataclasses import dataclass, field

from .text import clean, key

_ID_HEADERS = ("staff id", "employee id", "emp id", "id", "employee no", "employee code", "staff no")
_NAME_HEADERS = ("full name", "name", "employee name", "staff name")
_LABEL = re.compile(r"^(?P<name>.+?)\s*\((?P<id>[^()]+)\)$")


@dataclass(frozen=True)
class Employee:
    staff_id: str
    name: str


@dataclass
class Directory:
    employees: list[Employee] = field(default_factory=list)
    source: str = ""
    complete: bool = True  # False when discovery may have missed people
    problems: list[str] = field(default_factory=list)

    def by_id(self) -> dict[str, Employee]:
        return {e.staff_id: e for e in self.employees}

    def by_name(self) -> dict[str, list[Employee]]:
        out: dict[str, list[Employee]] = {}
        for e in self.employees:
            out.setdefault(key(e.name), []).append(e)
        return out


@dataclass(frozen=True)
class Alias:
    source_name: str
    staff_id: str
    quickhr_name: str = ""


@dataclass(frozen=True)
class Resolution:
    status: str  # ALIAS, DIRECTORY, UNRESOLVED, AMBIGUOUS, INVALID_ALIAS, NOT_IN_QUICKHR, NOT_MAPPED
    staff_id: str = ""
    matched_name: str = ""
    reason: str = ""
    suggestions: tuple[str, ...] = ()
    name_checked: bool = True  # False: QuickHR name unknown, match by staff ID only

    @property
    def resolved(self) -> bool:
        return self.status in ("ALIAS", "DIRECTORY")


def _pick(headers: list[str], wanted: tuple[str, ...]) -> int | None:
    normalised = [key(h) for h in headers]
    for name in wanted:
        if name in normalised:
            return normalised.index(name)
    return None


def _read_csv(data: bytes) -> list[list[str]]:
    text = data.decode("utf-8-sig")
    return [row for row in csv.reader(io.StringIO(text)) if any(c.strip() for c in row)]


def load_directory_csv(data: bytes, source: str = "uploaded CSV") -> Directory:
    rows = _read_csv(data)
    if not rows:
        raise ValueError("The directory CSV is empty")
    id_col, name_col = _pick(rows[0], _ID_HEADERS), _pick(rows[0], _NAME_HEADERS)
    if id_col is None or name_col is None:
        raise ValueError("The directory CSV needs a staff ID column and a name column (e.g. 'Staff ID', 'Full Name')")
    directory = Directory(source=source)
    seen: dict[str, str] = {}
    for number, row in enumerate(rows[1:], start=2):
        staff_id = clean(row[id_col]) if id_col < len(row) else ""
        name = clean(row[name_col]) if name_col < len(row) else ""
        if not staff_id or not name:
            directory.problems.append(f"Row {number}: missing ID or name, skipped")
            continue
        if staff_id in seen and key(seen[staff_id]) != key(name):
            directory.problems.append(f"Row {number}: ID {staff_id} already used for a different name; both kept out")
            directory.employees = [e for e in directory.employees if e.staff_id != staff_id]
            continue
        if staff_id in seen:
            continue
        seen[staff_id] = name
        directory.employees.append(Employee(staff_id, name))
    return directory


def parse_picker_label(label: str) -> Employee | None:
    """QuickHR picker labels look like 'Full Name (ID)'."""
    match = _LABEL.match(clean(label))
    return Employee(clean(match.group("id")), clean(match.group("name"))) if match else None


def load_aliases_csv(data: bytes) -> list[Alias]:
    rows = _read_csv(data)
    if not rows:
        return []
    headers = [key(h) for h in rows[0]]
    try:
        src, sid = headers.index("source_name"), headers.index("staff_id")
    except ValueError as exc:
        raise ValueError("Alias CSV needs columns source_name, staff_id and optionally quickhr_name") from exc
    qname = headers.index("quickhr_name") if "quickhr_name" in headers else None
    out = []
    for row in rows[1:]:
        cells = row + [""] * len(headers)
        if clean(cells[src]) and clean(cells[sid]):
            out.append(Alias(cells[src].strip(), clean(cells[sid]), clean(cells[qname]) if qname is not None else ""))
    return out


def aliases_to_csv(aliases: list[Alias]) -> bytes:
    buffer = io.StringIO()
    writer = csv.writer(buffer)
    writer.writerow(["source_name", "staff_id", "quickhr_name"])
    for alias in aliases:
        writer.writerow([alias.source_name, alias.staff_id, alias.quickhr_name])
    return buffer.getvalue().encode("utf-8")


# Employee Map IDs that mean "this person is not in QuickHR (yet)": their shifts are listed to do by hand and,
# unlike an unmatched name, they do not hold back other people's half shifts on the same date.
NOT_IN_QUICKHR_IDS = ("not in quickhr", "none", "new", "no id", "n/a", "na", "-")


def not_in_quickhr(staff_id: str) -> bool:
    return key(staff_id) in NOT_IN_QUICKHR_IDS


def validate_aliases(aliases: list[Alias], directory: Directory | None) -> tuple[dict[str, Alias], dict[str, str]]:
    """Return (usable aliases by name key, problems by name key)."""
    usable: dict[str, Alias] = {}
    problems: dict[str, str] = {}
    ids = directory.by_id() if directory and directory.employees else {}
    for alias in aliases:
        k = key(alias.source_name)
        if not k or not alias.staff_id:
            continue
        if k in usable and usable[k].staff_id != alias.staff_id:
            problems[k] = f"conflicting aliases: {usable.pop(k).staff_id} and {alias.staff_id}"
            continue
        if k in problems:
            continue
        name = alias.quickhr_name
        if not_in_quickhr(alias.staff_id):
            usable[k] = Alias(alias.source_name, alias.staff_id, "")
            continue
        if ids:
            employee = ids.get(alias.staff_id)
            if employee is None:
                problems[k] = f"alias ID {alias.staff_id} is not in the directory"
                continue
            if name and key(name) != key(employee.name):
                problems[k] = f"alias name '{name}' differs from directory name for {alias.staff_id}"
                continue
            name = employee.name
        # Without a name, the person is matched in QuickHR by staff ID alone and the
        # name QuickHR shows on that row is used for every later check.
        usable[k] = Alias(alias.source_name, alias.staff_id, name)
    return usable, problems


class Resolver:
    def __init__(self, directory: Directory | None, aliases: list[Alias], map_only: bool = False):
        """``map_only``: only names in the Employee Map are used; any other name is skipped (never guessed
        from the staff list) and, being known not to be a mapped person, holds back nobody else's shifts."""
        self.map_only = map_only
        self.directory = directory or Directory(source="none")
        self.aliases, self.alias_problems = validate_aliases(aliases, self.directory)
        self._by_name = self.directory.by_name()
        self._names = [e.name for e in self.directory.employees]

    def resolve(self, raw_name: str) -> Resolution:
        k = key(raw_name)
        if k in self.alias_problems:
            return Resolution("INVALID_ALIAS", reason=self.alias_problems[k])
        if k in self.aliases:
            alias = self.aliases[k]
            if not_in_quickhr(alias.staff_id):
                return Resolution("NOT_IN_QUICKHR", reason="marked as not in QuickHR in the Employee Map; add by hand "
                                                           "once they have a staff ID")
            if not alias.quickhr_name:
                return Resolution("ALIAS", alias.staff_id, clean(raw_name),
                                  "employee map (QuickHR name read from the row with this ID)", name_checked=False)
            return Resolution("ALIAS", alias.staff_id, alias.quickhr_name, "operator-reviewed alias")
        if self.map_only:
            return Resolution("NOT_MAPPED", reason="not in the Employee Map, so not used (add them to the map, "
                                                   "or add their shifts by hand)")
        hits = self._by_name.get(k, [])
        if len(hits) == 1:
            return Resolution("DIRECTORY", hits[0].staff_id, hits[0].name, "unique directory match")
        if len(hits) > 1:
            ids = ", ".join(e.staff_id for e in hits)
            return Resolution("AMBIGUOUS", reason=f"{len(hits)} directory entries share this name ({ids}); add an alias")
        suggestions = tuple(difflib.get_close_matches(clean(raw_name), self._names, n=3, cutoff=0.75))
        reason = "not in the directory" if self.directory.employees else "no employee directory loaded"
        return Resolution("UNRESOLVED", reason=reason, suggestions=suggestions)


_MAP_NAME = ("name", "source_name", "roster name", "name in roster", "staff name")
_MAP_ID = ("employee_id", "employee id", "staff_id", "staff id", "id", "quickhr id")
_MAP_QNAME = ("quickhr_name", "quickhr name", "full name", "display name")


def read_workbook_map(data: bytes) -> list[Alias]:
    """Aliases from an 'Employee Map' sheet in the roster workbook (name -> employee ID). Read-only."""
    import io as _io

    import openpyxl

    wb = openpyxl.load_workbook(_io.BytesIO(data), read_only=True, data_only=True)
    try:
        sheets = [n for n in wb.sheetnames if key(n) in ("employee map", "staff map", "employee mapping", "id map")]
        if len(sheets) != 1:
            return []
        rows = [r for r in wb[sheets[0]].iter_rows(values_only=True) if any(v not in (None, "") for v in r)]
    finally:
        wb.close()
    if not rows:
        return []
    headers = [str(h) if h is not None else "" for h in rows[0]]
    name_col, id_col, qname_col = _pick(headers, _MAP_NAME), _pick(headers, _MAP_ID), _pick(headers, _MAP_QNAME)
    if name_col is None or id_col is None:
        return []
    out = []
    for row in rows[1:]:
        def cell(i):
            if i is None or i >= len(row) or row[i] is None:
                return ""
            value = row[i]
            return str(int(value)) if isinstance(value, float) and value.is_integer() else clean(str(value))
        if cell(name_col) and cell(id_col):
            out.append(Alias(str(row[name_col]).strip(), cell(id_col), cell(qname_col)))
    return out


class PreviewResolver(Resolver):
    """For showing the roster before any QuickHR IDs exist. Never used for a run.

    Unmatched names get a placeholder ID starting with "?" so their shifts can be listed.
    """

    def resolve(self, raw_name: str) -> Resolution:
        resolution = super().resolve(raw_name)
        if resolution.status != "UNRESOLVED":
            return resolution
        return Resolution("DIRECTORY", "?" + key(raw_name), clean(raw_name), "preview only: no QuickHR ID yet")
