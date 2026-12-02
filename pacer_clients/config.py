"""Environment configuration for PACER Auth and PCL clients."""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

from dotenv import load_dotenv

_UI_ROOT = Path(__file__).resolve().parents[1]


@dataclass(frozen=True)
class ClientConfig:
    username: str
    password: str
    client_code: str | None = None
    otp_code: str | None = None
    pcl_env: str = "production"

    @property
    def auth_url(self) -> str:
        return "https://pacer.login.uscourts.gov/services/cso-auth"

    @property
    def logout_url(self) -> str:
        return "https://pacer.login.uscourts.gov/services/cso-logout"

    @property
    def pcl_base_url(self) -> str:
        if self.pcl_env == "qa":
            return "https://qa-pcl.uscourts.gov/pcl-public-api/rest"
        return "https://pcl.uscourts.gov/pcl-public-api/rest"


def load_config(env_path: Path | None = None) -> ClientConfig:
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
    otp_code = os.environ.get("PACER_OTP_CODE", "").strip() or None
    pcl_env = os.environ.get("PCL_ENV", "production").strip().lower()
    if pcl_env not in {"production", "qa"}:
        raise ValueError("PCL_ENV must be 'production' or 'qa'")

    return ClientConfig(
        username=username,
        password=password,
        client_code=client_code,
        otp_code=otp_code,
        pcl_env=pcl_env,
    )
