"""Workloads for the scaling benchmark.

Each workload is a function that does one task and checks its own result.
A workload raises ``RuntimeError`` when the result is wrong, so a fast but
incorrect run cannot pass.

Model workloads take the path of a model from ``generate.py`` and its cell
count ``n``. The geometry workload takes ``k``, the number of surfaces it
adds to one cell, and builds its own input.
"""

import math
import tempfile
from pathlib import Path

import montepy


def _check(condition: bool, message: str) -> None:
    if not condition:
        raise RuntimeError(message)


def _check_counts(problem, n_cells: int) -> None:
    _check(len(problem.cells) == n_cells, f"expected {n_cells} cells")
    _check(
        len(problem.surfaces) == n_cells + 3,
        f"expected {n_cells + 3} surfaces",
    )
    _check(
        len(problem.materials) == math.ceil(n_cells / 100),
        "unexpected number of materials",
    )


def read(path: Path, n_cells: int) -> None:
    """W1: read the whole model."""
    problem = montepy.read_input(str(path))
    _check_counts(problem, n_cells)


def roundtrip(path: Path, n_cells: int) -> None:
    """W2: read, write, read the written text, and write it again.

    The second write must match the first, so the writer is idempotent on
    its own output. The file is written to a temporary directory.
    """
    problem = montepy.read_input(str(path))
    with tempfile.TemporaryDirectory() as tmp:
        first = Path(tmp) / "first.imcnp"
        second = Path(tmp) / "second.imcnp"
        problem.write_problem(str(first))
        again = montepy.read_input(str(first))
        _check_counts(again, n_cells)
        again.write_problem(str(second))
        _check(
            first.read_text() == second.read_text(),
            "written model changed on a second write",
        )


def access(path: Path, n_cells: int) -> None:
    """W3: read, then visit every cell's geometry, material and surfaces."""
    problem = montepy.read_input(str(path))
    total_surfaces = 0
    for cell in problem.cells:
        total_surfaces += len(cell.surfaces)
        _ = cell.material
    _check(total_surfaces == 3 * n_cells, "unexpected surface references")


def edit(path: Path, n_cells: int) -> None:
    """W4: read, change the density of every cell, and write the model."""
    problem = montepy.read_input(str(path))
    for cell in problem.cells:
        cell.mass_density = 3.0
    with tempfile.TemporaryDirectory() as tmp:
        out = Path(tmp) / "edited.imcnp"
        problem.write_problem(str(out))
        again = montepy.read_input(str(out))
        densities = {round(c.mass_density, 6) for c in again.cells}
        _check(densities == {3.0}, "edited densities were not written")


def geometry(k: int) -> None:
    """W5: build one cell's geometry from ``k`` surfaces with ``&=``.

    This is the case with the known quadratic cost in ``cell.geometry``.
    """
    problem = montepy.MCNP_Problem()
    cell = montepy.Cell(number=1)
    surfaces = []
    for j in range(k):
        surf = montepy.surfaces.surface_builder.parse_surface(
            f"{j + 1} PX {j * 0.01:.2f}"
        )
        problem.surfaces.append_renumber(surf)
        surfaces.append(surf)
    cell.geometry = +surfaces[0]
    for surf in surfaces[1:]:
        cell.geometry &= +surf
    _check(len(cell.surfaces) == k, f"expected {k} surfaces in the cell")


# name: (function, takes_model, expected scaling class)
WORKLOADS = {
    "read": (read, True, "linear"),
    "roundtrip": (roundtrip, True, "linear"),
    "access": (access, True, "linear"),
    "edit": (edit, True, "linear"),
    # Known superlinear: cell.geometry &= is quadratic in the surfaces in a
    # cell. Set back to "linear" once the fix lands.
    "geometry": (geometry, False, "known"),
}
