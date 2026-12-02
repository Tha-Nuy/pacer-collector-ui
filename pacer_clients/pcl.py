"""PCL (Case Locator) REST API client."""

from __future__ import annotations

import json
import logging
from typing import Any, Iterator

import requests

from pacer_clients.auth import PacerAuthClient
from pacer_clients.config import ClientConfig
from pacer_clients.courts import pcl_court_id_to_ecf
from pacer_clients.exceptions import PclApiError
from pacer_clients.models import PclCaseHit, PclSearchResult
from pacer_clients.receipts import parse_pcl_receipt
from pacer_clients.search_criteria import PclCaseSearchCriteria, PclSearchCriteria

logger = logging.getLogger(__name__)


class PclClient:
    """PCL party search (primary) and case search (narrow fallback)."""

    def __init__(self, auth: PacerAuthClient, config: ClientConfig) -> None:
        self.auth = auth
        self.config = config
        self._session = requests.Session()

    def _post(self, path: str, body: dict[str, Any], *, page: int = 0) -> dict[str, Any]:
        if not self.auth.token:
            self.auth.login()

        url = f"{self.config.pcl_base_url}{path}"
        if page:
            url = f"{url}?page={page}"

        response = self._session.post(
            url,
            headers=self.auth.auth_headers(),
            data=json.dumps(body),
            timeout=120,
        )
        self.auth.update_token_from_response(response)

        if response.status_code == 401:
            self.auth.login(force=True)
            response = self._session.post(
                url,
                headers=self.auth.auth_headers(),
                data=json.dumps(body),
                timeout=120,
            )
            self.auth.update_token_from_response(response)

        if response.status_code != 200:
            raise PclApiError(
                f"PCL request failed: HTTP {response.status_code} {response.text[:500]}"
            )

        return response.json()

    @staticmethod
    def _normalize_party_row(row: dict[str, Any]) -> PclCaseHit:
        court_case = row.get("courtCase") or {}
        pcl_court = court_case.get("courtId") or row.get("courtId")
        docket = court_case.get("caseNumberFull") or row.get("caseNumberFull")
        return PclCaseHit(
            court_id=pcl_court_id_to_ecf(pcl_court),
            docket_str=docket,
            title=court_case.get("caseTitle") or row.get("caseTitle"),
            nature_of_suit=court_case.get("natureOfSuit") or row.get("natureOfSuit"),
            case_type=court_case.get("caseType") or row.get("caseType"),
            jurisdiction_type=court_case.get("jurisdictionType")
            or row.get("jurisdictionType"),
            date_filed=court_case.get("dateFiled") or row.get("dateFiled"),
            date_closed=court_case.get("effectiveDateClosed")
            or row.get("effectiveDateClosed"),
            case_status=court_case.get("caseStatus") or row.get("caseStatus"),
            party_last_name=row.get("lastName"),
            party_first_name=row.get("firstName"),
            party_role=row.get("partyRole") or (row.get("role") if isinstance(row.get("role"), str) else None),
            pcl_court_id=pcl_court,
            pcl_case_id=court_case.get("caseId") or row.get("caseId"),
            case_link=court_case.get("caseLink") or row.get("caseLink"),
            raw=row,
        )

    @staticmethod
    def _normalize_case_row(row: dict[str, Any]) -> PclCaseHit:
        pcl_court = row.get("courtId")
        return PclCaseHit(
            court_id=pcl_court_id_to_ecf(pcl_court),
            docket_str=row.get("caseNumberFull"),
            title=row.get("caseTitle"),
            nature_of_suit=row.get("natureOfSuit"),
            case_type=row.get("caseType"),
            jurisdiction_type=row.get("jurisdictionType"),
            date_filed=row.get("dateFiled"),
            date_closed=row.get("effectiveDateClosed"),
            case_status=row.get("caseStatus"),
            party_last_name=None,
            party_first_name=None,
            party_role=None,
            pcl_court_id=pcl_court,
            pcl_case_id=row.get("caseId"),
            case_link=row.get("caseLink"),
            raw=row,
        )

    def find_parties(
        self, criteria: PclSearchCriteria, *, page: int = 0
    ) -> PclSearchResult:
        body = criteria.to_request_body()
        if not body.get("lastName") and not body.get("courtCase"):
            raise ValueError(
                "Party search requires at least lastName or courtCase filters."
            )

        payload = self._post("/parties/find", body, page=page)
        content = payload.get("content") or []
        hits = [self._normalize_party_row(row) for row in content]
        return PclSearchResult(
            hits=hits,
            receipt=parse_pcl_receipt(payload),
            page_info=payload.get("pageInfo") or {},
            page=page,
        )

    def iter_party_pages(
        self, criteria: PclSearchCriteria, *, max_pages: int | None = None
    ) -> Iterator[PclSearchResult]:
        page = 0
        pages_fetched = 0
        while True:
            result = self.find_parties(criteria, page=page)
            yield result
            pages_fetched += 1
            if result.has_more and (max_pages is None or pages_fetched < max_pages):
                page += 1
                continue
            break

    def find_cases(
        self, criteria: PclCaseSearchCriteria, *, page: int = 0
    ) -> PclSearchResult:
        """Narrow fallback when docket is known but court is not."""
        payload = self._post("/cases/find", criteria.to_request_body(), page=page)
        content = payload.get("content") or []
        hits = [self._normalize_case_row(row) for row in content]
        return PclSearchResult(
            hits=hits,
            receipt=parse_pcl_receipt(payload),
            page_info=payload.get("pageInfo") or {},
            page=page,
        )

    def find_cases_by_docket(
        self,
        docket_str: str,
        *,
        jurisdiction_type: str = "cv",
        page: int = 0,
    ) -> PclSearchResult:
        criteria = PclCaseSearchCriteria(
            case_number_full=docket_str,
            jurisdiction_type=jurisdiction_type,
        )
        return self.find_cases(criteria, page=page)
