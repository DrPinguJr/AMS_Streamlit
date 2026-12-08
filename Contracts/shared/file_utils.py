from __future__ import annotations

import re
import zipfile
from io import BytesIO


def sanitize_filename(name: str, replacement: str = " ") -> str:
    """Sanitize a display name so it is safe as a single filename segment."""
    sanitized = re.sub(r'[<>:"/\\|?*\x00-\x1f]', replacement, str(name))
    sanitized = re.sub(r"\.\.+", replacement, sanitized)
    sanitized = re.sub(r"\s+", " ", sanitized)
    sanitized = sanitized.strip(" .")
    return sanitized or "Contractor"


def create_zip_from_bytes(files: list[tuple[str, bytes]]) -> bytes:
    """Create an in-memory ZIP after generated files have left temporary storage."""
    zip_buffer = BytesIO()
    with zipfile.ZipFile(zip_buffer, "w", compression=zipfile.ZIP_DEFLATED) as zip_file:
        for archive_name, content in files:
            zip_file.writestr(archive_name, content)
    return zip_buffer.getvalue()
