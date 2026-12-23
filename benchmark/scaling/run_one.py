"""Run one workload at one size in this process and print one JSON line.

The driver runs this in a fresh process for every repetition, so each timing
starts from the same state.

Two modes:

* default: time the workload with no profiler attached.
* ``--calls``: run the workload under ``cProfile`` and record how many times
  each MontePy function was called. The profiler slows the run down, so these
  numbers must not be used as timings. Call counts do not vary between runs.

Usage::

    python run_one.py [--calls] WORKLOAD SIZE [MODEL_PATH]

``SIZE`` is the cell count for model workloads and ``k`` for ``geometry``.
"""

import argparse
import cProfile
import json
import pstats
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

import montepy  # noqa: E402
import workloads  # noqa: E402

PACKAGE = Path(montepy.__file__).resolve().parent


def call_counts(func, args) -> dict:
    """Run ``func`` under cProfile and count calls to MontePy functions.

    Keys are ``path:line(name)`` relative to the package. Only functions in
    the package are kept, so the report stays readable.
    """
    profiler = cProfile.Profile()
    profiler.enable()
    func(*args)
    profiler.disable()
    counts = {}
    for (filename, line, name), stats in pstats.Stats(profiler).stats.items():
        path = Path(filename)
        if not path.is_relative_to(PACKAGE):
            continue
        key = f"{path.relative_to(PACKAGE)}:{line}({name})"
        counts[key] = stats[1]  # total calls, including recursive ones
    return counts


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--calls", action="store_true")
    parser.add_argument("workload", choices=sorted(workloads.WORKLOADS))
    parser.add_argument("size", type=int)
    parser.add_argument("model", nargs="?", type=Path)
    args = parser.parse_args(argv[1:])

    func, takes_model, _ = workloads.WORKLOADS[args.workload]
    if takes_model:
        if args.model is None:
            parser.error(f"{args.workload} needs a model path")
        call_args = (args.model, args.size)
    else:
        call_args = (args.size,)

    record = {"workload": args.workload, "size": args.size}
    if args.calls:
        record["kind"] = "calls"
        record["calls"] = call_counts(func, call_args)
    else:
        record["kind"] = "time"
        start = time.perf_counter()
        func(*call_args)
        record["seconds"] = time.perf_counter() - start
    print(json.dumps(record))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
