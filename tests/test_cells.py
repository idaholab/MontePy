# Copyright 2026, Battelle Energy Alliance, LLC All Rights Reserved.


import copy
import pytest
import os
import montepy
from tests._inline import simple_problem
import montepy.cells
import montepy.data_inputs.volume
from montepy.input_parser.mcnp_input import Input
from montepy.exceptions import *


def test_cell_multi_volume():
    in_str = "1 0 -1 VOL=1 VOL 5"
    with pytest.raises(ValueError):
        montepy.Cell(
            Input([in_str], montepy.input_parser.block_type.BlockType.CELL),
            jit_parse=False,
        )


import copy
import io
import pytest
import os
import montepy
import montepy.cells
import montepy.data_inputs.volume
from montepy.exceptions import *


import pytest
import os
import montepy
import montepy.cells
import montepy.data_inputs.volume
from montepy.exceptions import *


import pytest
import os
import montepy
import montepy.cells
import montepy.data_inputs.volume
from montepy.exceptions import *


def _loaded_volume_input(problem):
    return next(
        d
        for d in problem.data_inputs
        if isinstance(d, montepy.data_inputs.volume.Volume)
    )


@pytest.fixture
def inline_problem():
    return simple_problem()


def test_cells_set_equal_importance_by_number(inline_problem):
    cells = inline_problem.cells
    cells.set_equal_importance(0.5, [1])
    assert cells[1].importance.neutron == 0.0
    assert cells[2].importance.neutron == 0.5


def test_cells_set_equal_importance_by_object(inline_problem):
    cells = inline_problem.cells
    cells.set_equal_importance(0.75, [cells[1]])
    assert cells[1].importance.neutron == 0.0
    assert cells[2].importance.neutron == 0.75


def test_cells_allow_mcnp_volume_calc_toggle(inline_problem):
    cells = inline_problem.cells
    cells.allow_mcnp_volume_calc = True
    assert cells.allow_mcnp_volume_calc
    assert "NO" not in cells._volume.mcnp_str()
    cells.allow_mcnp_volume_calc = False
    assert not cells.allow_mcnp_volume_calc


def test_cells_format_children_for_mcnp(inline_problem):
    lines = inline_problem.cells._run_children_format_for_mcnp([], (6, 3, 0))
    assert isinstance(lines, list)


def test_cells_clone_unlinked():
    cell = montepy.Cell("5 0 -1 imp:n=1")
    cells = montepy.cells.Cells([cell])
    assert len(cells) == 1
    assert cells[5] is cell


def test_cells_setup_again_with_problem(inline_problem):
    cells = montepy.cells.Cells(inline_problem.cells, inline_problem, jit_parse=False)
    assert len(cells) == len(inline_problem.cells)


def test_cells_finalize_init_and_clone(inline_problem):
    inline_problem.cells.finalize_init(jit_parse=False)
    copied = inline_problem.cells.clone()
    assert len(copied) == len(inline_problem.cells)


def test_cells_grab_data_block_importance_input(inline_problem):
    data_problem = montepy.read_input(io.StringIO("t\n1 0 -1\n\n1 SO 5\n\nIMP:N 1 1\n"))
    data_input = next(
        d for d in data_problem.data_inputs if type(d).__name__ == "Importance"
    )
    inline_problem.cells.grab_input(data_input, inline_problem, check_input=True)


def _data_input(text, class_name):
    problem = montepy.read_input(io.StringIO(text))
    return next(d for d in problem.data_inputs if type(d).__name__ == class_name)


def test_cells_grab_repeated_volume_warns_when_checking(inline_problem):
    vol = _data_input("t\n1 0 -1\n2 0 1\n\n1 SO 5\n\nVOL 1 2\n", "Volume")
    with pytest.warns(UserWarning):
        inline_problem.cells.grab_input(vol, inline_problem, check_input=True)
        inline_problem.cells.grab_input(vol, inline_problem, check_input=True)


def test_cells_grab_repeated_volume_raises_by_default(inline_problem):
    vol = _data_input("t\n1 0 -1\n2 0 1\n\n1 SO 5\n\nVOL 1 2\n", "Volume")
    inline_problem.cells.grab_input(vol, inline_problem)
    with pytest.raises(montepy.exceptions.MalformedInputError):
        inline_problem.cells.grab_input(vol, inline_problem)


def test_cells_grab_repeated_importance_warns_when_checking(inline_problem):
    imp = _data_input("t\n1 0 -1\n\n1 SO 5\n\nIMP:N 1 1\n", "Importance")
    with pytest.warns(UserWarning):
        inline_problem.cells.grab_input(imp, inline_problem, check_input=True)
        inline_problem.cells.grab_input(imp, inline_problem, check_input=True)


WRITE_TEXT = """inline write
1 0 -1 imp:n=1
2 0 1 imp:n=0

1 SO 5

MODE N
"""


def _as_string(problem):
    with io.StringIO() as fh:
        problem.write_problem(fh)
        return fh.getvalue()


def test_importance_write_data_block_after_print_toggle():
    problem = montepy.read_input(io.StringIO(WRITE_TEXT))
    problem.print_in_data_block["imp"] = True
    text = _as_string(problem)
    data_lines = text.split("\n\n")[-1].upper()
    assert "IMP:N" in data_lines


def test_cell_without_modifiers_writes_no_modifier_keywords():
    text = montepy.Cell("1 0 -1 imp:n=1").mcnp_str().upper()
    assert "VOL" not in text
    assert "U=" not in text
    assert "FILL" not in text


def test_cell_importance_edit_formats_in_cell_block():
    cell = montepy.Cell("2 0 1 imp:n=0")
    cell.importance.neutron = 0.5
    assert "IMP:N=0.5" in cell.mcnp_str().upper().replace(" ", "")


def test_renumbering_surface_updates_every_cell_that_uses_it():
    problem = montepy.read_input(
        io.StringIO(
            "inline renumber\n1 0 -1 imp:n=1\n2 0 1 imp:n=0\n\n1 SO 5\n\nMODE N\n"
        )
    )
    problem.surfaces[1].number = 7
    assert [s.number for s in problem.cells[1].surfaces] == [7]
    assert [s.number for s in problem.cells[2].surfaces] == [7]
    assert "-7" in problem.cells[1].mcnp_str()
    assert "7" in problem.cells[2].mcnp_str()
