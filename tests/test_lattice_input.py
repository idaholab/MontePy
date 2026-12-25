import io

# Copyright 2026, Battelle Energy Alliance, LLC All Rights Reserved.


import numpy as np
from pathlib import Path
import pytest
from tests.test_cell_problem import verify_export as cell_verify
import montepy
import montepy.data_inputs.lattice
from montepy import Cell
from montepy import Universe


def test_lattice_setter(cells):
    for basic_cell in cells:
        basic_cell.lattice_type = montepy.data_inputs.lattice.LatticeType.RECTANGULAR
        cell_verify(basic_cell)


def test_uni_fill_latt_setter(cells):
    for basic_cell in cells:
        base_uni = montepy.Universe(1)
        lat_uni = montepy.Universe(2)
        basic_cell.lattice_type = montepy.data_inputs.lattice.LatticeType.RECTANGULAR
        basic_cell.fill.universe = base_uni
        basic_cell.universe = lat_uni
        cell_verify(basic_cell)


def test_universe_setter(cells):
    for basic_cell in cells:
        uni = Universe(5)
        basic_cell.universe = uni
        cell_verify(basic_cell)


def test_fill_long_mcnp_str_wrap(cells):
    for cell in cells:
        universe = montepy.Universe(1)
        cell.fill.universes = np.full(
            (7, 6, 1), universe
        )  # length set to not wrap at 128, but do so at 80
        new_cell = cell.clone()
        prob = montepy.MCNP_Problem("")
        prob.parse("2 so 5.0")
        new_cell.link_to_problem(prob)
        for obj in [cell, cell.fill, new_cell, new_cell.fill]:
            old_vers = montepy.MCNP_VERSION
            montepy.MCNP_VERSION = (6, 3, 0)
            prob.mcnp_version = montepy.MCNP_VERSION
            print(obj.mcnp_str(), len(obj.mcnp_str()))
            assert len(obj.mcnp_str().split("\n")) == 1
            montepy.MCNP_VERSION = (6, 1, 0)
            prob.mcnp_version = montepy.MCNP_VERSION
            assert len(obj.mcnp_str().split("\n")) > 1
            montepy.MCNP_VERSION = old_vers
            prob.mcnp_version = montepy.MCNP_VERSION


@pytest.fixture
def cells(basic_parsed_cell, basic_cell):
    return (basic_parsed_cell, basic_cell)


@pytest.fixture
def basic_cell():
    cell = montepy.Cell(number=1)
    sphere = montepy.Surface("1 SO 10.0")
    cell.geometry = -sphere
    cell.importance.neutron = 1.0
    return cell


@pytest.fixture
def basic_parsed_cell():
    return Cell("1 0 -2 imp:n=1")


import copy
import pytest
import os
import montepy
from montepy.input_parser.mcnp_input import Jump
from montepy.exceptions import *

LATTICE_BASE = "t\n1 0 -1 imp:n=1\n2 0 1 imp:n=0\n3 0 1 imp:n=0\n\n1 SO 5\n\n"


def test_lattice_data_block_pushes_to_cells_eagerly():
    problem = montepy.read_input(
        io.StringIO(LATTICE_BASE + "LAT 1 J 2\n"), jit_parse=False
    )
    assert problem.cells[1].lattice_type == montepy.LatticeType.RECTANGULAR
    assert problem.cells[2].lattice_type is None
    assert problem.cells[3].lattice_type == montepy.LatticeType.HEXAGONAL


def test_lattice_data_block_invalid_value_rejected():
    with pytest.raises(montepy.exceptions.MalformedInputError):
        montepy.read_input(io.StringIO(LATTICE_BASE + "LAT 3\n"), jit_parse=False)


def test_lattice_data_block_merge_rejected():
    problem = montepy.read_input(
        io.StringIO(LATTICE_BASE + "LAT 1 2\n"), jit_parse=False
    )
    lattice = next(d for d in problem.data_inputs if type(d).__name__ == "LatticeInput")
    with pytest.raises(montepy.exceptions.MalformedInputError):
        lattice.merge(lattice)
