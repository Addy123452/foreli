"""Walk-forward estimates for the next deadline-bearing completion.

Only completed events observed by the cutoff participate. Outcomes at the
same time are predicted before any of them become part of the history.
"""
from collections import deque
from itertools import groupby

from .utils import parse_dt

MIN_HISTORY = 3
RECENT = 30
MIN_EVALUATION = 20


def completions(tasks, now):
    """Return (completion time, task) pairs, ignoring impossible timestamps."""
    events = []
    for task in tasks:
        if task["status"] != "done":
            continue
        done = parse_dt(task.get("completed_at"))
        created = parse_dt(task.get("created_at"))
        if done is None or done > now or (created and done < created):
            continue
        events.append((done, task))
    return sorted(events, key=lambda event: event[0])


def deadline_summary(events):
    """Compare the cumulative rate to a smoothed recent rate on past outcomes.

    Choose the recent estimate only after it beats the cumulative baseline
    on previous forecasts. Score the selection policy itself out of sample.
    """
    outcomes = []
    for done, task in events:
        due = parse_dt(task.get("due_at"))
        if due is not None:
            outcomes.append((done, int(done > due)))

    recent = deque(maxlen=RECENT)
    n = late = tested = hits = base_hits = 0
    base_loss = recent_loss = selected_loss = 0.0

    def estimates():
        baseline = late / n if n else 0.5
        smoothed = (sum(recent) + 1) / (len(recent) + 2)
        use_recent = tested >= MIN_EVALUATION and recent_loss < base_loss
        # Shrink extreme rates on small histories, even before model selection.
        if tested < MIN_EVALUATION:
            return baseline, smoothed, smoothed, "smoothed"
        return (baseline, smoothed, smoothed, "recent") if use_recent else (
            baseline, smoothed, baseline, "cumulative"
        )

    for _, batch in groupby(outcomes, key=lambda item: item[0]):
        labels = [label for _, label in batch]
        if n >= MIN_HISTORY:
            base, short, selected, _ = estimates()
            for label in labels:
                tested += 1
                hits += int((selected >= 0.5) == label)
                base_hits += int((base >= 0.5) == label)
                base_loss += (base - label) ** 2
                recent_loss += (short - label) ** 2
                selected_loss += (selected - label) ** 2
        recent.extend(labels)
        late += sum(labels)
        n += len(labels)

    _, _, probability, method = estimates()
    return {
        "completed": n, "late": late,
        "probability": round(probability, 4) if n >= MIN_HISTORY else None,
        "method": method, "evaluated": tested,
        "accuracy": round(hits / tested, 4) if tested else None,
        "baseline_accuracy": round(base_hits / tested, 4) if tested else None,
        "brier": round(selected_loss / tested, 5) if tested else None,
        "baseline_brier": round(base_loss / tested, 5) if tested else None,
        "minimum_evaluation": MIN_EVALUATION,
    }
