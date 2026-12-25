#!/usr/bin/env python
# Copyright 2026, Battelle Energy Alliance, LLC All Rights Reserved.
"""Report-only mutation testing, one module at a time.

Each module in ``tests/module_test_map.toml`` is mutated and tested against
only its dedicated test file, so the result says whether that file actually
checks the module. The work is done in a copy of the repository, so no
``mutants/`` folder is left in the checkout.

Usage::

    python tests/mutation_run.py list
    python tests/mutation_run.py run montepy/cells.py --out results/
    python tests/mutation_run.py summarize results/

``run`` always exits 0 unless the runner itself breaks: a low score is a
finding to read, not a failed build.
"""

import argparse
import json
import pathlib
import shutil
import subprocess
import sys
import tempfile
import time
import tomllib

ROOT = pathlib.Path(__file__).resolve().parent.parent
MAP = ROOT / "tests" / "module_test_map.toml"
STATUSES = ("killed", "survived", "timeout", "suspicious", "no tests", "not checked")
RUN_TIMEOUT_SECONDS = 60 * 60


def load_map():
    return tomllib.loads(MAP.read_text())["modules"]


def result_name(module):
    return module.replace("/", "__").removesuffix(".py") + ".json"


def parse_statuses(results_text):
    counts = {}
    for line in results_text.splitlines():
        if line.startswith("    ") and ": " in line:
            status = line.rsplit(": ", 1)[1].strip()
            counts[status] = counts.get(status, 0) + 1
    return counts


def run_one(module, out_dir):
    test = load_map()[module]
    out_dir = pathlib.Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    result = {
        "module": module,
        "test": test,
        "mutmut_exit": None,
        "seconds": None,
        "statuses": {},
        "note": "",
    }
    work = pathlib.Path(tempfile.mkdtemp(prefix="mutmut-"))
    try:
        repo = work / "repo"
        # Copy the tracked files only: this keeps untracked local files, and
        # the placeholders the sandbox creates, out of the copy.
        tracked = subprocess.run(
            ["git", "ls-files", "-z"],
            cwd=ROOT,
            capture_output=True,
            text=True,
            check=True,
        ).stdout.split("\0")
        for name in filter(None, tracked):
            src = ROOT / name
            if src.is_file():
                dst = repo / name
                dst.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(src, dst)
        pyproject = repo / "pyproject.toml"
        base = pyproject.read_text().split("\n[tool.mutmut]")[0]
        pyproject.write_text(
            base
            + "\n[tool.mutmut]\n"
            + f'source_paths = ["{module}"]\n'
            + f'pytest_add_cli_args_test_selection = ["{test}"]\n'
            + 'also_copy = ["montepy", "tests"]\n'
        )
        start = time.time()
        try:
            run = subprocess.run(
                [sys.executable, "-m", "mutmut", "run"],
                cwd=repo,
                capture_output=True,
                text=True,
                timeout=RUN_TIMEOUT_SECONDS,
            )
            result["mutmut_exit"] = run.returncode
            output = run.stdout + run.stderr
            if "Stopping early" in output:
                result["note"] = "no test reaches this module's code"
            if "FailedHealthCheck" in output:
                result["note"] = "hypothesis health check failed under mutmut"
            if "Failed to run clean test" in output:
                result["note"] = "dedicated test file fails on the unmutated code"
            listing = subprocess.run(
                [sys.executable, "-m", "mutmut", "results", "--all", "true"],
                cwd=repo,
                capture_output=True,
                text=True,
            ).stdout
            result["statuses"] = parse_statuses(listing)
        except subprocess.TimeoutExpired:
            result["note"] = f"timed out after {RUN_TIMEOUT_SECONDS} seconds"
        result["seconds"] = round(time.time() - start)
    finally:
        shutil.rmtree(work, ignore_errors=True)
    path = out_dir / result_name(module)
    path.write_text(json.dumps(result, indent=1) + "\n")
    print(json.dumps(result))
    return path


def summarize(results_dir):
    rows = [
        json.loads(p.read_text())
        for p in sorted(pathlib.Path(results_dir).glob("*.json"))
    ]
    totals = {status: 0 for status in STATUSES}
    lines = [
        "## Mutation testing (report only)",
        "",
        "Each module is mutated and tested against its dedicated test file only.",
        "",
        "| module | test file | score | killed | survived | timeout | no tests | not checked | note |",
        "|---|---|---|---|---|---|---|---|---|",
    ]
    for row in rows:
        st = row["statuses"]
        for status in STATUSES:
            totals[status] += st.get(status, 0)
        valid = sum(
            st.get(k, 0) for k in ("killed", "survived", "timeout", "suspicious")
        )
        killed = st.get("killed", 0) + st.get("timeout", 0)
        score = f"{100 * killed / valid:.0f}%" if valid else "not measured"
        lines.append(
            f"| {row['module']} | {row['test']} | {score} | {st.get('killed', 0)} | "
            f"{st.get('survived', 0)} | {st.get('timeout', 0)} | {st.get('no tests', 0)} | "
            f"{st.get('not checked', 0)} | {row['note']} |"
        )
    valid = sum(totals[k] for k in ("killed", "survived", "timeout", "suspicious"))
    overall = 100 * (totals["killed"] + totals["timeout"]) / valid if valid else 0.0
    lines += [
        "",
        f"Overall over checked mutants: {overall:.1f}% "
        f"({totals['killed'] + totals['timeout']} of {valid}). "
        f"Not checked: {totals['not checked']}. No tests: {totals['no tests']}.",
    ]
    return "\n".join(lines) + "\n"


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("list", help="print the mapped modules as a JSON list")
    run_p = sub.add_parser("run", help="mutate one module")
    run_p.add_argument("module")
    run_p.add_argument("--out", required=True)
    sum_p = sub.add_parser("summarize", help="print a markdown table of results")
    sum_p.add_argument("results_dir")
    args = parser.parse_args(argv)

    if args.command == "list":
        print(json.dumps(sorted(load_map())))
    elif args.command == "run":
        if args.module not in load_map():
            parser.error(f"{args.module} is not in {MAP.name}")
        run_one(args.module, args.out)
    else:
        print(summarize(args.results_dir), end="")
    return 0


if __name__ == "__main__":
    sys.exit(main())
