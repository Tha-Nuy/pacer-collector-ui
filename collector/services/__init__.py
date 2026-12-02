"""Public service API — live PACER backends."""
from . import live_impl
from .orchestrator import run_document_finding


def authenticate(pacer_login, pacer_password, otp="", courtlistener_token="", *, django_session=None):
    return live_impl.authenticate(
        pacer_login, pacer_password, otp, courtlistener_token, django_session=django_session,
    )


def pcl_search(criteria, *, django_session=None):
    return live_impl.pcl_search(criteria, django_session=django_session)


def courtlistener_lookup(court_id, docket, token, session=None, django_session=None):
    return live_impl.courtlistener_lookup(
        court_id, docket, token, session=session, django_session=django_session,
    )


def cmecf_scrape(court_id, docket, *, django_session=None, force=False):
    return live_impl.cmecf_scrape(court_id, docket, django_session=django_session, force=force)


def download_document(court_id, docket, entry_no, source, file_meta=None, *, django_session=None):
    return live_impl.download_document(
        court_id, docket, entry_no, source, file_meta,
        django_session=django_session,
    )


__all__ = [
    "authenticate",
    "pcl_search",
    "courtlistener_lookup",
    "cmecf_scrape",
    "download_document",
    "run_document_finding",
]
