"""Local alert sound responder plugin.

Thin wrapper around app.utils.sound -- plays a system alert sound on
the machine running the API/camera loop. Useful for the demo/kiosk
setup; a no-op on platforms without `afplay`.
"""

from app.plugins.base import ResponderPlugin
from app.utils.sound import play_alert


class SoundResponderPlugin(ResponderPlugin):
    """Plays a local alert sound on RED (threat) detections."""

    name = "sound"
    cooldown_seconds = 5.0

    def on_detection(self, decision):
        play_alert(decision.get("status"))
