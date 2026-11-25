"""
Base interface for UWSD responder plugins.

A responder plugin reacts to a classified detection (GREEN/YELLOW/RED)
produced by app.services.decision_engine.classify_face. Plugins are
independent, side-effecting handlers -- email, push notifications, the
realtime socket relay, the alert sound, and (eventually) the security
drone all implement this same interface, so new response channels can
be added without touching the recognition endpoints.
"""

from abc import ABC, abstractmethod
from typing import Any, Dict


class ResponderPlugin(ABC):
    """A plugin that reacts to a detection decision.

    Implementations should treat `on_detection` as fire-and-forget and
    catch their own exceptions internally where practical -- the
    registry also guards each call so one failing plugin never blocks
    the others, but that guard is a backstop, not a substitute for
    handling expected failures (e.g. a network timeout) locally.
    """

    #: Short, stable identifier used in ENABLED_RESPONDER_PLUGINS and logs.
    name: str = "unnamed"

    #: Minimum seconds between two RED alerts from this plugin (0 = no limit).
    #: Enforced by the registry so an unknown person standing in frame
    #: doesn't trigger an email/push/sound every 3 seconds.
    cooldown_seconds: float = 0.0

    @abstractmethod
    def on_detection(self, decision: Dict[str, Any]) -> None:
        """Handle a classified detection.

        `decision` is the dict produced by classify_face(), shaped like:
            {"status": "RED", "identity": None, "confidence": 0.0, "bbox": [...]}
        `status` is one of "GREEN" (known user), "YELLOW" (visitor), or
        "RED" (unrecognized / threat).
        """
        raise NotImplementedError
