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
from typing import Dict, List

from app.plugins.base import ResponderPlugin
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


def dispatch(decision: Dict) -> None:
    """Run every enabled responder plugin against a detection decision.

    Each plugin is isolated: one raising an exception is logged and
    does not stop the others from running.
    """
    for plugin in get_enabled_plugins():
        try:
            plugin.on_detection(decision)
        except Exception as exc:
            print(f"[plugins] {plugin.name} responder failed: {exc}")
