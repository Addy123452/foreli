"""Compare task rules with the original Foreli package using identical inputs."""
import importlib.util
import sys
from pathlib import Path

from .engine import _build_predictions
from .test_predictions import evaluate


def compare(root):
    package = Path(root) / "backend"
    spec = importlib.util.spec_from_file_location("original_foreli", package / "__init__.py")
    original = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = original
    spec.loader.exec_module(original)
    from original_foreli.engine import _build_predictions as original_build

    before = evaluate(original_build)
    after = evaluate(_build_predictions)
    print("Synthetic scenario checks (exact alert and task matches)")
    for kind, (passed, total) in after.items():
        print(f"{kind}: {before[kind][0]}/{total} -> {passed}/{total}")
    print("Passed:", sum(v[0] for v in before.values()), "->",
          sum(v[0] for v in after.values()), "of", sum(v[1] for v in after.values()))
    if any(passed != total for passed, total in after.values()):
        raise SystemExit("Regression detected")


if __name__ == "__main__":
    compare(sys.argv[1])
