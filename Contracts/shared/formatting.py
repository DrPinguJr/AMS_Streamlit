"""How dates, times and numbers are written in AMS contracts."""

from __future__ import annotations

import datetime
from calendar import monthrange

_WORDS = {
    0: "zero", 1: "one", 2: "two", 3: "three", 4: "four", 5: "five", 6: "six", 7: "seven", 8: "eight",
    9: "nine", 10: "ten", 11: "eleven", 12: "twelve", 13: "thirteen", 14: "fourteen", 15: "fifteen",
    16: "sixteen", 17: "seventeen", 18: "eighteen", 19: "nineteen", 20: "twenty", 30: "thirty",
    40: "forty", 50: "fifty", 60: "sixty", 70: "seventy", 80: "eighty", 90: "ninety",
}


def end_of_month(value: datetime.date) -> datetime.date:
    """Return the final calendar day in the month containing ``value``."""
    return value.replace(day=monthrange(value.year, value.month)[1])


def format_contract_date(value: datetime.date) -> str:
    """Format date as e.g. '30 June 2026' or '1 July 2026' (no leading zeros)."""
    if not value:
        return ""
    return f"{value.day} {value.strftime('%B %Y')}"


def format_contract_time(value: datetime.time) -> str:
    """Format time as e.g. '2:00 p.m.' or '5:00 p.m.' matching legal document styles."""
    if not value:
        return ""
    hour = str(value.hour % 12 or 12)
    minute = value.strftime("%M")
    ampm = "a.m." if value.hour < 12 else "p.m."
    return f"{hour}:{minute} {ampm}"


def number_to_words(value: int) -> str:
    """14 -> 'fourteen', 3500 -> 'three thousand five hundred'."""
    if value in _WORDS:
        return _WORDS[value]
    if value < 100:
        tens, ones = divmod(value, 10)
        return f"{_WORDS[tens * 10]}-{_WORDS[ones]}"
    if value < 1000:
        hundreds, remainder = divmod(value, 100)
        if remainder:
            return f"{_WORDS[hundreds]} hundred and {number_to_words(remainder)}"
        return f"{_WORDS[hundreds]} hundred"
    if value < 1000000:
        thousands, remainder = divmod(value, 1000)
        if remainder:
            return f"{number_to_words(thousands)} thousand {number_to_words(remainder)}"
        return f"{number_to_words(thousands)} thousand"
    return str(value)


def money_to_words(value: float) -> str:
    """3500.0 -> 'Three Thousand Five Hundred' (whole dollars, title case)."""
    return number_to_words(int(round(float(value)))).title()
