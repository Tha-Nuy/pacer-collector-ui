"""Shared pacer_collector exception types."""

from __future__ import annotations


class CaseFetchCanceled(Exception):
    """Raised when a case fetch stops early because the caller requested cancel."""
