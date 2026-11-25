"""
Client-side recognition state for the camera loops (camera_stream.py and
stream_server.py share this so the logic lives in one place).

What it does per tracked person (tracker object id):

  * 3-second gate -- a track is sent to the API at most once every
    INTERVAL seconds, and never while a request for it is still in flight.
    Every other frame reuses the last known state, so the overlay is
    continuous while recognition runs far less often than detection.
  * Non-blocking -- requests run on a small thread pool with keep-alive
    sessions, so the video loop never waits on the network.
  * State machine -- each track keeps a status (PENDING -> GREEN / YELLOW /
    RED). Re-checks can change it, which is how a visitor flips from
    YELLOW to RED the moment their pass expires or they check out.
  * Counters -- frames, face observations, API calls, calls avoided by the
    gate, and state changes, to quantify the above.
"""

import threading
import time
from concurrent.futures import ThreadPoolExecutor

import requests

DEFAULT_API_URL = "http://127.0.0.1:8000/api/recognize_embedding"

STATUS_COLORS = {  # BGR
    "GREEN": (0, 255, 0),
    "YELLOW": (0, 255, 255),
    "RED": (0, 0, 255),
    "PENDING": (160, 160, 160),
}

SHORT_REASON = {
    "VISITOR_VALID": "pass valid",
    "VISITOR_EXPIRED": "pass expired",
    "VISITOR_CHECKED_OUT": "checked out",
    "VISITOR_NOT_YET_VALID": "pass not yet valid",
}

PENDING = {"status": "PENDING", "identity": "Identifying...", "confidence": 0.0,
           "reason": None, "detail": ""}


class RecognitionClient:
    def __init__(self, api_url=DEFAULT_API_URL, interval=3.0, workers=2, timeout=2.0, verbose=True):
        self.api_url = api_url
        self.interval = interval
        self.timeout = timeout
        self.verbose = verbose
        self._executor = ThreadPoolExecutor(max_workers=workers)
        self._local = threading.local()
        self._lock = threading.Lock()
        self.states = {}       # object_id -> decision dict
        self.last_sent = {}    # object_id -> time of last request
        self.in_flight = set()
        self.stats = {"frames": 0, "observations": 0, "api_calls": 0,
                      "state_changes": 0, "errors": 0}
        self._started = time.time()

    # ---- per frame -------------------------------------------------------
    def new_frame(self, live_ids):
        """Call once per frame with the tracker's current object ids."""
        self.stats["frames"] += 1
        with self._lock:
            for stale in [k for k in self.last_sent if k not in live_ids]:
                self.last_sent.pop(stale, None)
                self.states.pop(stale, None)

    def observe(self, object_id, embedding):
        """A tracked face is visible this frame. Sends it for recognition
        only if the per-track gate allows; otherwise does nothing."""
        self.stats["observations"] += 1
        now = time.time()
        with self._lock:
            if object_id in self.in_flight:
                return
            if now - self.last_sent.get(object_id, float("-inf")) < self.interval:
                return
            self.last_sent[object_id] = now
            self.in_flight.add(object_id)
        self.stats["api_calls"] += 1
        self._executor.submit(self._recognize, object_id, embedding.tolist())

    def state(self, object_id):
        return self.states.get(object_id, PENDING)

    def label(self, object_id):
        s = self.state(object_id)
        text = f"ID {object_id} | {s['status']} | {s.get('identity') or 'Unknown'}"
        short = SHORT_REASON.get(s.get("reason"))
        if short:
            text += f" ({short})"
        return text

    # ---- worker ----------------------------------------------------------
    def _session(self):
        if not hasattr(self._local, "session"):
            self._local.session = requests.Session()
        return self._local.session

    def _recognize(self, object_id, embedding):
        try:
            res = self._session().post(self.api_url, json={"embedding": embedding}, timeout=self.timeout)
            if res.status_code == 200:
                self._apply(object_id, res.json())
            else:
                self.stats["errors"] += 1
        except Exception:
            self.stats["errors"] += 1
        finally:
            with self._lock:
                self.in_flight.discard(object_id)

    @staticmethod
    def _should_replace(current, new):
        """Decide whether a fresh API answer replaces a track's state.

        - First answer for a track: always.
        - Confident answer (> 0.5): always.
        - Same person, possibly new authorization state (e.g. Rahul's pass
          just expired, or he checked out): always -- this is what lets a
          visitor go YELLOW -> RED without leaving the frame.
        - Track currently unrecognised and now someone is recognised: yes.
        - Otherwise (a weak / unknown read of an already-identified
          person, e.g. a bad angle) keep the existing state -- avoids
          flicker and false RED alarms on screen.
        """
        if current is None:
            return True
        if new.get("confidence", 0) > 0.5:
            return True
        if new.get("identity") and new.get("identity") == current.get("identity"):
            return True
        if not current.get("identity") and new.get("identity"):
            return True
        return False

    def _apply(self, object_id, data):
        with self._lock:
            if object_id not in self.last_sent:
                return  # track was dropped while the request was in flight
            current = self.states.get(object_id)
            if not self._should_replace(current, data):
                return
            self.states[object_id] = data
        changed = current is not None and (current.get("status"), current.get("reason")) != (data.get("status"), data.get("reason"))
        if changed:
            self.stats["state_changes"] += 1
        if self.verbose:
            who = data.get("identity") or "Unknown"
            if changed:
                print(f"[state] ID {object_id} {who}: {current['status']} -> {data['status']}"
                      f" ({data.get('detail', '')})")
            elif current is None:
                print(f"[state] ID {object_id} {who}: {data['status']} ({data.get('detail', '')})")

    # ---- reporting -------------------------------------------------------
    def summary(self):
        s = self.stats
        obs, calls = s["observations"], s["api_calls"]
        avoided = (1 - calls / obs) * 100 if obs else 0.0
        return (f"{s['frames']} frames | {obs} face observations | {calls} recognition calls "
                f"({avoided:.0f}% avoided by {self.interval:g}s gate) | "
                f"{s['state_changes']} state changes | {s['errors']} errors")

    def shutdown(self):
        self._executor.shutdown(wait=False)


def draw_track(cv2, frame, bbox, client, object_id):
    """Draw one track's box + label on the frame."""
    x1, y1, x2, y2 = bbox
    s = client.state(object_id)
    color = STATUS_COLORS.get(s["status"], STATUS_COLORS["RED"])
    text = client.label(object_id)
    (tw, th), _ = cv2.getTextSize(text, cv2.FONT_HERSHEY_SIMPLEX, 0.5, 1)
    cv2.rectangle(frame, (x1, y1), (x2, y2), color, 2)
    cv2.rectangle(frame, (x1, max(0, y1 - th - 12)), (x1 + tw + 8, y1), color, -1)
    text_color = (0, 0, 0) if s["status"] in ("GREEN", "YELLOW", "PENDING") else (255, 255, 255)
    cv2.putText(frame, text, (x1 + 4, max(th + 2, y1 - 6)),
                cv2.FONT_HERSHEY_SIMPLEX, 0.5, text_color, 1, cv2.LINE_AA)
