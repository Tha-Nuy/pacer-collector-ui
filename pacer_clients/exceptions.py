"""PACER client exceptions."""


class PacerClientError(Exception):
    """Base error for PACER client operations."""


class PacerAuthError(PacerClientError):
    """Authentication or logout failed."""


class PclApiError(PacerClientError):
    """PCL API request failed."""
