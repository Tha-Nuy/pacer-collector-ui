import os
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
os.environ.setdefault("DJANGO_SETTINGS_MODULE", "config.settings")

import django

django.setup()

from collector.models import OpenedCase
from collector.graph import ensure_graph_hydrated, full_graph

cases = list(OpenedCase.objects.all())
print("opened_cases", len(cases))

t0 = time.perf_counter()
ensure_graph_hydrated(cases)
t1 = time.perf_counter()
print(f"ensure_graph_hydrated: {(t1 - t0) * 1000:.0f} ms")

t0 = time.perf_counter()
ensure_graph_hydrated(cases)
t1 = time.perf_counter()
print(f"ensure_graph_hydrated (2nd): {(t1 - t0) * 1000:.0f} ms")

t0 = time.perf_counter()
fg = full_graph()
t1 = time.perf_counter()
print(f"full_graph: {(t1 - t0) * 1000:.0f} ms nodes={len(fg['nodes'])} edges={len(fg['edges'])}")
