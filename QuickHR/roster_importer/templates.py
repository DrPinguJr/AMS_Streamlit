"""The exact QuickHR schedule-template allowlist.

Times come from this registry only, never from a dropdown label. Anything not
listed here (legacy Gbtb Special, training, CMFS/CMSS/NWNS, ...) is never used.
"""

from __future__ import annotations

from dataclasses import dataclass

from .text import key

PROJECT = "Pjt - Bokseng (gbtb)"


@dataclass(frozen=True)
class Template:
    code: str  # shorthand, e.g. NAS
    name: str  # template name as shown in QuickHR
    start: str  # HH:MM
    end: str  # HH:MM

    @property
    def full_code(self) -> str:
        return f"GBTB({self.code})"

    def default_label(self, project: str = PROJECT) -> str:
        return f"{project} - {self.name}"


TEMPLATES: dict[str, Template] = {
    t.code: t
    for t in (
        Template("NAS", "GBTB-NORMAL-AM", "10:00", "16:00"),
        Template("NPS", "GBTB-NORMAL-PM", "15:00", "21:00"),
        Template("NFS", "GBTB-NORMAL-FT", "10:00", "21:00"),
        # The NSAS label still says 3pm; the real end time is 15:30.
        Template("NSAS", "GBTB-NORMAL-( 9am to 3pm )", "09:00", "15:30"),
        Template("NSPS", "GBTB-NORMAL-( 2.30pm to 9pm )", "14:30", "21:00"),
        Template("NSFS", "GBTB-NORMAL-( 9am to 9pm )", "09:00", "21:00"),
        Template("MAS", "GBTB-MASCOT-AM", "10:00", "16:00"),
        Template("MPS", "GBTB-MASCOT-PM", "15:00", "21:00"),
        Template("MFS", "GBTB-MASCOT-FT", "10:00", "21:00"),
        Template("MSS", "GBTB-MASCOT-SPECIAL SHIFT", "09:00", "21:00"),
        Template("TLFS", "GBTB-TEAMLEAD-FT", "10:00", "21:00"),
        Template("FAS", "GBTB-FLOATER-AM", "10:00", "14:00"),
        Template("FPS", "GBTB-FLOATER-PM", "16:00", "20:00"),
    )
}

# Present in QuickHR but deliberately unmapped.
NOT_MAPPED = ("Gbtb Special", "GBTB training templates", "CMFS", "CMSS", "NWNS")


def label_for(code: str, overrides: dict[str, str] | None = None) -> str:
    """Dropdown label for a code: a reviewed override, else project + ' - ' + name."""
    if overrides and overrides.get(code, "").strip():
        return overrides[code].strip()
    return TEMPLATES[code].default_label()


def option_matches(option_text: str, label: str) -> bool:
    """Exact after casefold and whitespace normalisation only. Punctuation is kept."""
    return key(option_text) == key(label)


def pick_option(options: list[str], label: str) -> int:
    """Index of the single option equal to ``label``. Raises when missing or duplicated."""
    hits = [i for i, text in enumerate(options) if option_matches(text, label)]
    if not hits:
        raise LookupError(f"No dropdown option equals {label!r}")
    if len(hits) > 1:
        raise LookupError(f"{len(hits)} dropdown options equal {label!r}")
    return hits[0]
