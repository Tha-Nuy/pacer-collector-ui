"""Common civil Nature of Suit (NOS) codes for PCL party search."""

from __future__ import annotations

# Appendix C highlights — extend as needed
NOS_SECURITIES_CLASS_ACTION = "850"
NOS_PATENT = "830"
NOS_ANTITRUST = "410"
NOS_CONTRACT = "190"
NOS_OTHER_CIVIL_RIGHTS = "440"

NOS_LABELS: dict[str, str] = {
    "850": "Securities/Commodities/Exchange",
    "830": "Patent",
    "410": "Antitrust",
    "190": "Contract",
    "440": "Other Civil Rights",
    "890": "Other Statutory Actions",
}
