"""QuickHR secrets: st.secrets first, environment variables as a local fallback.

Missing credentials still allow the offline preview. Live writes need
QUICKHR_ALLOW_LIVE to be a real TOML boolean ``true``; the string "false" (or
"true") in TOML is rejected, never treated as enabled. Nothing here ever returns
or displays the password.
"""

from __future__ import annotations

import os
from collections.abc import Mapping
from dataclasses import dataclass, field

from .selectors import COMPANY_ID, SANDBOX_COMPANY_ID

KEYS = ("QUICKHR_EMAIL", "QUICKHR_PASSWORD", "QUICKHR_COMPANY_ID", "QUICKHR_ALLOW_LIVE")


@dataclass(frozen=True)
class QuickHRConfig:
    email: str = field(default="", repr=False)
    password: str = field(default="", repr=False)
    company_id: str = COMPANY_ID
    allow_live: bool = False
    problems: tuple[str, ...] = ()
    sources: tuple[tuple[str, str], ...] = ()

    @property
    def has_credentials(self) -> bool:
        return bool(self.email and self.password)

    def redacted(self) -> list[dict[str, str]]:
        source = dict(self.sources)
        return [
            {"Setting": "QUICKHR_EMAIL", "Status": "set" if self.email else "missing", "Source": source.get("QUICKHR_EMAIL", "—")},
            {"Setting": "QUICKHR_PASSWORD", "Status": "set" if self.password else "missing", "Source": source.get("QUICKHR_PASSWORD", "—")},
            {"Setting": "QUICKHR_COMPANY_ID", "Status": self.company_id, "Source": source.get("QUICKHR_COMPANY_ID", "default")},
            {"Setting": "QUICKHR_ALLOW_LIVE", "Status": "true (live writes possible)" if self.allow_live else "false",
             "Source": source.get("QUICKHR_ALLOW_LIVE", "default")},
        ]


def _secrets_mapping() -> Mapping:
    try:
        import streamlit as st

        return {k: st.secrets[k] for k in KEYS if k in st.secrets}
    except Exception:  # noqa: BLE001 - no secrets.toml is normal for offline use
        return {}


def load_config(secrets: Mapping | None = None, environ: Mapping[str, str] | None = None) -> QuickHRConfig:
    secrets = _secrets_mapping() if secrets is None else secrets
    environ = os.environ if environ is None else environ
    problems: list[str] = []
    sources: dict[str, str] = {}

    def text(name: str) -> str:
        if name in secrets:
            sources[name] = "secrets"
            value = secrets[name]
            if not isinstance(value, str):
                problems.append(f"{name} must be a string")
                return ""
            return value.strip()
        if environ.get(name, "").strip():
            sources[name] = "environment"
            return environ[name].strip()
        return ""

    email, password = text("QUICKHR_EMAIL"), text("QUICKHR_PASSWORD")
    if email.lower().startswith("replace") or password.lower().startswith("replace"):
        problems.append("Credentials still hold the example placeholder")
        email = password = ""
    company_id = text("QUICKHR_COMPANY_ID") or COMPANY_ID
    if company_id == SANDBOX_COMPANY_ID:
        problems.append("QUICKHR_COMPANY_ID points at the sandbox company; refusing")
        company_id = ""
    elif company_id != COMPANY_ID:
        problems.append(f"QUICKHR_COMPANY_ID {company_id!r} is not the supported company {COMPANY_ID}")
        company_id = ""

    allow_live = False
    if "QUICKHR_ALLOW_LIVE" in secrets:
        sources["QUICKHR_ALLOW_LIVE"] = "secrets"
        value = secrets["QUICKHR_ALLOW_LIVE"]
        if isinstance(value, bool):
            allow_live = value
        else:
            problems.append("QUICKHR_ALLOW_LIVE must be a TOML boolean (true/false without quotes); live writes stay off")
    elif "QUICKHR_ALLOW_LIVE" in environ:
        sources["QUICKHR_ALLOW_LIVE"] = "environment"
        value = environ["QUICKHR_ALLOW_LIVE"].strip()
        if value == "true":
            allow_live = True
        elif value != "false":
            problems.append("QUICKHR_ALLOW_LIVE environment value must be exactly true or false; live writes stay off")

    return QuickHRConfig(email, password, company_id, allow_live, tuple(problems), tuple(sources.items()))
