"""Shared PACER runtime paths and session factories for test_ui."""
from __future__ import annotations

import os
import sys
from pathlib import Path

_ROOT = Path(__file__).resolve().parents[2]

if str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT))

DEFAULT_CASES_ROOT = _ROOT / "data" / "cases"
_ENV_LOADED = False


def ensure_env() -> None:
    global _ENV_LOADED
    if _ENV_LOADED:
        return
    from dotenv import load_dotenv

    env_file = _ROOT / ".env"
    if env_file.is_file():
        load_dotenv(env_file)
    _ENV_LOADED = True


def _resolve_path(raw: str) -> Path:
    path = Path(raw.strip()).expanduser()
    if not path.is_absolute():
        path = _ROOT / path
    return path


def cases_root(django_session=None) -> Path:
    """Root folder for per-case output (summary JSON, docket meta, download/)."""
    ensure_env()
    if django_session is not None:
        from collector.services.settings_store import get_settings

        custom = get_settings(django_session).get("cases_root", "").strip()
        if custom:
            return _resolve_path(custom)

    env_root = os.environ.get("PACER_CASES_ROOT", "").strip()
    if env_root:
        return _resolve_path(env_root)

    return DEFAULT_CASES_ROOT


def credentials_from_session(django_session) -> tuple[str, str, str | None, str | None]:
    auth = django_session.get("auth") or {}
    login = (auth.get("login_id") or "").strip()
    password = (django_session.get("pacer_password") or "").strip()
    client_code = (django_session.get("pacer_client_code") or "").strip() or None
    otp = (django_session.get("pacer_otp") or "").strip() or None
    if not login or not password:
        raise ValueError("PACER credentials not available. Sign in on the auth page.")
    return login, password, client_code, otp


def pacer_client_config(django_session):
    from pacer_clients.config import ClientConfig

    login, password, client_code, otp = credentials_from_session(django_session)
    return ClientConfig(
        username=login,
        password=password,
        client_code=client_code,
        otp_code=otp,
    )


def pacer_collector_config(django_session):
    from pacer_collector.config import PacerConfig

    login, password, client_code, _ = credentials_from_session(django_session)
    return PacerConfig(username=login, password=password, client_code=client_code)


def auth_client(django_session):
    from pacer_clients.auth import PacerAuthClient

    client = PacerAuthClient(pacer_client_config(django_session))
    token = (django_session.get("auth") or {}).get("pacer_token")
    if token:
        client._token = token
    return client


def juriscraper_session(django_session):
    from pacer_collector.auth import create_session

    return create_session(pacer_collector_config(django_session))


def pcl_client(django_session):
    from pacer_clients.pcl import PclClient

    return PclClient(auth_client(django_session), pacer_client_config(django_session))
