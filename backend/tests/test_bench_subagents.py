"""Self-check of the statistics helpers in scripts/bench_subagents.py (#46 P1-02)."""

import importlib.util
from pathlib import Path

_spec = importlib.util.spec_from_file_location(
    "_bench_subagents", Path(__file__).resolve().parents[2] / "scripts" / "bench_subagents.py"
)
bench = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(bench)


def test_median_and_p90() -> None:
    ten = [10.0, 1, 9, 2, 8, 3, 7, 4, 6, 5]
    assert bench.median(ten) == 5.5
    assert bench.p90(ten) == 9  # nearest rank: the 9th of 10
    assert bench.median([3.0, 1, 2]) == 2
    assert bench.p90([4.0]) == 4
