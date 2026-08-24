"""Realtime dashboard responder plugin.

Relays every detection decision to the Socket.IO realtime server (see
realtime/server.js), which pushes it to the dashboard and mobile app
as an `alert` event. This replaces the inline `requests.post` calls
that used to live in app/api/recognition.py.
"""

import os

import requests

from app.plugins.base import ResponderPlugin

REALTIME_ALERT_URL = os.getenv("REALTIME_ALERT_URL", "http://localhost:4000/alert")


class RealtimeResponderPlugin(ResponderPlugin):
    """Forwards every detection decision to the realtime socket server."""

    name = "realtime"

    def on_detection(self, decision):
        try:
            requests.post(REALTIME_ALERT_URL, json=decision, timeout=1)
        except Exception:
            # The realtime server is optional for API correctness --
            # a demo running without it should not break recognition.
            pass
