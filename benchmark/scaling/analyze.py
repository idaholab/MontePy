"""Fit scaling exponents to the results of ``driver.py`` and check them.

For each workload the script fits ``log(cost) = a * log(size) + b``. The
exponent ``a`` gives the class: about 0 is constant, about 1 is linear, about
2 is quadratic.

Two kinds of cost are fitted:

* Call counts from ``cProfile``, for every MontePy function. They are exact,
  so they have no interval. Every function is fitted, so a surprising call
  count shows up even if the workload's total time looks fine.
* Wall time, which is noisy, so its exponent gets a bootstrap 95% interval
  over the repetitions.

A workload expected to scale linearly fails the check when either
* a MontePy function's call count grows faster than ``size ** 1.2`` and
  reaches at least ``CALL_FLOOR`` calls, or
* the lower end of the time exponent's interval is above 1.5.

A workload whose expected class is ``known`` is reported with status
``known`` and does not fail the check. Use it for a superlinear cost that is
understood but not yet fixed. Set it back to ``linear`` once the fix lands.

The script exits with status 1 if any workload fails the check, or if a run
is missing.
"""

import argparse
import json
import math
import random
import statistics
import sys
from collections import defaultdict
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

import workloads  # noqa: E402

CALL_LIMIT = 1.2
CALL_FLOOR = 1000
TIME_LOWER_LIMIT = 1.5
BOOTSTRAP_SAMPLES = 2000
TOP_CALLS = 8


def fit_exponent(sizes: list[float], costs: list[float]) -> float:
    """Least-squares slope of ``log(cost)`` against ``log(size)``."""
    xs = [math.log(s) for s in sizes]
    ys = [math.log(c) for c in costs]
    mean_x = statistics.fmean(xs)
    mean_y = statistics.fmean(ys)
    sxx = sum((x - mean_x) ** 2 for x in xs)
    sxy = sum((x - mean_x) * (y - mean_y) for x, y in zip(xs, ys))
    return sxy / sxx


def classify(exponent: float) -> str:
    if exponent < 0.5:
        return "constant"
    if exponent < 1.2:
        return "linear"
    if exponent < 1.8:
        return "between"
    if exponent < 2.2:
        return "quadratic"
    return "worse"


def time_interval(sizes: list[float], reps: list[list[float]]) -> tuple[float, float]:
    """Bootstrap 95% interval for the time exponent, one repetition per size."""
    rng = random.Random(0)
    samples = []
    for _ in range(BOOTSTRAP_SAMPLES):
        costs = [rng.choice(times) for times in reps]
        samples.append(fit_exponent(sizes, costs))
    samples.sort()
    low = samples[int(0.025 * len(samples))]
    high = samples[int(0.975 * len(samples)) - 1]
    return low, high


def load(path: Path) -> dict:
    """Group records as ``{workload: {"time": {size: [...]}, "calls": {size: ...}}}``."""
    grouped = defaultdict(lambda: {"time": defaultdict(list), "calls": {}})
    for line in path.read_text().splitlines():
        if not line.strip():
            continue
        record = json.loads(line)
        entry = grouped[record["workload"]]
        if record["kind"] == "calls":
            entry["calls"][record["size"]] = record["calls"]
        else:
            entry["time"][record["size"]].append(record)
    return grouped


def _status(expected: str, failing: bool) -> str:
    """Status for one check: FAIL if gated, known if expected to fail, else ok."""
    if not failing:
        return "ok"
    return {"linear": "FAIL", "known": "known"}.get(expected, "ok")


def check_time(name, expected, by_size, sizes, problems) -> tuple:
    time_reps = [[r["seconds"] for r in by_size[s]] for s in sizes]
    medians = [statistics.median(times) for times in time_reps]
    exponent = fit_exponent(sizes, medians)
    low, high = time_interval(sizes, time_reps)
    status = _status(expected, low > TIME_LOWER_LIMIT)
    if status == "FAIL":
        problems.append(f"{name}: time grows like size^{low:.2f} or more")
    return (
        name,
        "seconds",
        f"{exponent:.2f}",
        classify(exponent),
        f"[{low:.2f}, {high:.2f}]",
        expected,
        status,
    )


def check_calls(name, expected, calls_by_size, sizes, problems) -> list[tuple]:
    keys = set()
    for size in sizes:
        keys |= set(calls_by_size[size])
    fitted = []
    for key in keys:
        costs = [max(calls_by_size[s].get(key, 0), 1) for s in sizes]
        exponent = fit_exponent(sizes, costs)
        fitted.append((exponent, costs[-1], key))
    fitted.sort(reverse=True)

    rows = []
    for exponent, largest, key in fitted[:TOP_CALLS]:
        status = _status(expected, exponent > CALL_LIMIT and largest >= CALL_FLOOR)
        rows.append(
            (
                name,
                key,
                f"{exponent:.2f}",
                classify(exponent),
                "exact",
                expected,
                status,
            )
        )
    bad = [
        (exponent, largest, key)
        for exponent, largest, key in fitted
        if exponent > CALL_LIMIT and largest >= CALL_FLOOR
    ]
    if bad and expected == "linear":
        exponent, largest, key = bad[0]
        problems.append(
            f"{name}: {len(bad)} MontePy functions grow faster than "
            f"size^{CALL_LIMIT}; worst is {key} at size^{exponent:.2f} "
            f"({largest} calls at size {sizes[-1]})"
        )
    return rows


def analyse(grouped: dict) -> tuple[list[str], list[str]]:
    rows = []
    problems = []
    for name, entry in sorted(grouped.items()):
        expected = workloads.WORKLOADS[name][2]
        sizes = sorted(entry["time"])
        if len(sizes) < 3:
            problems.append(f"{name}: needs at least 3 sizes, has {len(sizes)}")
            continue
        missing = [s for s in sizes if s not in entry["calls"]]
        if missing:
            problems.append(f"{name}: no call counts for sizes {missing}")
            continue
        rows.append(check_time(name, expected, entry["time"], sizes, problems))
        rows.extend(check_calls(name, expected, entry["calls"], sizes, problems))

    header = ("workload", "metric", "exponent", "class", "95% CI", "expected", "status")
    table = [header] + rows
    widths = [max(len(str(row[i])) for row in table) for i in range(len(header))]
    lines = [
        "  ".join(str(cell).ljust(w) for cell, w in zip(row, widths)) for row in table
    ]
    return lines, problems


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("results", type=Path, help="JSON lines file from driver.py")
    args = parser.parse_args(argv)
    lines, problems = analyse(load(args.results))
    print("\n".join(lines))
    if problems:
        print("\nProblems:", file=sys.stderr)
        for problem in problems:
            print(f"  {problem}", file=sys.stderr)
        return 1
    print("\nAll workloads scale as expected.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
