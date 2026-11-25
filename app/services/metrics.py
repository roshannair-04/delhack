"""
Tiny in-process counters, exposed at GET /api/metrics.

Used to back the pipeline's claims with numbers: how many decisions were
made (by status and reason), and how many responder alerts were sent vs.
suppressed by the cooldowns. Resets when the API restarts.
"""

import threading
import time
from collections import Counter

_lock = threading.Lock()
_counters: Counter = Counter()
_started = time.time()


def incr(key: str, amount: int = 1) -> None:
    with _lock:
        _counters[key] += amount


def snapshot() -> dict:
    with _lock:
        data = dict(sorted(_counters.items()))
    return {"uptime_seconds": round(time.time() - _started), "counters": data}
