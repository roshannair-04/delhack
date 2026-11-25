"""
Time-dependent visitor authorization.

Face recognition answers "who is this?". This module answers the second
half of the question: "...and are they allowed to be here RIGHT NOW?"

A visitor pass is in exactly one of these states at any instant:

    VISITOR_VALID          valid_from <= now < valid_to, not checked out
    VISITOR_NOT_YET_VALID  now < valid_from
    VISITOR_EXPIRED        now >= valid_to
    VISITOR_CHECKED_OUT    checked out at the gate (wins over the clock)

Timezones: valid_from / valid_to are TIMESTAMP (no time zone) columns that
hold UTC wall-clock time (they are written with utc_now() below). They are
therefore compared against UTC in Python, never against Postgres NOW(),
which returns the *server's* local time (IST on the dev Mac) and would put
every check off by 5.5 hours.
"""

from datetime import datetime, timezone
from typing import Optional

VALID = "VISITOR_VALID"
NOT_YET_VALID = "VISITOR_NOT_YET_VALID"
EXPIRED = "VISITOR_EXPIRED"
CHECKED_OUT = "VISITOR_CHECKED_OUT"


def utc_now() -> datetime:
    """Current time as naive UTC -- the format stored in the visitor table."""
    return datetime.now(timezone.utc).replace(tzinfo=None)


def as_naive_utc(ts: Optional[datetime]) -> Optional[datetime]:
    """Normalise a DB timestamp to naive UTC (tolerates TIMESTAMPTZ too)."""
    if ts is None:
        return None
    if ts.tzinfo is not None:
        return ts.astimezone(timezone.utc).replace(tzinfo=None)
    return ts


def pass_state(valid_from, valid_to, checked_out, now: Optional[datetime] = None) -> str:
    now = now or utc_now()
    if checked_out:
        return CHECKED_OUT
    vf, vt = as_naive_utc(valid_from), as_naive_utc(valid_to)
    if vf is not None and now < vf:
        return NOT_YET_VALID
    if vt is not None and now >= vt:
        return EXPIRED
    return VALID


def iso_utc(ts: Optional[datetime]) -> Optional[str]:
    """ISO-8601 with an explicit Z, so browsers/phones convert to local time."""
    ts = as_naive_utc(ts)
    return ts.isoformat(timespec="seconds") + "Z" if ts else None


def local_clock(ts: Optional[datetime]) -> str:
    """Human time in the server's local timezone, e.g. '12:00 PM'."""
    ts = as_naive_utc(ts)
    if ts is None:
        return "?"
    return ts.replace(tzinfo=timezone.utc).astimezone().strftime("%I:%M %p").lstrip("0")


def describe(state: str, valid_from, valid_to) -> str:
    """One-line explanation shown on the camera overlay, dashboard, app and email."""
    if state == VALID:
        return f"Visitor pass valid until {local_clock(valid_to)}"
    if state == EXPIRED:
        return f"Visitor pass expired at {local_clock(valid_to)}"
    if state == NOT_YET_VALID:
        return f"Visitor pass not valid until {local_clock(valid_from)}"
    if state == CHECKED_OUT:
        return "Visitor already checked out"
    return ""
