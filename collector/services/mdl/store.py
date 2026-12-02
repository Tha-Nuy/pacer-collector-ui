"""Filesystem root for MDL artifacts. Never the collector case store."""
from __future__ import annotations

from pathlib import Path

from django.conf import settings


def store_root() -> Path:
    configured = getattr(settings, "MDL_STORE_ROOT", None)
    root = Path(configured) if configured else Path(settings.BASE_DIR) / "data" / "mdl"
    root.mkdir(parents=True, exist_ok=True)
    return root


def matter_dir(key: str) -> Path:
    folder = store_root() / (key or "mdl")
    folder.mkdir(parents=True, exist_ok=True)
    return folder


def member_dir(matter_key: str, court_id: str, docket: str) -> Path:
    slug = f"{court_id}_{(docket or '').replace(':', '_')}"
    folder = matter_dir(matter_key) / slug
    folder.mkdir(parents=True, exist_ok=True)
    return folder
