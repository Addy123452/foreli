"""Reproducible sensitivity checks. These are simulations, never user data."""
import random
from datetime import datetime, timedelta
from statistics import mean

from .deadlines import deadline_summary


def simulate(seed, early, later):
    rng = random.Random(seed)
    history = []
    for i in range(120):
        done = datetime(2025, 1, 1) + timedelta(days=i)
        late = rng.random() < (early if i < 60 else later)
        deadline = done + timedelta(hours=-1 if late else 1)
        history.append((done, {"due_at": deadline.isoformat()}))
    return deadline_summary(history)


def main(first_seed=10000):
    # Balanced design: same two probabilities with and without a mid-series change.
    print("Synthetic deadline histories. 100 histories per setting. Lower Brier is better.")
    for early, later in [(0.2, 0.2), (0.8, 0.8), (0.2, 0.8), (0.8, 0.2)]:
        scores = [simulate(seed, early, later) for seed in range(first_seed, first_seed + 100)]
        def avg(metric):
            return mean(s[metric] for s in scores)
        print(f"Simulated {early:.0%} to {later:.0%} late: "
              f"accuracy {avg('baseline_accuracy'):.2%} -> {avg('accuracy'):.2%}, "
              f"Brier {avg('baseline_brier'):.5f} -> {avg('brier'):.5f}")


if __name__ == "__main__":
    main()
