# Copyright 2026, Battelle Energy Alliance, LLC All Rights Reserved.


import io
import copy
import pytest
import os
import montepy
from montepy.data_inputs.volume import Volume
from montepy.exceptions import *


def test_volume_negative_cell_value_rejected():
    with pytest.raises(ValueError):
        montepy.Cell("1 0 -1 vol=-5").volume


def test_volume_has_information_in_cell_block():
    cell = montepy.Cell("1 0 -1 vol=5")
    assert cell.volume == pytest.approx(5)
    assert cell._volume.has_information
    assert cell._volume.in_cell_block


def test_ensure_positive_validator():
    from montepy.data_inputs.volume import _ensure_positive

    _ensure_positive(None, 0)
    with pytest.raises(ValueError):
        _ensure_positive(None, -1)


VOLUME_BASE = "t\n1 0 -1 imp:n=1\n2 0 1 imp:n=0\n3 0 1 imp:n=0\n\n1 SO 5\n\n"


def _volume_problem(volume_card):
    return montepy.read_input(io.StringIO(VOLUME_BASE + volume_card))


def test_volume_data_block_sets_cell_volumes():
    problem = _volume_problem("VOL 1 2\n")
    assert problem.cells[1].volume == pytest.approx(1.0)
    assert problem.cells[2].volume == pytest.approx(2.0)
    assert problem.cells[1].volume_is_set
    assert problem.cells[2].volume_is_set


def test_volume_data_block_jump_leaves_cell_unset():
    problem = _volume_problem("VOL 1 J 3\n")
    assert problem.cells[2].volume is None
    assert not problem.cells[2].volume_is_set
    assert problem.cells[3].volume == pytest.approx(3.0)


def test_volume_data_block_no_clears_cells():
    problem = _volume_problem("VOL NO 2J 3\n")
    assert problem.cells[1].volume is None
    assert problem.cells[3].volume == pytest.approx(3.0)


def test_volume_data_block_negative_rejected():
    with pytest.raises(montepy.exceptions.MalformedInputError):
        problem = _volume_problem("VOL 1 -2\n")
        problem.cells[1].volume


def test_volume_data_block_round_trip_text():
    problem = _volume_problem("VOL 1 2\n")
    assert "VOL" in problem.cells._volume.mcnp_str()
    problem.cells[3].volume = 5.0
    assert problem.cells[3].volume == pytest.approx(5.0)


def test_volume_data_block_input_format_tracks_mcnp_calc():
    problem = _volume_problem("VOL 1 2\n")
    vol = next(d for d in problem.data_inputs if isinstance(d, Volume))
    lines = vol.format_for_mcnp_input((6, 3, 0))
    assert any("VOL" in line.upper() for line in lines)
    vol.is_mcnp_calculated = True
    vol.format_for_mcnp_input((6, 3, 0))
    vol.is_mcnp_calculated = False
    assert vol.format_for_mcnp_input((6, 3, 0))


def test_volume_data_block_merge_rejected():
    problem = _volume_problem("VOL 1 2\n")
    vol = next(d for d in problem.data_inputs if isinstance(d, Volume))
    with pytest.raises(montepy.exceptions.MalformedInputError):
        vol.merge(vol)


def test_volume_cell_block_formats_value():
    cell = montepy.Cell("1 0 -1 imp:n=1 vol=4.5")
    assert "vol=4.5" in cell.mcnp_str().lower()
