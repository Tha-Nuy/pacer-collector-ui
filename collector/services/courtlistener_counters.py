"""Rolling RECAP API query/download counters (copied from courtlistener_API, adapted for test_ui)."""
import json
import threading
import time
from pathlib import Path

MINUTE, HOUR, DAY = 60, 3600, 86400

_DATA_DIR = Path(__file__).resolve().parents[2] / "data"
COUNTER_PATH = _DATA_DIR / "counters.json"

_lock = threading.Lock()
_instance = None


class Counters:
    def __init__(self):
        self.lock = threading.Lock()
        self.queries = []
        self.downloads = []
        self.load()

    def load(self):
        try:
            with open(COUNTER_PATH, encoding="utf-8") as f:
                data = json.load(f)
            self.queries = list(data.get("queries", []))
            self.downloads = list(data.get("downloads", []))
        except Exception:
            self.queries, self.downloads = [], []
        self._prune()

    def save(self):
        _DATA_DIR.mkdir(parents=True, exist_ok=True)
        try:
            with open(COUNTER_PATH, "w", encoding="utf-8") as f:
                json.dump({"queries": self.queries, "downloads": self.downloads}, f)
        except Exception:
            pass

    def _prune(self):
        cutoff = time.time() - DAY
        self.queries = [t for t in self.queries if t >= cutoff]
        self.downloads = [t for t in self.downloads if t >= cutoff]

    def add_query(self):
        with self.lock:
            self.queries.append(time.time())
            self._prune()
            self.save()

    def add_download(self):
        with self.lock:
            self.downloads.append(time.time())
            self._prune()
            self.save()

    def snapshot(self):
        with self.lock:
            now = time.time()
            self._prune()

            def counts(lst):
                return (
                    sum(1 for t in lst if t >= now - MINUTE),
                    sum(1 for t in lst if t >= now - HOUR),
                    sum(1 for t in lst if t >= now - DAY),
                )

            return {
                "queries": counts(self.queries),
                "downloads": counts(self.downloads),
                "as_of": now,
            }


def get_counters():
    global _instance
    with _lock:
        if _instance is None:
            _instance = Counters()
        return _instance
