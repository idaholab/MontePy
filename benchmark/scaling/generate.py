"""Generate MCNP models whose size grows linearly with the number of cells.

Every model with ``n`` cells has ``n`` cells, ``n + 3`` surfaces and
``ceil(n / CELLS_PER_MATERIAL)`` materials. Each cell is bounded by three
surfaces from a shared pool, so the file size and the work to read it both
grow linearly with ``n``. The text is deterministic: the same ``n`` always
produces the same bytes, and the manifest records a hash to check that.
"""

import argparse
import hashlib
import json
import math
from pathlib import Path

SURFS_PER_CELL = 3
CELLS_PER_MATERIAL = 100
SURF_BASE = 100_001
NUCLIDES = ("1001.80c 2.0", "8016.80c 1.0")


def model_text(n_cells: int) -> str:
    """Return the text of a model with ``n_cells`` cells."""
    pool = n_cells + SURFS_PER_CELL
    n_mats = math.ceil(n_cells / CELLS_PER_MATERIAL)
    lines = [f"Scaling benchmark model with {n_cells} cells"]
    for i in range(1, n_cells + 1):
        a = SURF_BASE + (i - 1) % pool
        b = SURF_BASE + i % pool
        c = SURF_BASE + (i + 1) % pool
        mat = 1 + (i - 1) % n_mats
        lines.append(f"{i} {mat} -2.0 -{a} {b} -{c} imp:n=1")
    lines.append("")
    for j in range(pool):
        lines.append(f"{SURF_BASE + j} PX {j * 0.01:.2f}")
    lines.append("")
    for m in range(1, n_mats + 1):
        lines.append(f"M{m} {NUCLIDES[0]} {NUCLIDES[1]}")
    lines.append("mode n")
    return "\n".join(lines) + "\n"


def write_model(n_cells: int, directory: Path) -> dict:
    """Write the model for ``n_cells`` into ``directory`` and describe it."""
    text = model_text(n_cells)
    path = directory / f"scaling_{n_cells}.imcnp"
    path.write_text(text)
    return {
        "n_cells": n_cells,
        "n_surfaces": n_cells + SURFS_PER_CELL,
        "n_materials": math.ceil(n_cells / CELLS_PER_MATERIAL),
        "path": str(path),
        "sha256": hashlib.sha256(text.encode()).hexdigest(),
    }


def write_models(sizes, directory: Path) -> list[dict]:
    """Write one model per size and a ``manifest.json`` next to them."""
    directory.mkdir(parents=True, exist_ok=True)
    manifest = [write_model(n, directory) for n in sizes]
    (directory / "manifest.json").write_text(json.dumps(manifest, indent=2))
    return manifest


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("directory", type=Path, help="where to write the models")
    parser.add_argument("sizes", type=int, nargs="+", help="cell counts to write")
    args = parser.parse_args()
    for entry in write_models(args.sizes, args.directory):
        print(entry["path"], entry["sha256"][:12])
