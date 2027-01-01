"""Bridge server-recorded event times and the dashboard's floating wall times."""
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from .utils import parse_dt


def resolve_zone(name):
    if not name or len(name) > 100:
        return None
    try:
        return ZoneInfo(name)
    except (ValueError, ZoneInfoNotFoundError):
        return None


def local_time(instant, zone):
    if zone is None or instant is None:
        return instant
    return instant.astimezone(zone).replace(tzinfo=None)


def local_task(row, zone):
    task = dict(row)
    if zone:
        for key in ("created_at", "updated_at", "completed_at"):
            instant = parse_dt(task.get(key))
            if instant:
                task[key] = local_time(instant, zone).isoformat(timespec="seconds")
    return task
