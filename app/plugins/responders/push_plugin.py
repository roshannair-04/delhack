"""Mobile push responder plugin.

Thin wrapper around the existing app.services.mobile_alert_service
implementation -- device tokens are registered via
POST /api/alerts/register-token (see app/api/alerts.py).
"""

from app.plugins.base import ResponderPlugin
from app.services.mobile_alert_service import send_push_notification


class PushResponderPlugin(ResponderPlugin):
    """Sends an Expo push notification to registered guard devices on RED."""

    name = "push"

    def on_detection(self, decision):
        send_push_notification(
            decision.get("status"),
            decision.get("identity"),
            decision.get("confidence", 0.0),
        )
