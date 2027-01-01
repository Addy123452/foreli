"""Prospective validation. Record the user's prior rate before a task is done."""
from .clocks import local_task, local_time
from .deadlines import completions, deadline_summary, MIN_EVALUATION
from .utils import parse_dt


def track_task(db, task, zone):
    """Keep the first completed outcome. Replace only pending forecasts on date changes."""
    due = parse_dt(task["due_at"])
    if not due or task["status"] == "cancelled":
        db.execute("DELETE FROM deadline_forecasts WHERE task_id=? AND outcome IS NULL", (task["id"],))
        return
    saved = db.execute("SELECT * FROM deadline_forecasts WHERE task_id=?", (task["id"],)).fetchone()
    if saved and saved["outcome"] is not None:
        return
    if saved and saved["due_local"] == task["due_at"]:
        if task["status"] == "done" and task["completed_at"]:
            late = parse_dt(task["completed_at"]) > parse_dt(saved["due_server"])
            db.execute("UPDATE deadline_forecasts SET outcome=? WHERE task_id=? AND outcome IS NULL",
                       (int(late), task["id"]))
        return
    if saved:
        db.execute("DELETE FROM deadline_forecasts WHERE task_id=? AND outcome IS NULL", (task["id"],))
    now = parse_dt(task["updated_at"])
    if task["status"] == "done" or due <= local_time(now, zone):
        return
    # Convert the deadline once. Travelling later must not move the scoring cutoff.
    cutoff = due.replace(tzinfo=zone).astimezone().replace(tzinfo=None) if zone else due
    if cutoff <= now:
        return
    history = (local_task(row, zone) for row in db.execute(
        """SELECT status, created_at, completed_at, due_at FROM tasks
           WHERE user_id=? AND status='done' AND due_at IS NOT NULL ORDER BY id""",
        (task["user_id"],),
    ))
    estimate = deadline_summary(completions(history, local_time(now, zone)))
    if estimate["probability"] is None:
        return
    db.execute(
        """INSERT INTO deadline_forecasts
           (task_id, due_local, due_server, issued_at, probability, baseline)
           VALUES (?, ?, ?, ?, ?, ?) ON CONFLICT(task_id) DO NOTHING""",
        (task["id"], task["due_at"], cutoff.isoformat(timespec="seconds"), task["updated_at"],
         estimate["probability"], estimate["late"] / estimate["completed"]),
    )


def scorecard(db, user_id):
    rows = db.execute(
        """SELECT f.probability, f.baseline, f.outcome FROM deadline_forecasts f
           JOIN tasks t ON t.id = f.task_id WHERE t.user_id = ?""", (user_id,),
    )
    pending = tested = hits = 0
    loss = baseline = 0.0
    for row in rows:
        outcome = row["outcome"]
        if outcome is None:
            pending += 1
            continue
        tested += 1
        hits += int((row["probability"] >= 0.5) == outcome)
        loss += (row["probability"] - outcome) ** 2
        baseline += (row["baseline"] - outcome) ** 2
    ready = tested >= MIN_EVALUATION
    return {
        "pending": pending, "evaluated": tested, "minimum_evaluation": MIN_EVALUATION,
        "accuracy": round(hits / tested, 4) if ready else None,
        "brier": round(loss / tested, 5) if ready else None,
        "baseline_brier": round(baseline / tested, 5) if ready else None,
    }
