# Copyright 2026, Battelle Energy Alliance, LLC All Rights Reserved.


import io
import copy
import pytest
import os
import montepy
from montepy.exceptions import *


def test_volume_setter(simple_problem):
    cell = simple_problem.cells[1]
    cell.volume = 10
    assert cell.volume == pytest.approx(10.0)
    with pytest.raises(TypeError):
        cell.volume = "hi"
    with pytest.raises(ValueError):
        cell.volume = -1


def test_delete_vol(simple_problem):
    problem = copy.deepcopy(simple_problem)
    del problem.cells[1].volume
    assert not problem.cells[1].volume_is_set


def test_enable_mcnp_vol_calc(simple_problem):
    problem = copy.deepcopy(simple_problem)
    problem.cells.allow_mcnp_volume_calc = True
    assert problem.cells.allow_mcnp_volume_calc
    assert "NO" not in problem.cells._volume.mcnp_str()
    problem.cells.allow_mcnp_volume_calc = False
    assert "NO" in problem.cells._volume.mcnp_str()
    with pytest.raises(TypeError):
        problem.cells.allow_mcnp_volume_calc = 5


def test_check_volume_calculated(simple_problem):
    simple_problem = copy.deepcopy(simple_problem)
    assert not simple_problem.cells[1].volume_mcnp_calc


def test_redundant_volume():
    with pytest.raises(montepy.exceptions.MalformedInputError):
        montepy.read_input(os.path.join("tests", "inputs", "test_vol_redundant.imcnp"))


@pytest.fixture(scope="module", params=[True, False])
def simple_problem(request):
    # jit_parse flag for the problem instance
    return montepy.read_input(
        os.path.join("tests", "inputs", "test.imcnp"),
        jit_parse=request.param,
    )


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
