"""Output path helpers."""

from __future__ import annotations

import re
from pathlib import Path


def sanitize_docket(docket_str: str) -> str:
    """Turn a docket string into a filesystem-safe slug."""
    slug = docket_str.strip()
    slug = slug.replace(":", "_")
    slug = re.sub(r'[\\/<>|"?*]', "-", slug)
    slug = re.sub(r"\s+", "_", slug)
    return slug


def sanitize_label(text: str, *, max_len: int = 60) -> str:
    """Turn a docket entry label into a filesystem-safe slug."""
    slug = (text or "").strip()
    slug = re.sub(r'[\\/<>|"?*:]', "-", slug)
    slug = re.sub(r"\s+", "_", slug)
    slug = re.sub(r"_+", "_", slug).strip("_")
    return slug[:max_len] or "document"


def case_output_dir(output_root: Path, court_id: str, docket_str: str) -> Path:
    """Return the per-case output directory path."""
    folder_name = f"{court_id.lower()}_{sanitize_docket(docket_str)}"
    return output_root / folder_name
