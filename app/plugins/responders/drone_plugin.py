"""
Drone responder plugin -- STUB / FUTURE WORK.

This is the reserved slot for the Ryzo (Tello-class) security drone.
The intent: on a RED (unrecognized / threat) detection, have the drone
lift off and visually "tail" the subject -- track and follow using the
same bbox data the vision pipeline already produces (and ideally the
smoothed centroid from app.utils.tracker.CentroidTracker) -- until a
guard responds or the subject leaves the covered area.

Not implemented yet. `on_detection` is intentionally a no-op so this
plugin can sit in ENABLED_RESPONDER_PLUGINS harmlessly (or be left out
of the default list, as it is today -- see app/plugins/registry.py)
until the drone integration lands.

When implementing this:
  - Add the drone SDK/transport as a dependency in requirements.txt
    (e.g. djitellopy for Tello-class hardware, or Ryzo's own SDK).
  - Track connection/flight state as instance attributes (e.g.
    self._drone), not module-level globals -- keeps this testable and
    lets the registry own a single instance's lifecycle.
  - Only act when decision["status"] == "RED", mirroring the guard
    used by the email/push plugins.
  - Feed the detection's bbox -- and ideally the tracked centroid, for
    a smoother follow -- into whichever "point camera at" / follow API
    the drone SDK exposes.
  - Keep on_detection() fast and non-blocking (dispatch drone commands
    async or on a background thread): it currently runs inline in the
    /api/recognize request path, alongside the other responders.
  - Add a real teardown/disarm path and don't let a stuck drone
    connection block the rest of the responder pipeline.
"""

from app.plugins.base import ResponderPlugin


class DroneResponderPlugin(ResponderPlugin):
    """Future home of the Ryzo drone integration. Currently a no-op."""

    name = "drone"

    def on_detection(self, decision):
        # TODO(roshan): wire up the Ryzo drone here -- see module docstring.
        pass
