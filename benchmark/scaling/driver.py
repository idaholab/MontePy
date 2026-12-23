"""Run every scaling workload over a range of sizes and record the results.

Each run is a fresh process started by ``run_one.py``. Each size gets one
discarded warm-up run and then ``--reps`` timed runs. Runs have a wall-clock
timeout and a memory cap, so one runaway run cannot take the machine down.

Profiles
--------
``ci`` (default)
    Five model sizes and four geometry sizes. Quick enough for CI.
``local``
    A wider sweep for a developer machine, up to 100,000 cells and
    ``k = 320``. Expect this to take a long time.

Examples::

    python benchmark/scaling/driver.py
    python benchmark/scaling/driver.py --profile local --reps 5 \\
        --output results_local.jsonl
    python benchmark/scaling/analyze.py results_local.jsonl
"""

import argparse
import json
import os
import platform
import resource
import subprocess
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

import generate  # noqa: E402
import workloads  # noqa: E402

PROFILES = {
    "ci": {
        "model_sizes": [200, 400, 800, 1600, 3200],
        "geometry_sizes": [10, 20, 40, 80],
        "reps": 3,
    },
    "local": {
        "model_sizes": [1000, 3000, 10000, 30000, 100000],
        "geometry_sizes": [10, 20, 40, 80, 160, 320],
        "reps": 5,
    },
}

MEMORY_LIMIT_BYTES = 4 * 1024**3


def _limit_memory() -> None:
    resource.setrlimit(resource.RLIMIT_AS, (MEMORY_LIMIT_BYTES, MEMORY_LIMIT_BYTES))


def run_once(
    workload: str, size: int, model: Path | None, timeout: float, calls: bool = False
) -> dict:
    """Run one workload at one size in a fresh process and return its record.

    With ``calls`` the run is profiled and the record holds call counts.
    Otherwise it is timed with no profiler attached.
    """
    cmd = [sys.executable, str(HERE / "run_one.py")]
    if calls:
        cmd.append("--calls")
    cmd += [workload, str(size)]
    if model is not None:
        cmd.append(str(model))
    proc = subprocess.run(
        cmd,
        capture_output=True,
        text=True,
        timeout=timeout,
        preexec_fn=_limit_memory,
    )
    if proc.returncode != 0:
        raise RuntimeError(
            f"{workload} size {size} failed with exit code {proc.returncode}:\n"
            f"{proc.stderr.strip()[-2000:]}"
        )
    return json.loads(proc.stdout.strip().splitlines()[-1])


def environment() -> dict:
    """Describe the machine and code under test, for the output file."""
    import montepy

    try:
        sha = subprocess.run(
            ["git", "rev-parse", "--short", "HEAD"],
            capture_output=True,
            text=True,
            cwd=HERE,
            check=True,
        ).stdout.strip()
    except (OSError, subprocess.CalledProcessError):
        sha = None
    return {
        "python": platform.python_version(),
        "platform": platform.platform(),
        "cpus": os.cpu_count(),
        "montepy": montepy.__version__,
        "git": sha,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--profile", choices=PROFILES, default="ci")
    parser.add_argument("--reps", type=int, help="timed runs per size")
    parser.add_argument(
        "--workdir",
        type=Path,
        default=Path(tempfile.gettempdir()) / "montepy-scaling",
        help="where generated models are written",
    )
    parser.add_argument(
        "--output",
        type=Path,
        help="JSON lines file for the results (default: WORKDIR/results.jsonl)",
    )
    parser.add_argument(
        "--timeout", type=float, default=900, help="seconds allowed per run"
    )
    parser.add_argument(
        "--only",
        choices=sorted(workloads.WORKLOADS),
        action="append",
        help="run only this workload (repeat to pick several)",
    )
    args = parser.parse_args(argv)

    profile = PROFILES[args.profile]
    reps = args.reps or profile["reps"]
    output = args.output or args.workdir / "results.jsonl"
    manifest = generate.write_models(profile["model_sizes"], args.workdir)
    models = {entry["n_cells"]: Path(entry["path"]) for entry in manifest}
    env = environment()

    failures = []
    with output.open("w") as out:
        for name, (_, takes_model, _) in workloads.WORKLOADS.items():
            if args.only and name not in args.only:
                continue
            sizes = profile["model_sizes"] if takes_model else profile["geometry_sizes"]
            for size in sizes:
                model = models[size] if takes_model else None
                try:
                    run_once(name, size, model, args.timeout)  # warm-up, discarded
                    for rep in range(reps):
                        record = run_once(name, size, model, args.timeout)
                        record.update(rep=rep, profile=args.profile, **env)
                        out.write(json.dumps(record) + "\n")
                        out.flush()
                        print(
                            f"{name:10s} size={size:>7d} rep={rep} "
                            f"{record['seconds']:.4f}s",
                            flush=True,
                        )
                    # one profiled run: call counts are exact, so one is enough
                    record = run_once(name, size, model, args.timeout, calls=True)
                    record.update(profile=args.profile, **env)
                    out.write(json.dumps(record) + "\n")
                    out.flush()
                    print(
                        f"{name:10s} size={size:>7d} call counts "
                        f"({len(record['calls'])} MontePy functions)",
                        flush=True,
                    )
                except (RuntimeError, subprocess.TimeoutExpired) as exc:
                    failures.append(f"{name} size {size}: {exc}")
                    print(f"FAILED {failures[-1]}", file=sys.stderr, flush=True)

    print(f"results written to {output}")
    if failures:
        print(f"{len(failures)} run(s) failed", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
