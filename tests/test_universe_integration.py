import copy
import io
import numpy as np
from pathlib import Path
import pytest
from tests.test_cell_problem import verify_export as cell_verify

import montepy
import montepy.data_inputs.lattice
from montepy import Cell
from montepy import Universe


@pytest.fixture
def basic_parsed_cell():
    return Cell("1 0 -2 imp:n=1")


@pytest.fixture
def basic_cell():
    cell = montepy.Cell(number=1)
    sphere = montepy.Surface("1 SO 10.0")
    cell.geometry = -sphere
    cell.importance.neutron = 1.0
    return cell


@pytest.fixture
def cells(basic_parsed_cell, basic_cell):
    return (basic_parsed_cell, basic_cell)


@pytest.fixture(scope="module")
def simple_problem():
    return montepy.read_input(Path("tests") / "inputs" / "test.imcnp")


@pytest.fixture
def cp_simple_problem(simple_problem):
    return simple_problem.clone()


def test_universe_setter(cells):
    for basic_cell in cells:
        uni = Universe(5)
        basic_cell.universe = uni
        cell_verify(basic_cell)


def test_universe_nullify(cells):
    """Cell.universe can be set to None (or deleted) to reset to the default."""
    for basic_cell in cells:
        uni = Universe(5)
        basic_cell.universe = uni
        assert basic_cell.universe is not None

        # Setting to None should work
        basic_cell.universe = None
        assert basic_cell.universe is None

        # Setting back, then using del
        basic_cell.universe = uni
        assert basic_cell.universe is not None
        del basic_cell.universe
        assert basic_cell.universe is None


def test_fill_setter(cells):
    for basic_cell in cells:
        uni = Universe(5)
        basic_cell.fill.universe = uni
        cell_verify(basic_cell)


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


def test_mc_workshop_edge_case():
    problem = montepy.read_input(Path("demo") / "models" / "pin_cell.imcnp")
    # grab surfaces
    universe = montepy.Universe(1)
    universe.claim(problem.cells)
    problem.universes.append(universe)
    surfs = problem.surfaces
    right_surf = surfs[104]
    left_surf = surfs[103]
    y_top_surf = surfs[106]
    y_bot_surf = surfs[105]
    z_top_surf = surfs[102]
    z_bot_surf = surfs[101]
    # define cell
    unit_cell = montepy.Cell()
    unit_cell.number = problem.cells.request_number()
    problem.cells.append(unit_cell)
    unit_cell.geometry = -right_surf & +left_surf
    unit_cell.geometry &= -y_top_surf & +y_bot_surf
    unit_cell.geometry &= -z_top_surf & +z_bot_surf
    unit_cell.importance.neutron = 1.0
    # set fill and stuff
    unit_cell.lattice_type = montepy.data_inputs.lattice.LatticeType.RECTANGULAR
    unit_cell.fill.universe = universe
    # assign to own universe
    lat_universe = montepy.Universe(5)
    problem.universes.append(lat_universe)
    unit_cell.universe = lat_universe
    cell_verify(unit_cell)


def test_no_universe(cp_simple_problem):
    prob = cp_simple_problem
    prob.cells[2].universe = montepy.Universe(5)
    new_cell = montepy.Cell(number=55)
    new_cell.geometry = -prob.surfaces[1000]
    prob.cells.append(new_cell)
    prob.print_in_data_block["u"] = True
    with io.StringIO() as fh:
        prob.write_problem(fh)


def test_fill_multi_universe_order(cells):
    for cell in cells:
        numbers = np.array([[[1, 2], [3, 4]], [[5, 6], [7, 8]]]).repeat(2, axis=2)
        make_uni = lambda n: montepy.Universe(n)
        unis = np.vectorize(make_uni)(numbers)
        cell.fill.universes = unis
        output = cell.format_for_mcnp_input((6, 2, 0))
        words = " ".join(output).split()
        start_idx = 6
        if "imp" in words[3].lower():
            start_idx += 1
        print(output)
        new_universes = list(map(int, words[start_idx:]))
        assert (numbers.flatten("f") == new_universes).all()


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


def test_cell_universe_nullify_with_problem():
    import montepy

    p = montepy.MCNP_Problem(Path("tests") / "inputs" / "test.imcnp")
    p.parse_input()
    c = list(p.cells)[0]

    assert c.universe.number != 0
    c.universe = None
    assert c.universe.number == 0

    c = list(p.cells)[1]
    assert c.universe.number == 0
    del c.universe
    assert c.universe.number == 0


def test_cell_universe_nullify_adds_zero_universe():
    import montepy

    p = montepy.MCNP_Problem("out2.imcnp")
    c = montepy.Cell()
    c.number = 1
    p.cells.append(c)

    assert 0 not in p.universes.numbers
    c.universe = None
    assert 0 in p.universes.numbers
    assert c.universe.number == 0


def test_cell_universe_delete_adds_zero_universe():
    import montepy

    p = montepy.MCNP_Problem("out2.imcnp")
    c = montepy.Cell()
    c.number = 1
    p.cells.append(c)

    assert 0 not in p.universes.numbers
    del c.universe
    assert 0 in p.universes.numbers
    assert c.universe.number == 0


def test_data_block_universe_trail_0(simple_problem):
    prob = copy.deepcopy(simple_problem)
    prob.print_in_data_block["U"] = True
    assert prob.cells._universe.mcnp_str().rstrip() == "U 350 4J"
