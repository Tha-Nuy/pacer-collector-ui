"""PACER Authentication API client."""

from __future__ import annotations

import json
import logging
from typing import Any

import requests

from pacer_clients.config import ClientConfig
from pacer_clients.exceptions import PacerAuthError
from pacer_clients.models import AuthToken

logger = logging.getLogger(__name__)


class PacerAuthClient:
    """Authenticate with PACER cso-auth and manage the nextGenCSO token."""

    def __init__(self, config: ClientConfig) -> None:
        self.config = config
        self._token: str | None = None
        self._session = requests.Session()
        self._session.headers.update({"User-Agent": "PACER_collector/0.1"})

    @property
    def token(self) -> str | None:
        return self._token

    def auth_headers(self, *, json_request: bool = True) -> dict[str, str]:
        if not self._token:
            raise PacerAuthError("Not authenticated. Call login() first.")
        headers = {
            "X-NEXT-GEN-CSO": self._token,
            "Accept": "application/json" if json_request else "*/*",
        }
        if json_request:
            headers["Content-Type"] = "application/json"
        return headers

    def login(self, *, force: bool = False, otp_code: str | None = None) -> AuthToken:
        if self._token and not force:
            return AuthToken(token=self._token, login_id=self.config.username, raw={})

        payload: dict[str, Any] = {
            "loginId": self.config.username,
            "password": self.config.password,
            "redactFlag": "1",
        }
        if self.config.client_code:
            payload["clientCode"] = self.config.client_code
        otp = otp_code or self.config.otp_code
        if otp:
            payload["otpCode"] = otp

        response = self._session.post(
            self.config.auth_url,
            headers={
                "Content-Type": "application/json",
                "Accept": "application/json",
            },
            data=json.dumps(payload),
            timeout=60,
        )
        if response.status_code != 200:
            raise PacerAuthError(
                f"PACER auth failed: HTTP {response.status_code} {response.reason}"
            )

        body = response.json()
        if body.get("loginResult") not in (None, "0", 0):
            raise PacerAuthError(
                body.get("errorDescription") or "PACER authentication failed"
            )

        token = body.get("nextGenCSO")
        if not token:
            raise PacerAuthError("PACER auth response missing nextGenCSO token")

        self._token = token
        logger.info("PACER authentication successful for %s", self.config.username)
        return AuthToken(token=token, login_id=self.config.username, raw=body)

    def logout(self) -> None:
        if not self._token:
            return
        try:
            self._session.post(
                self.config.logout_url,
                headers={
                    "Content-Type": "application/json",
                    "Accept": "application/json",
                },
                data=json.dumps({"nextGenCSO": self._token}),
                timeout=60,
            )
        finally:
            self._token = None

    def update_token_from_response(self, response: requests.Response) -> None:
        """Refresh token if PACER returns a new X-NEXT-GEN-CSO header."""
        new_token = response.headers.get("X-NEXT-GEN-CSO") or response.headers.get(
            "x-next-gen-cso"
        )
        if new_token:
            self._token = new_token

    def close(self) -> None:
        self.logout()
        self._session.close()
