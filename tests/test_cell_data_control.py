# Copyright 2026, Battelle Energy Alliance, LLC All Rights Reserved.
import os

import pytest
from hypothesis import given, strategies as st

import montepy
from montepy._cell_data_control import CellDataPrintController


def _problem():
    return montepy.MCNP_Problem("")


def test_print_controller_type():
    problem = _problem()
    assert isinstance(problem.print_in_data_block, CellDataPrintController)


@given(st.booleans())
def test_print_controller_set_and_get(value):
    problem = _problem()
    controller = problem.print_in_data_block
    controller["imp"] = value
    assert controller["IMP"] == value
    assert str(controller).startswith("Print data in data block")


def test_print_controller_unknown_keyword():
    controller = _problem().print_in_data_block
    with pytest.raises(KeyError):
        controller["not_a_keyword"]
    with pytest.raises(KeyError):
        controller["not_a_keyword"] = True


def test_print_controller_toggle_pushes_data_block_to_cells():
    problem = _problem()
    controller = problem.print_in_data_block
    controller["vol"] = True
    # switching from data block to cell block is allowed and must not raise
    controller["vol"] = False
    assert controller["vol"] is False


def test_print_controller_all_or_none():
    controller = _problem().print_in_data_block
    controller._set_all_or_none("imp", False)
    assert controller._get_all_or_none("IMP") is False
    controller._set_all_or_none("imp", True)
    assert controller._get_all_or_none("IMP") is True
    assert controller._get_all_or_none("never_set_key") is False


def test_print_controller_all_or_none_defaults_to_true():
    controller = _problem().print_in_data_block
    controller._set_all_or_none("imp")
    assert controller._get_all_or_none("IMP") is True


def test_print_controller_pickle_drops_problem_reference():
    problem = _problem()
    controller = problem.print_in_data_block
    controller["imp"] = True
    state = controller.__getstate__()
    assert "_problem" not in state
    other = _problem()
    controller.link_to_problem(other)
    assert controller._problem() is other
    assert controller["imp"] is True


def test_print_controller_getstate_without_problem_reference():
    controller = _problem().print_in_data_block
    controller["imp"] = True
    del controller._problem
    state = controller.__getstate__()
    assert state["_print_data"] == {"imp": True}
