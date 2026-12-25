# Copyright 2026, Battelle Energy Alliance, LLC All Rights Reserved.
"""Report each module's isolated coverage: its coverage from its dedicated test file only.

Usage (from the repository root)::

    python tests/module_coverage.py [--threshold 90]

Each dedicated test file is run once under coverage, and every module mapped to
that file is reported from that run. Modules missing from the mapping, and mapped
files that do not exist, are reported as errors.
"""

import argparse
import glob
import json
import os
import subprocess
import sys
import tempfile
import tomllib
from collections import defaultdict

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
MAP_FILE = os.path.join(ROOT, "tests", "module_test_map.toml")


def load_map():
    with open(MAP_FILE, "rb") as f:
        return tomllib.load(f)["modules"]


def unmapped_modules(mapping):
    found = set()
    for path in glob.glob(os.path.join(ROOT, "montepy", "**", "*.py"), recursive=True):
        rel = os.path.relpath(path, ROOT).replace(os.sep, "/")
        if rel.endswith("__init__.py") or rel.endswith("_version.py"):
            continue
        if "/input_parser/" in rel and "parser" in os.path.basename(rel):
            continue
        found.add(rel)
    return sorted(found - set(mapping))


def isolated_coverage(test_file, modules, workdir):
    data_file = os.path.join(workdir, test_file.replace("/", "_") + ".coverage")
    json_file = data_file + ".json"
    env = dict(os.environ, COVERAGE_FILE=data_file)
    run = subprocess.run(
        [
            sys.executable,
            "-m",
            "coverage",
            "run",
            "-m",
            "pytest",
            "-q",
            "-p",
            "no:cacheprovider",
            test_file,
        ],
        cwd=ROOT,
        env=env,
        capture_output=True,
        text=True,
    )
    if run.returncode != 0:
        return None, run.stdout[-800:] + run.stderr[-800:]
    export = subprocess.run(
        [sys.executable, "-m", "coverage", "json", "--fail-under=0", "-o", json_file],
        cwd=ROOT,
        env=env,
        capture_output=True,
        text=True,
    )
    if export.returncode != 0 or not os.path.exists(json_file):
        # Coverage has no data for these files (e.g. the tests only run code in a subprocess).
        return {module: 0.0 for module in modules}, ""
    with open(json_file) as f:
        files = json.load(f)["files"]
    results = {}
    for module in modules:
        entry = files.get(module)
        if entry is None:
            results[module] = 0.0
            continue
        stmts = entry["summary"]["num_statements"]
        covered = entry["summary"]["covered_lines"]
        results[module] = 100.0 if stmts == 0 else 100.0 * covered / stmts
    return results, ""


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--threshold", type=float, default=90.0)
    args = parser.parse_args()

    mapping = load_map()
    by_test = defaultdict(list)
    for module, test_file in mapping.items():
        by_test[test_file].append(module)

    problems = []
    for missing in unmapped_modules(mapping):
        problems.append(f"UNMAPPED {missing}")
    for test_file in by_test:
        if not os.path.exists(os.path.join(ROOT, test_file)):
            problems.append(f"MISSING TEST FILE {test_file}")

    rows = []
    with tempfile.TemporaryDirectory() as workdir:
        for test_file, modules in sorted(by_test.items()):
            if not os.path.exists(os.path.join(ROOT, test_file)):
                continue
            results, err = isolated_coverage(test_file, modules, workdir)
            if results is None:
                problems.append(f"TEST FILE FAILED {test_file}: {err}")
                continue
            for module, pct in results.items():
                rows.append((module, pct, test_file))

    rows.sort()
    failing = [r for r in rows if r[1] < args.threshold]
    for module, pct, test_file in rows:
        flag = "  <-- below threshold" if pct < args.threshold else ""
        print(f"{pct:6.2f}%  {module:45s} {test_file}{flag}")
    print()
    print(
        f"{len(rows) - len(failing)} of {len(rows)} modules at or above {args.threshold}%"
    )
    for line in problems:
        print("PROBLEM:", line)
    return 1 if (failing or problems) else 0


if __name__ == "__main__":
    sys.exit(main())
