"""Task alerts derived from scheduled work, deadlines and completion history."""
import hashlib
import json
from datetime import datetime, timedelta
from statistics import median

from .clocks import local_task, local_time
from .deadlines import completions, deadline_summary
from .utils import parse_dt

ACTIVE = ("todo", "in_progress")
DAILY_OVERLOAD_MEDIUM = 480
DAILY_OVERLOAD_HIGH = 720
WEEKLY_OVERLOAD_MEDIUM = 2400
WEEKLY_OVERLOAD_HIGH = 3600
MIN_SAMPLES_SLOWDOWN = 3


def _fp(*parts) -> str:
    """Stable fingerprint for a prediction so refreshes reconcile instead of duplicate."""
    raw = json.dumps(parts, sort_keys=True, default=str)
    return hashlib.sha1(raw.encode("utf-8")).hexdigest()


def _hours(mins: float) -> str:
    return f"{mins / 60:.1f} hours"


def _workload_and_conflicts(active, now):
    """Use explicit bookings when present. Otherwise infer a window ending at due."""
    daily = {}
    weekly = {}
    end_week = now + timedelta(days=7)
    windows = []
    for task in active:
        minutes = task.get("estimated_minutes")
        if not minutes:
            continue
        due = parse_dt(task.get("due_at"))
        start = parse_dt(task.get("scheduled_at"))
        duration = timedelta(minutes=minutes)
        if start and task["status"] == "todo" and start + duration <= now:
            # The booking has passed without a start. Keep its outstanding
            # estimate against a future deadline until it is rescheduled.
            start = None
        inferred = start is None
        if start is not None:
            end = start + duration
            start = max(start, now)
            if end <= start:
                continue
            # Split explicit bookings at midnight and clip the rolling week.
            cursor = start
            while cursor < end:
                next_day = datetime.combine(cursor.date() + timedelta(days=1), datetime.min.time())
                stop = min(next_day, end)
                daily.setdefault(cursor.date(), {})[task["id"]] = (stop - cursor).total_seconds() / 60
                cursor = stop
            if start < end_week:
                weekly[task["id"]] = (min(end_week, end) - start).total_seconds() / 60
        elif due and due > now:
            # An unscheduled estimate is deadline demand, not a known booking.
            daily.setdefault(due.date(), {})[task["id"]] = minutes
            if due <= end_week:
                weekly[task["id"]] = minutes
            start, end = max(now, due - duration), due
        else:
            continue
        windows.append((start, end, task, inferred))

    for day, demand in sorted(daily.items()):
        total = sum(demand.values())
        if total < DAILY_OVERLOAD_MEDIUM:
            continue
        ids = sorted(demand)
        key = day.isoformat()
        yield {
            "type": "overload", "title": f"Heavy day on {key}",
            "risk_level": "high" if total >= DAILY_OVERLOAD_HIGH else "medium",
            "probability": None,
            "explanation": f"{len(ids)} task(s) account for {_hours(total)} on {key}.",
            "factors": ["Scheduled time plus unscheduled work due that day",
                        f"Daily threshold {DAILY_OVERLOAD_MEDIUM // 60} hours"],
            "recommendation": "Move work to a lighter day or split the largest task.",
            "horizon": key, "related_task_ids": ids,
            "fingerprint": _fp("overload", key, ids),
        }

    total = sum(weekly.values())
    if total >= WEEKLY_OVERLOAD_MEDIUM:
        ids = sorted(weekly)
        yield {
            "type": "workload", "title": "Heavy workload over the next 7 days",
            "risk_level": "high" if total >= WEEKLY_OVERLOAD_HIGH else "medium",
            "probability": None,
            "explanation": f"{len(ids)} task(s) account for {_hours(total)} over the next 7 days.",
            "factors": ["Scheduled time plus unscheduled work due within 168 hours",
                        f"Weekly threshold {WEEKLY_OVERLOAD_MEDIUM // 60} hours"],
            "recommendation": "Reschedule or delegate lower-priority work.",
            "horizon": "next 7 days", "related_task_ids": ids,
            "fingerprint": _fp("workload", ids),
        }

    # All intersecting pairs, including windows spanning midnight. Touching
    # endpoints do not overlap. Compare the overlap to the shorter window.
    windows.sort(key=lambda w: (w[0], w[2]["id"]))
    for i, (start, end, a, inferred_a) in enumerate(windows):
        for j in range(i + 1, len(windows)):
            other_start, other_end, b, inferred_b = windows[j]
            if other_start >= end:
                break
            overlap = min(end, other_end) - other_start
            share = overlap / min(end - start, other_end - other_start)
            key = other_start.date().isoformat()
            ids = sorted([a["id"], b["id"]])
            inferred = inferred_a or inferred_b
            yield {
                "type": "conflict",
                "title": ("Possible conflict" if inferred else "Schedule conflict") + f" on {key}",
                "risk_level": "high" if share >= 0.5 else "medium",
                "probability": None,
                "explanation": (
                    f"'{a['title']}' and '{b['title']}' overlap by "
                    f"{overlap.total_seconds() / 60:.0f} minutes on {key}."
                ),
                "factors": [f"{share:.0%} of the shorter work window",
                            "Start inferred from a deadline" if inferred else "Both starts scheduled"],
                "recommendation": "Stagger the start times or change one deadline.",
                "horizon": key, "related_task_ids": ids,
                "fingerprint": _fp("conflict", key, ids),
            }


def _delays(active, now):
    for task in active:
        due = parse_dt(task.get("due_at"))
        start = parse_dt(task.get("scheduled_at"))
        updated = parse_dt(task.get("updated_at")) or parse_dt(task.get("created_at"))
        estimate = task.get("estimated_minutes")
        priority = task["priority"]
        important = priority in ("urgent", "high")
        risk = "medium"
        pending = task["status"] == "todo" or (start is not None and start > now)
        available = due - max(now, start or now) if due else None
        if due and due < now:
            elapsed = now - due
            risk = "high" if elapsed >= timedelta(days=2) or important else "medium"
            title = "is overdue"
            reason = f"Due {due:%Y-%m-%d %H:%M} and still open."
            identity = _fp("delay", task["id"])
        elif due and (
            (start and start >= due) or
            (estimate and pending and timedelta(minutes=estimate) > available)
        ):
            risk = "high" if important else "medium"
            title = "may miss its deadline"
            reason = f"The planned start or remaining time cannot fit the work due {due:%Y-%m-%d %H:%M}."
            identity = _fp("delay", "shortfall", task["id"])
        elif not due and important and updated and now - updated >= timedelta(days=7) and not (
            start and (start >= now or start + timedelta(minutes=estimate or 0) > now)
        ):
            title = "has no deadline"
            reason = "No deadline and no updates in at least a week."
            identity = _fp("delay", "nodeadline", task["id"])
        else:
            continue
        yield {
            "type": "delay", "title": f"'{task['title']}' {title}",
            "risk_level": risk, "probability": None, "explanation": reason,
            "factors": [f"Priority: {priority}", reason],
            "recommendation": "Review progress and set a realistic deadline.",
            "horizon": due.date().isoformat() if due else "this week",
            "related_task_ids": [task["id"]], "fingerprint": identity,
        }


def _patterns(events, now):
    summary = deadline_summary(events)
    probability = summary["probability"]
    if probability is not None and probability >= 0.5:
        yield {
            "type": "missed", "title": "Watch the next deadline",
            "risk_level": "high" if probability >= 0.7 else "medium",
            "probability": probability,
            "explanation": (
                f"{summary['late']} of {summary['completed']} completed tasks with deadlines "
                "finished late. The percentage estimates lateness for the next completion with a deadline."
            ),
            "factors": [f"History size: {summary['completed']}",
                        f"Estimate: {summary['method']}" + (" (last 30)" if summary["method"] == "recent" else "")],
            "recommendation": "Review recent late tasks before setting your next deadline.",
            "horizon": "next completion", "related_task_ids": [],
            "fingerprint": _fp("missed"),
        }

    week = timedelta(days=7)
    counts = [0] * 4
    for completed, _ in events:
        index = (now - completed) // week
        if 0 <= index < len(counts):
            counts[index] += 1
    # Ignore a one-off spike when four weeks of history are available.
    enough_history = bool(events and events[0][0] <= now - 4 * week)
    reference = median(counts[1:]) if enough_history else counts[1]
    label = "median of three previous weeks" if enough_history else "previous week"
    if reference >= MIN_SAMPLES_SLOWDOWN and counts[0] < reference * 0.5:
        yield {
            "type": "slowdown", "title": "Completion pace has dropped",
            "risk_level": "high" if counts[0] == 0 else "medium",
            "probability": None,
            "explanation": f"{counts[0]} completions in the last 7 days vs {reference} ({label}).",
            "factors": [f"Last seven days: {counts[0]}", f"Baseline: {reference} ({label})"],
            "recommendation": "Check for blocked tasks and reschedule non-essential work.",
            "horizon": "this week", "related_task_ids": [],
            "fingerprint": _fp("slowdown"),
        }


def _build_predictions(tasks, now):
    observed = [t for t in tasks if (parse_dt(t.get("created_at")) or now) <= now]
    active = [t for t in observed if t["status"] in ACTIVE]
    return [
        *_workload_and_conflicts(active, now),
        *_delays(active, now),
        *_patterns(completions(observed, now), now),
    ]


def refresh_predictions(db, user_id, *, now=None, zone=None):
    """Reconcile one user's alerts, preserving ratings and the original issue time."""
    if user_id is None:
        raise ValueError("A user is required to refresh predictions")
    if hasattr(db, "lock_predictions"):
        db.lock_predictions(user_id)
    elif not db.in_transaction:
        # Concurrent dashboard loads must not both insert the same new alert.
        db.execute("BEGIN IMMEDIATE")
    now = now or datetime.now()
    stamp = now.isoformat(timespec="seconds")
    now = local_time(now, zone)
    tasks = [local_task(row, zone) for row in db.execute(
        "SELECT * FROM tasks WHERE user_id = ? ORDER BY id", (user_id,)
    )]
    alerts = {p["fingerprint"]: p for p in _build_predictions(tasks, now)}
    existing = db.execute(
        """SELECT * FROM predictions WHERE user_id = ? AND status = 'active'
           ORDER BY (feedback IS NOT NULL) DESC, id""", (user_id,)
    ).fetchall()

    fields = ("type", "title", "risk_level", "probability", "explanation", "factors",
              "recommendation", "horizon", "related_task_ids")

    def values(alert):
        return tuple(json.dumps(alert[k]) if isinstance(alert[k], list) else alert[k]
                     for k in fields)

    resolved = 0
    for row in existing:
        alert = alerts.pop(row["fingerprint"], None)
        if alert is None:
            db.execute(
                """UPDATE predictions SET status = 'resolved', resolved_at = ?
                   WHERE id = ? AND user_id = ?""", (stamp, row["id"], user_id)
            )
            resolved += 1
        else:
            current = values(alert)
            if current != tuple(row[k] for k in fields):
                db.execute(
                    """UPDATE predictions SET type=?, title=?, risk_level=?, probability=?,
                       explanation=?, factors=?, recommendation=?, horizon=?, related_task_ids=?
                       WHERE id=? AND user_id=?""", (*current, row["id"], user_id)
                )

    for fp, alert in alerts.items():
        db.execute(
            """INSERT INTO predictions
               (type, title, risk_level, probability, explanation, factors, recommendation,
                horizon, related_task_ids, fingerprint, created_at, user_id)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (*values(alert), fp, stamp, user_id)
        )
    return len(alerts), resolved
