"""PACER session authentication — shared Auth API + Juriscraper CM/ECF transport."""

from __future__ import annotations

from juriscraper.pacer.http import PacerSession

from pacer_clients.auth import PacerAuthClient
from pacer_clients.config import ClientConfig
from pacer_collector.config import PacerConfig


def create_session(config: PacerConfig) -> PacerSession:
    """Create a Juriscraper session, preferring the shared PACER Auth API token."""
    session = PacerSession(
        username=config.username,
        password=config.password,
        client_code=config.client_code,
    )

    try:
        client_config = ClientConfig(
            username=config.username,
            password=config.password,
            client_code=config.client_code,
        )
        auth = PacerAuthClient(client_config)
        token = auth.login().token
        session.cookies.set("NextGenCSO", token, domain=".uscourts.gov", path="/")
        session.cookies.set("PacerSession", token, domain=".uscourts.gov", path="/")
    except Exception:
        # Fall back to Juriscraper's built-in login on first request
        pass

    return session
