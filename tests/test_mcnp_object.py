# Copyright 2026, Battelle Energy Alliance, LLC All Rights Reserved.
import copy
import os
import pickle
import re

import pytest
from hypothesis import given, strategies as st

import montepy
from montepy.exceptions import *
from montepy.input_parser.mcnp_input import Input


@given(st.integers(min_value=1, max_value=99_999))
def test_mcnp_object_number_round_trip(number):
    surf = montepy.Surface(f"{number} SO 5")
    assert surf.number == number
    assert str(number) in surf.mcnp_str()


def test_mcnp_object_search_str_and_pattern():
    surf = montepy.Surface("7 SO 5.0")
    assert surf.search("SO")
    assert surf.search(re.compile(r"so\s+5", re.IGNORECASE))
    assert not surf.search("definitely_absent")


def test_mcnp_object_search_bad_type():
    surf = montepy.Surface("7 SO 5.0")
    with pytest.raises(TypeError):
        surf.search(5)


def test_mcnp_object_parameters_dict():
    cell = montepy.Cell("1 0 -1 imp:n=1 u=2")
    params = cell.parameters
    assert "IMP:N" in params
    assert "U" in params


def test_mcnp_object_pickle_and_copy_round_trip():
    surf = montepy.Surface("9 SO 2.5")
    restored = pickle.loads(pickle.dumps(surf))
    assert restored.number == 9
    assert restored.mcnp_str() == surf.mcnp_str()
    cloned = copy.copy(surf)
    assert cloned.number == 9


def test_mcnp_object_repr_and_str():
    surf = montepy.Surface("3 SO 1.0")
    assert "Surface" in repr(surf)
    assert str(surf).strip() != ""


def test_mcnp_object_validate_and_format_with_version():
    surf = montepy.Surface("4 SO 1.0")
    surf.validate()
    lines = surf.format_for_mcnp_input((6, 2, 0))
    assert lines
    assert surf.mcnp_str((6, 2, 0)) == "\n".join(lines)


def test_mcnp_object_wrap_long_string():
    surf = montepy.Surface("5 SO 1.0")
    with pytest.warns(montepy.exceptions.LineExpansionWarning):
        wrapped = surf.wrap_string_for_mcnp("a " * 200, (6, 2, 0), True)
    assert all(len(line) <= 128 for line in wrapped)


def test_mcnp_object_leading_and_trailing_comments():
    cell = montepy.Cell("1 0 -1 imp:n=1 $ trailing")
    cell.trailing_comment  # property access must not raise
    cell.leading_comments  # property access must not raise
    surf = montepy.Surface("6 SO 2 $ note")
    assert "note" in str(surf.comments)


import copy
from pathlib import Path
import pytest
import os
import montepy
from montepy.input_parser.mcnp_input import Input, Message, Title
from montepy.exceptions import *


def test_lazy_comments_check(simple_problem):
    simple_problem = copy.deepcopy(simple_problem)
    material2 = simple_problem.materials[2]
    for comment in material2._tree.comments:
        print(repr(comment))
    print(material2._tree.get_trailing_comment())


def test_moving_trail_comments(universe_problem):
    problem = copy.deepcopy(universe_problem)
    mat = problem.materials[2]
    idx = problem.data_inputs.index(mat)
    dat = problem.data_inputs[idx - 1]
    assert len(mat.comments) == 1
    assert len(mat.leading_comments) == 1
    assert len(dat.leading_comments) == 0
    assert len(dat.comments) == 0


def test_problem_jit_parse():
    problem = montepy.read_input(Path("tests") / "inputs" / "test.imcnp")
    for objects in (problem.cells, problem.surfaces, problem.data_inputs):
        for obj in objects:
            assert not obj.fully_parsed


def test_original_input(simple_problem):
    cell_order = [Message, Title] + [Input] * 68
    for i, input_ob in enumerate(simple_problem.original_inputs):
        assert isinstance(input_ob, cell_order[i])


def test_original_input_dos():
    dos_problem = montepy.read_input(os.path.join("tests", "inputs", "test_dos.imcnp"))
    cell_order = [Message, Title] + [Input] * 18
    for i, input_ob in enumerate(dos_problem.original_inputs):
        assert isinstance(input_ob, cell_order[i])


def test_original_input_tabs():
    problem = montepy.read_input(os.path.join("tests", "inputs", "test_tab.imcnp"))
    cell_order = [Message, Title] + [Input] * 17
    for i, input_ob in enumerate(problem.original_inputs):
        assert isinstance(input_ob, cell_order[i])


def test_read_card_recursion():
    problem = montepy.read_input("tests/inputs/testReadRec1.imcnp")
    assert len(problem.cells) == 1
    assert len(problem.surfaces) == 1
    assert montepy.particle.Particle.PHOTON in problem.mode


def test_material_parsing(simple_problem):
    simple_problem = copy.deepcopy(simple_problem)
    mat_numbers = [1, 2, 3]
    for i, mat in enumerate(simple_problem.materials):
        assert mat.number == mat_numbers[i]


def test_surface_parsing(simple_problem):
    surf_numbers = [
        1000,
        1005,
        1010,
        1015,
        1020,
        1025,
        2000,
        2001,
        2002,
        2003,
        2004,
        2005,
        2006,
        2007,
        2008,
        2009,
        2010,
        2011,
        2012,
        2013,
        2014,
        2015,
        2016,
        2017,
        2018,
        2019,
        2020,
        2021,
        2022,
        2023,
        2024,
        2025,
        2026,
        2027,
        2028,
        2029,
        2030,
        2031,
        2032,
        2033,
        2034,
        2035,
        2036,
        2037,
        2038,
    ]
    for i, surf in enumerate(simple_problem.surfaces):
        assert surf.number == surf_numbers[i]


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


def test_message(simple_problem):
    simple_problem = copy.deepcopy(simple_problem)
    lines = ["n=test.", "iXr"]
    for i, line in enumerate(simple_problem.message.lines):
        assert line == lines[i]


def test_title(simple_problem):
    simple_problem = copy.deepcopy(simple_problem)
    answer = "MCNP Test Model for MOAA"
    assert answer == simple_problem.title.title


@pytest.fixture(scope="module", params=[True, False])
def simple_problem(request):
    # jit_parse flag for the problem instance
    return montepy.read_input(
        os.path.join("tests", "inputs", "test.imcnp"),
        jit_parse=request.param,
    )


@pytest.fixture(scope="module", params=[True, False])
def universe_problem(request):
    return montepy.read_input(
        os.path.join("tests", "inputs", "test_universe.imcnp"),
        jit_parse=request.param,
    )


import io
import numpy as np
import pytest
from pathlib import Path
import montepy
from montepy.exceptions import *


def test_long_lines():
    with pytest.warns(montepy.exceptions.LineOverRunWarning):
        problem = montepy.read_input("tests/inputs/test_long_lines.imcnp", (5, 1, 60))
        comment = problem.cells[1].comments[0]
        assert len(comment.contents[0]) <= 80
        assert len(problem.surfaces) == 3


@pytest.mark.filterwarnings("ignore")
def test_expanding_new_line():
    problem = montepy.read_input(Path("tests") / "inputs" / "test_universe.imcnp")
    fill = problem.cells[1].fill
    universes = [montepy.Universe(n) for n in range(300)]
    fill.universes = np.array([[universes]])
    # is the problem:
    #    print fill
    #    grab universe numbers
    #    Grab universes -> soft_claim
    #    parse other cells
    with io.StringIO() as fh, pytest.warns(LineExpansionWarning):
        problem.write_problem(fh)


import copy
import io
import pytest
import os
import montepy
from montepy.exceptions import *


def test_wrap_warning(simple_problem):
    cell = copy.deepcopy(simple_problem.cells[1])
    with pytest.warns(LineExpansionWarning):
        output = cell.wrap_string_for_mcnp("h" * 130, (6, 2, 0), True)
        assert len(output) == 2
    output = cell.wrap_string_for_mcnp("h" * 127, (6, 2, 0), True)
    assert len(output) == 1


def test_expansion_warning_crash(simple_problem):
    problem = copy.deepcopy(simple_problem)
    cell = problem.cells[99]
    cell.material = problem.materials[1]
    cell.mass_density = 10.0
    problem.materials[1].number = 987654321
    problem.surfaces[1010].number = 123456789
    with io.StringIO() as fh:
        with pytest.warns(montepy.exceptions.LineExpansionWarning):
            problem.write_problem(fh)


@pytest.fixture(scope="module", params=[True, False])
def simple_problem(request):
    # jit_parse flag for the problem instance
    return montepy.read_input(
        os.path.join("tests", "inputs", "test.imcnp"),
        jit_parse=request.param,
    )


def test_mcnp_object_leading_comments_set_and_delete():
    surf = montepy.Surface("3 SO 1.0")
    surf.leading_comments = montepy.input_parser.syntax_node.CommentNode("c set here")
    assert "set here" in str(surf.leading_comments)
    del surf.leading_comments
    assert "set here" not in str(surf.leading_comments)


def test_mcnp_object_repr_includes_input_for_parsed_object():
    surf = montepy.Surface("3 SO 1.0")
    assert "3 SO 1.0" in repr(surf)
