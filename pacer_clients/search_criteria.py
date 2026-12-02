"""Build PCL party/case search request bodies."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from pacer_clients.courts import ecf_court_id_to_pcl


@dataclass
class CourtCaseCriteria:
    """Nested courtCase filters for party search."""

    jurisdiction_type: str | None = None
    case_type: list[str] = field(default_factory=list)
    nature_of_suit: list[str] = field(default_factory=list)
    case_title: str | None = None
    case_status: str | None = None
    court_ids: list[str] = field(default_factory=list)
    case_office: str | None = None
    date_filed_from: str | None = None
    date_filed_to: str | None = None
    date_closed_from: str | None = None
    date_closed_to: str | None = None
    date_reopened_from: str | None = None
    date_reopened_to: str | None = None

    def to_dict(self) -> dict[str, Any]:
        body: dict[str, Any] = {}
        if self.jurisdiction_type:
            body["jurisdictionType"] = self.jurisdiction_type
        if self.case_type:
            body["caseType"] = self.case_type
        if self.nature_of_suit:
            body["natureOfSuit"] = self.nature_of_suit
        if self.case_title:
            body["caseTitle"] = self.case_title
        if self.case_status:
            body["caseStatus"] = self.case_status
        if self.court_ids:
            body["courtId"] = self.court_ids
        if self.case_office:
            body["caseOffice"] = self.case_office
        if self.date_filed_from:
            body["dateFiledFrom"] = self.date_filed_from
        if self.date_filed_to:
            body["dateFiledTo"] = self.date_filed_to
        if self.date_closed_from:
            body["effectiveDateClosedFrom"] = self.date_closed_from
        if self.date_closed_to:
            body["effectiveDateClosedTo"] = self.date_closed_to
        if self.date_reopened_from:
            body["dateReopenedFrom"] = self.date_reopened_from
        if self.date_reopened_to:
            body["dateReopenedTo"] = self.date_reopened_to
        return body


@dataclass
class PclSearchCriteria:
    """Party search criteria for POST /parties/find."""

    last_name: str | None = None
    first_name: str | None = None
    middle_name: str | None = None
    exact_name_match: bool = False
    party_roles: list[str] = field(default_factory=list)
    jurisdiction_type: str | None = None
    court_ids: list[str] = field(default_factory=list)
    case_year_from: int | None = None
    case_year_to: int | None = None
    court_case: CourtCaseCriteria | None = None

    def with_ecf_courts(self, *ecf_court_ids: str) -> PclSearchCriteria:
        pcl_ids = [ecf_court_id_to_pcl(c) for c in ecf_court_ids]
        self.court_ids.extend(pcl_ids)
        if self.court_case and not self.court_case.court_ids:
            self.court_case.court_ids.extend(pcl_ids)
        return self

    def to_request_body(self) -> dict[str, Any]:
        body: dict[str, Any] = {}
        if self.last_name:
            body["lastName"] = self.last_name
        if self.first_name:
            body["firstName"] = self.first_name
        if self.middle_name:
            body["middleName"] = self.middle_name
        if self.exact_name_match:
            body["exactNameMatch"] = True
        if self.party_roles:
            body["role"] = self.party_roles
        if self.jurisdiction_type:
            body["jurisdictionType"] = self.jurisdiction_type
        if self.court_ids:
            body["courtId"] = self.court_ids
        if self.case_year_from is not None:
            body["caseYearFrom"] = self.case_year_from
        if self.case_year_to is not None:
            body["caseYearTo"] = self.case_year_to
        if self.court_case:
            nested = self.court_case.to_dict()
            if nested:
                body["courtCase"] = nested
        return body


@dataclass
class PclCaseSearchCriteria:
    """Case search (POST /cases/find, CourtCaseSearchDto).

    Used for docket lookups and for title / nature-of-suit / court / date
    searches where no party name is provided.
    """

    case_number_full: str | None = None
    jurisdiction_type: str | None = "cv"
    court_ids: list[str] = field(default_factory=list)
    case_title: str | None = None
    nature_of_suit: list[str] = field(default_factory=list)
    date_filed_from: str | None = None
    date_filed_to: str | None = None

    def to_request_body(self) -> dict[str, Any]:
        body: dict[str, Any] = {}
        if self.case_number_full:
            body["caseNumberFull"] = self.case_number_full
        if self.jurisdiction_type:
            body["jurisdictionType"] = self.jurisdiction_type
        if self.court_ids:
            body["courtId"] = self.court_ids
        if self.case_title:
            body["caseTitle"] = self.case_title
        if self.nature_of_suit:
            body["natureOfSuit"] = self.nature_of_suit
        if self.date_filed_from:
            body["dateFiledFrom"] = self.date_filed_from
        if self.date_filed_to:
            body["dateFiledTo"] = self.date_filed_to
        return body
