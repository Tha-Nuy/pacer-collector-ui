"""Map PCL courtId values to Juriscraper / CM/ECF court_id strings."""

from __future__ import annotations

_PCL_TO_ECF: dict[str, str] = {
    "ncedc": "nced",
    "nyedc": "nyed",
    "nysdc": "nysd",
    "gandc": "gand",
    "njdc": "njd",
    "cacd": "cacd",
    "candc": "cand",
    "ilndc": "ilnd",
    "dedc": "ded",
    "txndc": "txnd",
}


def pcl_court_id_to_ecf(pcl_court_id: str | None) -> str | None:
    """Convert PCL courtId (e.g. ncedc) to ECF court_id (e.g. nced)."""
    if not pcl_court_id:
        return None

    key = pcl_court_id.strip().lower()
    if key in _PCL_TO_ECF:
        return _PCL_TO_ECF[key]

    if key.endswith("dc") and len(key) > 2:
        return key[:-1]
    if key.endswith("bk") and len(key) > 2:
        return key[:-2] + "b"
    if key.endswith("c") and len(key) > 1:
        return key[:-1]

    return key


def ecf_court_id_to_pcl(ecf_court_id: str) -> str:
    """Convert ECF court_id to PCL civil district courtId when possible."""
    key = ecf_court_id.strip().lower()
    for pcl_id, ecf_id in _PCL_TO_ECF.items():
        if ecf_id == key:
            return pcl_id
    if key.endswith("b"):
        return f"{key[:-1]}bk"
    return f"{key}c"
