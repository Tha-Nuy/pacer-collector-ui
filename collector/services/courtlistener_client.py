"""CourtListener RECAP API client (copied from courtlistener_API, no tkinter)."""
import json
import logging
import re
import time
import urllib.error
import urllib.parse
import urllib.request

from .courtlistener_counters import get_counters

log = logging.getLogger(__name__)

API_BASE = "https://www.courtlistener.com/api/rest/v4"
STORAGE_BASE = "https://storage.courtlistener.com/"
RD_OMIT = "plain_text"

JPML_COURT_MAP = {
    "DC": "dcd", "DCD": "dcd",
    "GAN": "gand", "GAM": "gamd", "GAS": "gasd",
    "NYN": "nynd", "NYE": "nyed", "NYS": "nysd", "NYW": "nywd",
    "CAN": "cand", "CAE": "caed", "CAC": "cacd", "CAS": "casd",
    "TXN": "txnd", "TXE": "txed", "TXS": "txsd", "TXW": "txwd",
    "FLN": "flnd", "FLM": "flmd", "FLS": "flsd",
    "ILN": "ilnd", "ILC": "ilcd", "ILS": "ilsd",
    "PAE": "paed", "PAM": "pamd", "PAW": "pawd",
    "OHN": "ohnd", "OHS": "ohsd",
    "NJ": "njd", "MA": "mad", "MD": "mdd", "WA": "wawd",
    "LAE": "laed", "LAM": "lamd", "LAW": "lawd",
    "MIE": "mied", "MIW": "miwd",
    "MON": "mond", "MOE": "moed", "MOW": "mowd",
    "NCE": "nced", "NCM": "ncmd", "NCW": "ncwd",
    "TNE": "tned", "TNM": "tnmd", "TNW": "tnwd",
    "VAE": "vaed", "VAW": "vawd",
    "WVN": "wvnd", "WVS": "wvsd",
}


def jpml_code_to_courtlistener(code):
    if not code:
        return None
    c = code.strip().upper()
    if c in JPML_COURT_MAP:
        return JPML_COURT_MAP[c]
    m = re.match(r"^([A-Z]{2})([NESMWC])$", c)
    if m:
        return (m.group(1) + m.group(2) + "d").lower()
    if re.match(r"^[A-Z]{2}$", c):
        return (c + "d").lower()
    if re.match(r"^[A-Z]{3,4}D$", c) or c in ("DCD",):
        return c.lower()
    return None


def split_court_prefix(value):
    v = value.strip()
    if "/" in v:
        prefix, _, rest = v.partition("/")
        rest = rest.strip()
        cl_id = jpml_code_to_courtlistener(prefix)
        if cl_id and rest:
            return cl_id, rest, prefix.strip().upper()
    return None, v, None


def looks_like_docket(text):
    t = text.strip()
    if not t:
        return False
    if " v. " in t.lower() or " v " in f" {t.lower()} ":
        return False
    _, core, code = split_court_prefix(t)
    if code:
        t = core
    if " " in t:
        return False
    return bool(re.search(r"\d", t) and re.match(r"^[0-9][0-9A-Za-z:\-\.]+$", t))


def sanitize(name, fallback="case"):
    if not name:
        return fallback
    name = str(name).strip()
    name = re.sub(r'[<>:"/\\|?*\n\r\t]+', "_", name)
    name = re.sub(r"\s+", " ", name).strip(" .")
    return name[:120] or fallback


class RecapClient:
    def __init__(self, token, delay=1.0, counters=None):
        self.token = (token or "").strip()
        self.delay = delay
        self.counters = counters or get_counters()

    def _sleep(self, seconds):
        time.sleep(max(0.0, seconds))

    def _request(self, url, expect_json=True):
        self._sleep(self.delay)
        headers = {"User-Agent": "PacerCollector/1.0"}
        if self.token:
            headers["Authorization"] = "Token " + self.token
        req = urllib.request.Request(url, headers=headers)
        try:
            self.counters.add_query()
            with urllib.request.urlopen(req, timeout=90) as resp:
                raw = resp.read()
                if expect_json:
                    return resp.getcode(), json.loads(raw.decode("utf-8"))
                return resp.getcode(), raw
        except urllib.error.HTTPError as e:
            if e.code == 429:
                wait = 30
                retry = e.headers.get("Retry-After")
                if retry and retry.isdigit():
                    wait = int(retry)
                else:
                    try:
                        body = json.loads(e.read().decode("utf-8"))
                        wu = body.get("wait_until")
                        if wu:
                            log.warning("Rate limited until %s", wu)
                    except Exception:
                        pass
                log.warning("429 rate limited. Waiting %ss...", wait)
                self._sleep(wait)
                return self._request(url, expect_json=expect_json)
            if e.code == 401:
                log.error("401 Unauthorized — check API token")
            elif e.code == 403:
                log.error("403 Forbidden — account may lack RECAP API access")
            else:
                log.error("HTTP %s for %s", e.code, url)
            return e.code, None
        except Exception as e:
            log.error("Request error: %s", e)
            return None, None

    def find_dockets_by_number(self, docket_number, court=None):
        params = {"docket_number": docket_number}
        if court:
            params["court"] = court
        url = f"{API_BASE}/dockets/?" + urllib.parse.urlencode(params)
        _, data = self._request(url)
        return data.get("results", []) if data else []

    def find_dockets_by_name(self, case_name, court=None):
        q = re.sub(r'[\/:\[\]{}()~^"?*!]+', " ", case_name)
        q = re.sub(r"\s+", " ", q).strip()
        if not q:
            return []
        params = {"type": "r", "q": q}
        if court:
            params["court"] = court
        url = f"{API_BASE}/search/?" + urllib.parse.urlencode(params)
        _, data = self._request(url)
        if not data:
            return []
        dockets = []
        seen = set()
        for r in data.get("results", [])[:10]:
            did = r.get("docket_id")
            if not did or did in seen:
                continue
            seen.add(did)
            _, dk = self._request(f"{API_BASE}/dockets/{did}/")
            if dk:
                dockets.append(dk)
        return dockets

    def iter_recap_documents(self, docket_id):
        params = {
            "docket_entry__docket": docket_id,
            "omit": RD_OMIT,
            "order_by": "id",
        }
        url = f"{API_BASE}/recap-documents/?" + urllib.parse.urlencode(params)
        while url:
            _, data = self._request(url)
            if not data:
                return
            for rd in data.get("results", []):
                yield rd
            url = data.get("next")

    def iter_docket_entries(self, docket_id):
        """Cursor page /docket-entries/ (has date_filed + nested recap_documents)."""
        params = {"docket": docket_id, "order_by": "recap_sequence_number"}
        url = f"{API_BASE}/docket-entries/?" + urllib.parse.urlencode(params)
        while url:
            _, data = self._request(url)
            if not data:
                return
            for entry in data.get("results", []):
                yield entry
            url = data.get("next")

    def iter_parties_expanded(self, docket_id):
        """Page /parties/?filter_nested_results=True; follow attorney URLs."""
        cache = {}
        params = {"docket": docket_id, "filter_nested_results": "True"}
        url = f"{API_BASE}/parties/?" + urllib.parse.urlencode(params)
        while url:
            _, data = self._request(url)
            if not data:
                return
            for party in data.get("results", []):
                expanded = dict(party)
                expanded["attorneys"] = [
                    self._expand_attorney_linkage(item, cache)
                    for item in (party.get("attorneys") or [])
                ]
                yield expanded
            url = data.get("next")

    def _fetch_attorney(self, url, cache):
        if url in cache:
            return cache[url]
        _, data = self._request(url)
        obj = data if isinstance(data, dict) else {}
        cache[url] = obj
        return obj

    def _expand_attorney_linkage(self, item, cache):
        if isinstance(item, str) and item.startswith("http"):
            return {"attorney": self._fetch_attorney(item, cache), "role": ""}
        if not isinstance(item, dict):
            return {"attorney": {}, "role": ""}
        linkage = dict(item)
        attorney = linkage.get("attorney")
        if isinstance(attorney, str) and attorney.startswith("http"):
            linkage["attorney"] = self._fetch_attorney(attorney, cache)
        elif not isinstance(attorney, dict):
            linkage["attorney"] = {}
        return linkage

    def download_binary(self, filepath_local):
        url = STORAGE_BASE + filepath_local.lstrip("/")
        _, raw = self._request(url, expect_json=False)
        if raw:
            self.counters.add_download()
        return url, raw
