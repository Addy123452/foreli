"""Deterministic contract cases and history checks. No access to production data."""
import sqlite3
import unittest
from datetime import datetime, timedelta

from backend.db import MIGRATIONS
from backend.engine import _build_predictions, refresh_predictions

NOW = datetime(2026, 10, 16, 12)


def stamp(hours):
    return (NOW + timedelta(hours=hours)).isoformat() if hours is not None else None


def task(i, due=None, minutes=None, start=None, done=None, age=24, **extra):
    return dict({
        "id": i, "title": f"task{i}", "priority": "medium", "estimated_minutes": minutes,
        "status": "todo" if done is None else "done", "created_at": stamp(-age),
        "updated_at": stamp(-age), "due_at": stamp(due), "scheduled_at": stamp(start),
        "completed_at": stamp(done),
    }, **extra)


def cases():
    # Each row checks one type and its exact set of affected task IDs.
    yield "overload", "one large job", [task(1, 10, 600)], [(1,)]
    yield "overload", "past deadlines", [task(1, -2, 300), task(2, -1, 300)], []
    yield "overload", "scheduled on separate days", [task(1, 80, 300, 1), task(2, 80, 300, 25)], []
    yield "overload", "threshold", [task(1, 7, 240), task(2, 10, 240)], [(1, 2)]
    yield "overload", "split at midnight", [task(1, None, 600, 7)], []
    yield "workload", "outside 168 hours", [task(i, 170, 800) for i in range(3)], []
    yield "workload", "two large jobs", [task(1, 80, 1200), task(2, 168, 1200)], [(1, 2)]
    yield "workload", "scheduled only", [task(i, None, 800, i * 24 + 1) for i in range(3)], [(0, 1, 2)]
    yield "workload", "below threshold", [task(i, 100, 799) for i in range(3)], []
    yield "workload", "clip at week end", [task(1, 60, 2200), task(2, None, 600, 167)], []
    yield "conflict", "across midnight", [task(1, 11.5, 60), task(2, 12.5, 120)], [(1, 2)]
    yield "conflict", "scheduled precedence", [task(1, 8, 60, 1), task(2, 8, 60, 3)], []
    yield "conflict", "all pairs", [task(i, 6, 60) for i in range(3)], [(0, 1), (0, 2), (1, 2)]
    yield "conflict", "touching endpoints", [task(1, 4, 60), task(2, 5, 60)], []
    yield "conflict", "scheduled only", [task(1, None, 60, 1), task(2, None, 60, 1.5)], [(1, 2)]
    yield "delay", "insufficient time", [task(1, 1, 90)], [(1,)]
    yield "delay", "exactly enough time", [task(1, 1, 60)], []
    yield "delay", "scheduled after due", [task(1, 2, 60, 3)], [(1,)]
    yield "delay", "recent edit", [task(1, priority="urgent", age=250, updated_at=stamp(-1))], []
    yield "delay", "planned next week", [task(1, start=80, age=250, priority="high")], []
    yield "delay", "overdue", [task(1, -1), task(2, -2, status="cancelled")], [(1,)]
    late = [task(i, -5, done=-2) for i in range(3)]
    yield "missed", "three late", late, [()]
    yield "missed", "future outcomes", [task(i, 1, done=2) for i in range(3)], []
    yield "missed", "too few events", late[:2], []
    yield "missed", "invalid timestamps", late + [task(i+5, -5, done=-1, completed_at="bad") for i in range(4)], [()]
    yield "missed", "on time", [task(i, -2, done=-3) for i in range(4)], []
    previous = [task(i, done=-200, age=800) for i in range(3)]
    yield "slowdown", "quiet week", previous, [()]
    yield "slowdown", "completed now", previous + [task(4, done=0), task(5, done=0)], []
    yield "slowdown", "one busy week", previous + [task(4, done=-700, age=800)], []
    yield "slowdown", "normal activity", previous + [task(4, done=-1), task(5, done=-5)], []
    yield "slowdown", "exact week boundary", [task(i, done=-168, age=200) for i in range(3)], [()]


def evaluate(build):
    totals = {}
    for kind, case, tasks, expected in cases():
        actual = sorted(tuple(p["related_task_ids"]) for p in build(tasks, NOW) if p["type"] == kind)
        result = totals.setdefault(kind, [0, 0])
        result[1] += 1
        result[0] += int(actual == expected)
        if actual != expected:
            print(f"{kind} / {case}: {actual} expected {expected}")
    return totals


class PredictionTests(unittest.TestCase):
    def test_contracts(self):
        for kind, case, tasks, expected in cases():
            with self.subTest(kind=kind, case=case):
                actual = sorted(tuple(p["related_task_ids"])
                                for p in _build_predictions(tasks, NOW) if p["type"] == kind)
                self.assertEqual(actual, expected)

    def test_history(self):
        from backend.deadlines import completions, deadline_summary
        history = [task(i, -10, done=-5) for i in range(3)]
        stats = deadline_summary(completions(history, NOW))
        self.assertEqual(stats["probability"], 0.8)
        self.assertEqual(stats["evaluated"], 0)
        self.assertIsNone(stats["accuracy"])
        history += [task(4, -1, done=-2), task(5, -4, done=-2)]
        stats = deadline_summary(completions(history, NOW))
        self.assertEqual(stats["evaluated"], 2)
        self.assertAlmostEqual(stats["brier"], 0.34)
        self.assertEqual(stats["baseline_brier"], 0.5)
        self.assertEqual(stats["accuracy"], 0.5)

    def test_expired_booking_still_requires_work(self):
        tasks = [task(1, due=8, start=-10, minutes=480)]
        signals = _build_predictions(tasks, NOW)
        self.assertIn("overload", [p["type"] for p in signals])

    def test_change_in_routine(self):
        from backend.deadlines import completions, deadline_summary
        # 60 late completions then 60 on time. Never use the current label
        # when deciding which past rate should predict that completion.
        history = [task(i, i - 121 + (-0.5 if i < 60 else 0.5), done=i - 121, age=200)
                   for i in range(120)]
        result = deadline_summary(completions(history, NOW))
        self.assertEqual(result["evaluated"], 117)
        self.assertEqual(result["method"], "recent")
        self.assertLess(result["brier"], result["baseline_brier"])
        self.assertGreater(result["accuracy"], result["baseline_accuracy"])
        self.assertLess(result["probability"], 0.1)

    def test_refresh_and_isolation(self):
        with sqlite3.connect(":memory:") as db:
            db.row_factory = sqlite3.Row
            for script in MIGRATIONS:
                db.executescript(script)
            for user in (1, 2):
                db.execute("""INSERT INTO tasks(title, created_at, updated_at, due_at, user_id)
                              VALUES ('A',?,?,?,?)""", (stamp(-5), stamp(-5), stamp(-1), user))
            db.commit()
            self.assertEqual(refresh_predictions(db, 1, now=NOW), (1, 0))
            db.execute("UPDATE predictions SET feedback='accurate', actual_outcome='kept'")
            db.execute("UPDATE tasks SET title='Edited',priority='high' WHERE user_id=1")
            self.assertEqual(refresh_predictions(db, 1, now=NOW), (0, 0))
            row = db.execute("SELECT * FROM predictions").fetchone()
            self.assertIn("Edited", row["title"])
            self.assertEqual(row["risk_level"], "high")
            self.assertEqual(row["feedback"], "accurate")
            self.assertEqual(refresh_predictions(db, 2, now=NOW), (1, 0))
            db.execute("UPDATE tasks SET status='done' WHERE user_id=1")
            self.assertEqual(refresh_predictions(db, 1, now=NOW), (0, 1))
            rows = db.execute("SELECT * FROM predictions ORDER BY user_id").fetchall()
            self.assertEqual([r["status"] for r in rows], ["resolved", "active"])
            self.assertEqual(rows[0]["actual_outcome"], "kept")
            with self.assertRaises(ValueError):
                refresh_predictions(db, None, now=NOW)


if __name__ == "__main__":
    unittest.main()
