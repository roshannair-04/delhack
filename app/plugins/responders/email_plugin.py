"""Email responder plugin.

Thin wrapper around the existing app.services.email_service
implementation -- see that module for SMTP configuration
(.env: SMTP_EMAIL, SMTP_PASSWORD).
"""

import os

from app.plugins.base import ResponderPlugin
from app.services.email_service import send_email_alert


class EmailResponderPlugin(ResponderPlugin):
    """Sends an email alert on RED (threat) detections via Gmail SMTP."""

    name = "email"
    cooldown_seconds = float(os.getenv("RED_ALERT_COOLDOWN_SECONDS", "60"))

    def on_detection(self, decision):
        send_email_alert(
            decision.get("status"),
            decision.get("identity"),
            decision.get("confidence", 0.0),
            decision.get("detail"),
            category=decision.get("category"),
        )
