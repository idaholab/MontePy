# Copyright 2026, Battelle Energy Alliance, LLC All Rights Reserved.


import copy
import pytest
import os
import montepy
import montepy.cells
import montepy.data_inputs.volume
from montepy.input_parser.mcnp_input import Input
from montepy.exceptions import *


def test_problem_cells_setter(simple_problem):
    problem = copy.deepcopy(simple_problem)
    # TODO test cells clone
    cells = problem.cells.clone()
    cells.remove(cells[4])
    with pytest.raises(TypeError):
        problem.cells = 5
    with pytest.raises(TypeError):
        problem.cells = [5]
    with pytest.raises(TypeError):
        problem.cells.append(5)
    # handle cell complement copying
    old_cell = problem.cells[99]
    problem.cells = cells
    cells.append(old_cell)
    assert problem.cells == cells
    problem.cells = list(cells)
    assert problem.cells[6] == cells[6]
    # test that cell modifiers are still there
    problem.cells._importance.format_for_mcnp_input((6, 2, 0))


def test_cells_parsing_linking(simple_problem):
    simple_problem = copy.deepcopy(simple_problem)
    cell_numbers = [1, 2, 3, 99, 5]
    mats = simple_problem.materials
    mat_answer = [mats[1], mats[2], mats[3], None, None]
    surfs = simple_problem.surfaces
    Surfaces = montepy.surface_collection.Surfaces
    surf_answer = [
        Surfaces([surfs[1000]]),
        Surfaces([surfs[1005], *surfs[1015:1026]]),
        surfs[1000:1011],
        Surfaces([surfs[1010]]),
        Surfaces(),
    ]
    cells = simple_problem.cells
    complements = [montepy.cells.Cells()] * 4 + [cells[99:100]]
    for i, cell in enumerate(simple_problem.cells):
        print(cell)
        print(surf_answer[i])
        assert cell.number == cell_numbers[i]
        assert cell.material == mat_answer[i]
        assert cell.surfaces.union(surf_answer[i]) == surf_answer[i]
        assert cell.complements.union(complements[i]) == complements[i]


def test_cell_multi_volume():
    in_str = "1 0 -1 VOL=1 VOL 5"
    with pytest.raises(ValueError):
        montepy.Cell(
            Input([in_str], montepy.input_parser.block_type.BlockType.CELL),
            jit_parse=False,
        )


def test_cell_validator(simple_problem):
    problem = copy.deepcopy(simple_problem)
    cell = problem.cells[1]
    del cell.mass_density
    with pytest.raises(IllegalState):
        cell.validate()
    cell = montepy.Cell()
    # test no geometry at all
    with pytest.raises(montepy.exceptions.IllegalState):
        cell.validate()
    surf = problem.surfaces[1000]
    cell.surfaces.append(surf)
    # test surface added but geomtry not defined
    with pytest.raises(IllegalState):
        cell.validate()


@pytest.fixture(scope="module", params=[True, False])
def simple_problem(request):
    # jit_parse flag for the problem instance
    return montepy.read_input(
        os.path.join("tests", "inputs", "test.imcnp"),
        jit_parse=request.param,
    )


import copy
import io
import pytest
import os
import montepy
import montepy.cells
import montepy.data_inputs.volume
from montepy.exceptions import *


def test_enable_mcnp_vol_calc(simple_problem):
    problem = copy.deepcopy(simple_problem)
    problem.cells.allow_mcnp_volume_calc = True
    assert problem.cells.allow_mcnp_volume_calc
    assert "NO" not in problem.cells._volume.mcnp_str()
    problem.cells.allow_mcnp_volume_calc = False
    assert "NO" in problem.cells._volume.mcnp_str()
    with pytest.raises(TypeError):
        problem.cells.allow_mcnp_volume_calc = 5


def test_avoid_blank_cell_modifier_write(simple_problem):
    fh = io.StringIO()
    problem = copy.deepcopy(simple_problem)
    problem.print_in_data_block["U"] = True
    problem.print_in_data_block["FILL"] = True
    problem.print_in_data_block["LAT"] = True
    problem.cells[5].fill.transform = None
    problem.cells[5].fill.universe = None
    problem.cells[1].universe = problem.universes[0]
    for cell in problem.cells:
        del cell.volume
    problem.cells.allow_mcnp_volume_calc = True
    problem.write_problem(fh)
    found_universe = False
    found_lattice = False
    found_vol = False
    found_fill = False
    fh.seek(0)
    for line in fh.readlines():
        print(line.rstrip())
        if "U " in line:
            found_universe = True
        if "LAT " in line:
            found_lattice = True
        if "FILL " in line:
            found_fill = True
        if "VOL " in line:
            found_vol = True
    assert not found_universe
    assert not found_lattice
    assert not found_vol
    assert not found_fill
    fh.close()


def test_importance_write_cell(importance_problem):
    importance_problem = copy.deepcopy(importance_problem)
    for state in ["no change", "new unmutated cell", "new mutated cell"]:
        fh = io.StringIO()
        problem = copy.deepcopy(importance_problem)
        if "new" in state:
            cell = problem.cells[5].clone()
            cell.number = 999
            problem.cells.append(cell)
        problem.print_in_data_block["imp"] = False
        if "new" in state:
            with pytest.warns(LineExpansionWarning):
                problem.write_problem(fh)
        else:
            problem.write_problem(fh)
        found_np = False
        found_e = False
        found_data_np = False
        fh.seek(0)
        for line in fh.readlines():
            print(line.rstrip())
            if "imp:n,p=1" in line:
                found_np = True
            elif "imp:e=1" in line:
                found_e = True
            elif "imp:e 1" in line.lower():
                found_data_np = True
        assert found_np
        assert found_e
        assert not found_data_np
        fh.close()


def test_cell_card_pass_through(simple_problem):
    problem = copy.deepcopy(simple_problem)
    cell = problem.cells[1]
    # test input pass-through
    answer = [
        "C cells",
        "c # hidden vertical Do not touch",
        "c",
        "1 1 20",
        "         -1000  $ dollar comment",
        "        imp:n,p=1 U=350 trcl=5 ",
    ]
    assert cell.format_for_mcnp_input((6, 2, 0)) == answer
    # test surface change
    new_prob = copy.deepcopy(problem)
    new_prob.surfaces[1000].number = 5
    cell = new_prob.cells[1]
    output = cell.format_for_mcnp_input((6, 2, 0))
    print(output)
    assert int(output[4].split("$")[0]) == -5
    # test mass density printer
    cell.mass_density = 10.0
    output = cell.format_for_mcnp_input((6, 2, 0))
    print(output)
    assert pytest.approx(float(output[3].split()[2])) == -10
    # ensure that surface number updated
    # Test material number change
    new_prob = copy.deepcopy(problem)
    new_prob.materials[1].number = 5
    cell = new_prob.cells[1]
    output = cell.format_for_mcnp_input((6, 2, 0))
    assert int(output[3].split()[1]) == 5


def test_importance_write_data(simple_problem):
    fh = io.StringIO()
    problem = copy.deepcopy(simple_problem)
    problem.print_in_data_block["imp"] = True
    problem.write_problem(fh)
    found_n = False
    found_p = False
    fh.seek(0)
    for line in fh:
        print(line.rstrip())
        if "imp:n 1" in line:
            found_n = True
        if "imp:p 1 0.5" in line:
            found_p = True
    assert found_n
    assert found_p
    fh.close()


def test_cell_not_truncate_setter(simple_problem):
    problem = copy.deepcopy(simple_problem)
    cell = problem.cells[1]
    cell.not_truncated = True
    assert cell.not_truncated
    with pytest.raises(ValueError):
        cell = problem.cells[2]
        cell.not_truncated = True
    with pytest.raises(TypeError):
        cell.not_truncated = 5


def test_universe_cell_formatter(simple_problem):
    problem = copy.deepcopy(simple_problem)
    universe = problem.universes[350]
    cell = problem.cells[3]
    cell.universe = universe
    cell.not_truncated = True
    with pytest.warns(LineExpansionWarning):
        output = cell.format_for_mcnp_input((6, 2, 0))
    assert "U=-350" in " ".join(output)


def test_set_equal_importance(importance_problem):
    problem = copy.deepcopy(importance_problem)
    problem.cells.set_equal_importance(0.5, [5])
    for cell in problem.cells:
        for particle in problem.mode:
            if cell.number != 5:
                print(cell.number, particle)
                assert cell.importance[particle] == 0.5
    for particle in problem.mode:
        print(5, particle)
        assert problem.cells[5].importance[particle] == 0.0
    problem.cells.set_equal_importance(0.75, [problem.cells[99]])
    for cell in problem.cells:
        for particle in problem.mode:
            if cell.number != 99:
                print(cell.number, particle)
                assert cell.importance[particle] == 0.75
    for particle in problem.mode:
        print(99, particle)
        assert problem.cells[99].importance[particle] == 0.0
    with pytest.raises(TypeError):
        problem.cells.set_equal_importance("5", [5])
    with pytest.raises(ValueError):
        problem.cells.set_equal_importance(-0.5, [5])
    with pytest.raises(TypeError):
        problem.cells.set_equal_importance(5, "a")
    with pytest.raises(TypeError):
        problem.cells.set_equal_importance(5, ["a"])


import pytest
import os
import montepy
import montepy.cells
import montepy.data_inputs.volume
from montepy.exceptions import *


@pytest.fixture(scope="module", params=[True, False])
def importance_problem(request):
    return montepy.read_input(
        os.path.join("tests", "inputs", "test_importance.imcnp"),
        jit_parse=request.param,
    )


import pytest
import os
import montepy
import montepy.cells
import montepy.data_inputs.volume
from montepy.exceptions import *


def test_redundant_volume():
    with pytest.raises(montepy.exceptions.MalformedInputError):
        montepy.read_input(os.path.join("tests", "inputs", "test_vol_redundant.imcnp"))


def test_redundant_volume_eager_parse_rejected():
    with pytest.raises(montepy.exceptions.MalformedInputError):
        montepy.read_input(
            os.path.join("tests", "inputs", "test_vol_redundant.imcnp"),
            jit_parse=False,
        )


def _loaded_volume_input(problem):
    return next(
        d
        for d in problem.data_inputs
        if isinstance(d, montepy.data_inputs.volume.Volume)
    )


def test_cells_grab_repeated_input_warns_when_checking():
    problem = montepy.read_input(os.path.join("tests", "inputs", "test.imcnp"))
    vol = _loaded_volume_input(problem)
    with pytest.warns(UserWarning):
        problem.cells.grab_input(vol, problem, check_input=True)


def test_cells_grab_repeated_input_raises_by_default():
    problem = montepy.read_input(os.path.join("tests", "inputs", "test.imcnp"))
    vol = _loaded_volume_input(problem)
    with pytest.raises(montepy.exceptions.MalformedInputError):
        problem.cells.grab_input(vol, problem)


def test_cells_setup_again_with_problem():
    problem = montepy.read_input(os.path.join("tests", "inputs", "test.imcnp"))
    cells = montepy.cells.Cells(problem.cells, problem, jit_parse=False)
    assert len(cells) == len(problem.cells)
