# Copyright 2026, Battelle Energy Alliance, LLC All Rights Reserved.


import copy
import io
from pathlib import Path
import pytest
import os
import montepy
from montepy.data_inputs import material, volume
from montepy.exceptions import *
from tests import constants


import io
from pathlib import Path
import pytest
import montepy
import montepy.data_inputs.lattice


def test_cell_modifier_mcnp_str_and_repr_in_cell_block():
    cell = montepy.Cell("1 0 -1 imp:n=2 vol=3")
    importance = cell.importance
    assert "imp:n=2" in importance.mcnp_str().lower()
    assert "in_cell_block=True" in repr(importance)
    assert "key=" in repr(cell._volume)


MODIFIER_TEXT = """inline modifiers
1 0 -1
2 0 1
3 0 1

1 SO 5

MODE N
VOL 1 2 J
"""


def _modifier_problem(jit_parse):
    return montepy.read_input(io.StringIO(MODIFIER_TEXT), jit_parse=jit_parse)


def test_cell_modifier_jit_full_parse_round_trip():
    problem = _modifier_problem(jit_parse=True)
    vol = next(d for d in problem.data_inputs if type(d).__name__ == "Volume")
    vol.full_parse()
    assert vol.fully_parsed


COMMENTED_MODIFIER_TEXT = """inline commented modifiers
1 0 -1
2 0 1
3 0 1

1 SO 5

MODE N
c data block comment for volume
VOL 1 2 J
"""


def test_cell_modifier_unedited_jit_problem_writes_original_lines():
    problem = montepy.read_input(io.StringIO(COMMENTED_MODIFIER_TEXT), jit_parse=True)
    with io.StringIO() as fh:
        problem.write_problem(fh)
        text = fh.getvalue()
    assert "data block comment for volume" in text
    assert "VOL" in text.upper()


def test_cell_modifier_mcnp_str_uses_problem_version():
    problem = _modifier_problem(jit_parse=False)
    vol = next(d for d in problem.data_inputs if type(d).__name__ == "Volume")
    assert "VOL" in vol.mcnp_str().upper()


def test_cell_modifier_edited_cell_volume_writes():
    problem = _modifier_problem(jit_parse=False)
    problem.cells[3].volume = 6.0
    with io.StringIO() as fh:
        problem.write_problem(fh)
        text = fh.getvalue()
    reread = montepy.read_input(io.StringIO(text), jit_parse=False)
    assert reread.cells[3].volume == pytest.approx(6.0)


ROUND_TRIP_TEXT = """inline round trip
1 0 -1 vol=2
2 0 1
3 0 1

1 SO 5

MODE N
IMP:N 1 2 3
"""


def _write_to_string(problem):
    with io.StringIO() as fh:
        problem.write_problem(fh)
        return fh.getvalue()


def test_read_write_cycle_is_stable_as_string():
    text = _write_to_string(montepy.read_input(io.StringIO(ROUND_TRIP_TEXT)))
    again = _write_to_string(montepy.read_input(io.StringIO(text)))
    assert again == text


def test_write_then_reread_matches_values():
    problem = montepy.read_input(io.StringIO(ROUND_TRIP_TEXT))
    reread = montepy.read_input(io.StringIO(_write_to_string(problem)))
    for num in problem.cells.numbers:
        assert reread.cells[num].number == num
        gold_universe = problem.cells[num].universe
        test_universe = reread.cells[num].universe
        assert (gold_universe is None) == (test_universe is None)
        assert problem.cells[num].volume == reread.cells[num].volume
    for surf in problem.surfaces:
        assert reread.surfaces[surf.number].number == surf.number
    assert reread.cells[3].importance.neutron == pytest.approx(3.0)


def test_importance_rewrite_as_string():
    problem = montepy.read_input(io.StringIO(ROUND_TRIP_TEXT))
    problem.print_in_data_block["imp"] = True
    data_text = _write_to_string(problem)
    assert "IMP:N 1 2 3" in data_text.upper()
    problem = montepy.read_input(io.StringIO(data_text))
    problem.print_in_data_block["imp"] = False
    cell_text = _write_to_string(problem)
    assert "IMP:N 1 2 3" not in cell_text.upper()
    assert "IMP:N=2" in cell_text.upper().replace(" ", "")


def test_cell_block_modifier_formats_with_and_without_problem():
    loose = montepy.Cell("1 0 -1 imp:n=2")
    assert isinstance(loose.importance.format_for_mcnp_input((6, 3, 0)), list)
    problem = montepy.read_input(io.StringIO(ROUND_TRIP_TEXT), jit_parse=False)
    importance = problem.cells[2].importance
    assert isinstance(importance.format_for_mcnp_input((6, 3, 0)), list)
    assert "IMP:N=2" in importance.mcnp_str((6, 3, 0)).upper().replace(" ", "")


def test_data_block_modifier_formats_after_each_edit():
    problem = _modifier_problem(jit_parse=False)
    vol = next(d for d in problem.data_inputs if type(d).__name__ == "Volume")
    before = vol.format_for_mcnp_input((6, 3, 0))
    problem.cells[3].importance.neutron = 0.5
    after = problem.cells[3].importance.format_for_mcnp_input((6, 3, 0))
    assert before
    assert isinstance(after, list)


def test_cell_modifier_original_lines_for_cell_block():
    cell = montepy.Cell("1 0 -1 imp:n=3")
    assert "imp:n=3" in "\n".join(cell.importance._original_lines()).lower()


def test_cell_block_importance_worth_printing_when_all_or_none():
    problem = montepy.read_input(io.StringIO(ROUND_TRIP_TEXT), jit_parse=False)
    importance = problem.cells[1].importance
    problem.print_in_data_block._set_all_or_none("imp", True)
    assert importance._is_worth_printing


def test_data_block_volume_worth_printing_when_cells_have_volume():
    problem = montepy.read_input(io.StringIO("t\n1 0 -1\n2 0 1\n\n1 SO 5\n\nMODE N\n"))
    problem.cells[1].volume = 4.0
    data_volume = montepy.data_inputs.volume.Volume()
    data_volume.link_to_problem(problem)
    assert data_volume._is_worth_printing
