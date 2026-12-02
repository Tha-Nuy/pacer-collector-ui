"""Load PACER credentials and runtime settings from environment."""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

from dotenv import load_dotenv

_UI_ROOT = Path(__file__).resolve().parents[1]


@dataclass(frozen=True)
class PacerConfig:
    username: str
    password: str
    client_code: str | None = None


def load_config(env_path: Path | None = None) -> PacerConfig:
    """Load PACER credentials from environment / test_ui/.env."""
    if env_path is not None:
        load_dotenv(env_path)
    else:
        load_dotenv(_UI_ROOT / ".env")

    username = os.environ.get("PACER_USERNAME", "").strip()
    password = os.environ.get("PACER_PASSWORD", "").strip()
    if not username or not password:
        raise ValueError(
            "PACER_USERNAME and PACER_PASSWORD must be set in the environment or test_ui/.env."
        )

    client_code = os.environ.get("PACER_CLIENT_CODE", "").strip() or None
    return PacerConfig(username=username, password=password, client_code=client_code)
