"""
Responder plugin registry.

Enable/disable plugins via the ENABLED_RESPONDER_PLUGINS environment
variable -- a comma-separated list of plugin names (see each plugin's
`name` attribute). Defaults to the channels that shipped in the
original hackathon build: email, push, sound, realtime. The `drone`
plugin (see responders/drone_plugin.py) is registered but left out of
the default list since it's currently a no-op stub -- add it once the
Ryzo integration is implemented:

    ENABLED_RESPONDER_PLUGINS=email,push,sound,realtime,drone

To add a new responder: drop a ResponderPlugin subclass into
app/plugins/responders/, register an instance in _AVAILABLE below, and
(optionally) add its name to DEFAULT_ENABLED.
"""

import os
import threading
import time
from functools import lru_cache
from typing import Dict, List

from app.plugins.base import ResponderPlugin
from app.services import metrics
from app.plugins.responders.drone_plugin import DroneResponderPlugin
from app.plugins.responders.email_plugin import EmailResponderPlugin
from app.plugins.responders.push_plugin import PushResponderPlugin
from app.plugins.responders.realtime_plugin import RealtimeResponderPlugin
from app.plugins.responders.sound_plugin import SoundResponderPlugin

_AVAILABLE: Dict[str, ResponderPlugin] = {
    "email": EmailResponderPlugin(),
    "push": PushResponderPlugin(),
    "sound": SoundResponderPlugin(),
    "realtime": RealtimeResponderPlugin(),
    "drone": DroneResponderPlugin(),  # stub -- see drone_plugin.py
}

DEFAULT_ENABLED = "email,push,sound,realtime"


def _enabled_names() -> List[str]:
    raw = os.getenv("ENABLED_RESPONDER_PLUGINS", DEFAULT_ENABLED)
    return [name.strip() for name in raw.split(",") if name.strip()]


@lru_cache(maxsize=1)
def get_enabled_plugins() -> List[ResponderPlugin]:
    """Resolve ENABLED_RESPONDER_PLUGINS into plugin instances, in order."""
    plugins = []
    for name in _enabled_names():
        plugin = _AVAILABLE.get(name)
        if plugin is None:
            print(f"[plugins] Unknown responder plugin '{name}' in ENABLED_RESPONDER_PLUGINS, skipping.")
            continue
        plugins.append(plugin)
    return plugins


_last_red_alert: Dict[tuple, float] = {}
_cooldown_lock = threading.Lock()


def _in_cooldown(plugin: ResponderPlugin, decision: Dict) -> bool:
    """True if this plugin already fired this RED alert within its cooldown.

    The cooldown is keyed per plugin, per reason and per person, so an
    "expired visitor: Rahul" alert is never swallowed just because an
    "unknown person" alert went out a few seconds earlier. (All unknown
    faces share one key -- there is no identity to tell them apart.)
    """
    if plugin.cooldown_seconds <= 0 or decision.get("status") != "RED":
        return False
    key = (plugin.name, decision.get("reason"), decision.get("identity"))
    now = time.monotonic()
    with _cooldown_lock:
        last = _last_red_alert.get(key)
        if last is not None and now - last < plugin.cooldown_seconds:
            return True
        _last_red_alert[key] = now
        return False


def dispatch(decision: Dict) -> None:
    """Run every enabled responder plugin against a detection decision.

    Each plugin is isolated: one raising an exception is logged and
    does not stop the others from running. Plugins with a
    `cooldown_seconds` are rate-limited for RED alerts.
    """
    for plugin in get_enabled_plugins():
        if _in_cooldown(plugin, decision):
            metrics.incr(f"responder_suppressed.{plugin.name}")
            continue
        if decision.get("status") == "RED":
            metrics.incr(f"responder_red_sent.{plugin.name}")
        try:
            plugin.on_detection(decision)
        except Exception as exc:
            print(f"[plugins] {plugin.name} responder failed: {exc}")
