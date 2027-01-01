"""Server timestamps use server-local ISO. Dashboard due and scheduled times
are wall times. The clocks module handles conversions at the planning boundary.
"""
from datetime import datetime


def now_iso() -> str:
    """Current local time as an ISO 8601 string with second precision."""
    return datetime.now().isoformat(timespec="seconds")


def parse_dt(value):
    """Parse a stored ISO string into a naive datetime, or ``None``."""
    if not value:
        return None
    try:
        dt = datetime.fromisoformat(value)
        return dt.astimezone().replace(tzinfo=None) if dt.tzinfo else dt
    except (TypeError, ValueError, OverflowError, OSError):
        return None


def normalize_dt(value):
    """Normalize an incoming datetime value to a naive ISO string with seconds.

    Accepts a naive or offset-aware ISO string; offset-aware values are
    converted to the machine's local time. Returns ``None`` for empty input.
    Raises ``ValueError`` for unparseable input.
    """
    if value is None:
        return None
    if isinstance(value, str):
        s = value.strip()
        if not s:
            return None
        dt = datetime.fromisoformat(s)
        if dt.tzinfo is not None:
            dt = dt.astimezone().replace(tzinfo=None)
        return dt.isoformat(timespec="seconds")
    raise ValueError("datetime must be an ISO 8601 string")
