# Copyright 2024, Battelle Energy Alliance, LLC All Rights Reserved.
from collections.abc import Iterator
import copy
import io
from pathlib import Path
import re

import pytest
import os

import montepy
from montepy.data_inputs import material, volume
from montepy.input_parser.mcnp_input import (
    Input,
    Jump,
    Message,
    Title,
)
from montepy.exceptions import *
from montepy.particle import Particle
import numpy as np

from tests import constants


@pytest.fixture(scope="module", params=[True, False])
def simple_problem(request):
    # jit_parse flag for the problem instance
    return montepy.read_input(
        os.path.join("tests", "inputs", "test.imcnp"),
        jit_parse=request.param,
    )


@pytest.fixture(scope="module", params=[True, False])
def importance_problem(request):
    return montepy.read_input(
        os.path.join("tests", "inputs", "test_importance.imcnp"),
        jit_parse=request.param,
    )


@pytest.fixture(scope="module", params=[True, False])
def universe_problem(request):
    return montepy.read_input(
        os.path.join("tests", "inputs", "test_universe.imcnp"),
        jit_parse=request.param,
    )


@pytest.fixture(scope="module", params=[True, False])
def data_universe_problem(request):
    return montepy.read_input(
        os.path.join("tests", "inputs", "test_universe_data.imcnp"),
        jit_parse=request.param,
    )


def test_original_input(simple_problem):
    cell_order = [Message, Title] + [Input] * 69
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


# TODO formalize this or see if this is covered by other tests.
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


def test_data_card_parsing(simple_problem):
    simple_problem = copy.deepcopy(simple_problem)
    M = material.Material
    V = volume.Volume
    inputs = [
        M,
        M,
        M,
        montepy.ThermalScatteringLaw,
        "FC1 SURFACE CURRENT",
        "F1:N,P",
        "FC2 AVERAGE SURFACE FLUX",
        "F2:P",
        "FC4  2-GROUP FLUX",
        "F4:N",
        "E4",
        "FM4",
        "F6:P",
        "F7",
        "KSRC",
        "KCODE",
        "PHYS:P",
        "MODE",
        V,
    ]
    for gold_input, data_input in zip(inputs, simple_problem.data_inputs):
        if isinstance(gold_input, str):
            assert data_input.classifier.format().upper().rstrip() == gold_input
        else:
            assert isinstance(data_input, gold_input)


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


def test_read_card_recursion():
    problem = montepy.read_input("tests/inputs/testReadRec1.imcnp")
    assert len(problem.cells) == 1
    assert len(problem.surfaces) == 1
    assert montepy.particle.Particle.PHOTON in problem.mode


def test_problem_str(simple_problem):
    simple_problem = copy.deepcopy(simple_problem)
    output = str(simple_problem)
    assert "MCNP problem for: tests/inputs/test.imcnp" in output


def _user_facing_objects(problem: montepy.MCNP_Problem) -> Iterator[object]:
    """Yield a problem's user-facing objects: the problem, its top-level
    members, every collection and its members, the data-block inputs, and the
    cell-block modifiers."""
    yield problem
    # top-level objects a user can print directly (``message`` may be ``None``)
    for obj in (problem.input_file, problem.message, problem.title, problem.mode):
        if obj is not None:
            yield obj
    for collection in (
        problem.cells,
        problem.surfaces,
        problem.materials,
        problem.universes,
        problem.transforms,
    ):
        yield collection
        yield from collection
    # data-block inputs, e.g. ``Volume``, ``Mode`` (see the original report)
    yield from problem.data_inputs
    # cell-block modifier objects
    for cell in problem.cells:
        yield cell.geometry
        yield cell.leading_comments
        yield from (
            getattr(cell, attr) for attr, _ in cell._INPUTS_TO_PROPERTY.values()
        )


def _assert_str_and_repr_do_not_raise(problem):
    """str and repr of user-facing objects must never raise (#152).

    Some attributes are not populated in every context (e.g. a Volume in
    the data block), which used to make __repr__ raise AttributeError.
    """
    for obj in _user_facing_objects(problem):
        for func in (str, repr):
            # an empty string is a valid result; the requirement is "never raises"
            assert isinstance(func(obj), str)


def test_str_and_repr_do_not_raise_simple(simple_problem):
    _assert_str_and_repr_do_not_raise(simple_problem)


def test_str_and_repr_do_not_raise_importance(importance_problem):
    _assert_str_and_repr_do_not_raise(importance_problem)


def test_str_and_repr_do_not_raise_universe(universe_problem):
    _assert_str_and_repr_do_not_raise(universe_problem)


def test_str_and_repr_do_not_raise_data_universe(data_universe_problem):
    _assert_str_and_repr_do_not_raise(data_universe_problem)


def test_write_to_file(simple_problem):
    out = "foo.imcnp"
    simple_problem = copy.deepcopy(simple_problem)
    # Detect jit mode from the fixture: JIT objects are not yet fully_parsed.
    # Re-read with the same mode so trailing-comment placement is consistent.
    use_jit = not simple_problem.data_inputs[0].fully_parsed
    try:
        problem = copy.deepcopy(simple_problem)
        problem.write_to_file(out)
        with open(out, "r") as fh:
            for line in fh:
                print(line.rstrip())
        test_problem = montepy.read_input(out, jit_parse=use_jit)
        for i, cell in enumerate(simple_problem.cells):
            num = cell.number
            assert num == test_problem.cells[num].number
            for attr in {"universe", "volume"}:
                print(f"testing the attribute: {attr}")
                gold = getattr(simple_problem.cells[num], attr)
                test = getattr(test_problem.cells[num], attr)
                if attr in {"universe"} and gold is not None:
                    gold, test = (gold.number, test.number)
                assert gold == test
        for i, surf in enumerate(simple_problem.surfaces):
            num = surf.number
            assert surf.number == test_problem.surfaces[num].number
        for i, data in enumerate(simple_problem.data_inputs):
            if isinstance(data, material.Material):
                assert data.number == test_problem.data_inputs[i].number
                if data.thermal_scattering is not None:
                    assert test_problem.data_inputs[i].thermal_scattering is not None
            elif isinstance(data, volume.Volume):
                pass  # cell volumes verified in the cell loop above
            else:
                print("Rewritten data", data.data)
                print("Original input data", test_problem.data_inputs[i].data)
                assert str(data.data) == str(test_problem.data_inputs[i].data)
    finally:
        if os.path.exists(out):
            os.remove(out)


def test_cell_material_setter(simple_problem):
    simple_problem = copy.deepcopy(simple_problem)
    cell = copy.deepcopy(simple_problem.cells[1])
    mat = simple_problem.materials[2]
    cell.material = mat
    assert cell.material == mat
    cell.material = None
    assert cell.material is None
    with pytest.raises(TypeError):
        cell.material = 5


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


def test_problem_test_setter(simple_problem):
    problem = copy.deepcopy(simple_problem)
    sample_title = "This is a title"
    problem.title = sample_title
    assert problem.title.title == sample_title
    with pytest.raises(TypeError):
        problem.title = 5


def test_problem_children_adder(simple_problem):
    problem = copy.deepcopy(simple_problem)
    BT = montepy.input_parser.block_type.BlockType
    in_str = "5 SO 5.0"
    surf = montepy.surfaces.surface_builder.surface_builder(in_str)
    in_str = "M5 6000.70c 1.0"
    mat = montepy.data_inputs.material.Material(in_str)
    in_str = "TR1 0 0 1"
    transform = montepy.data_inputs.transform.Transform(in_str)
    surf.transform = transform
    cell_num = 1000
    cell = montepy.Cell()
    cell.material = mat
    cell.geometry = -surf
    cell.mass_density = 1.0
    cell.number = cell_num
    cell.universe = problem.universes[350]
    problem.cells.append(cell)
    assert surf in problem.surfaces
    assert mat in problem.materials
    assert mat in problem.data_inputs
    assert transform in problem.transforms
    assert transform in problem.data_inputs
    for cell_num in [1, cell_num]:
        print(cell_num)
        if cell_num == 1000:
            with pytest.warns(LineExpansionWarning):
                output = problem.cells[cell_num].format_for_mcnp_input((6, 2, 0))
        else:
            output = problem.cells[cell_num].format_for_mcnp_input((6, 2, 0))
        print(output)
        assert "U=350" in "\n".join(output).upper()


def test_children_adder_hidden_tr(simple_problem):
    problem = copy.deepcopy(simple_problem)
    in_str = "260 0 -1000 fill = 350 (1 0 0)"
    cell = montepy.Cell(in_str)
    cell.link_to_problem(problem)
    problem.cells.add(cell)
    assert cell.fill.transform not in problem.transforms
    # test blank _fill_transform
    in_str = "261 0 -1000 fill = 350"
    cell = montepy.Cell(in_str)
    cell.link_to_problem(problem)
    problem.cells.add(cell)


def test_problem_mcnp_version_setter(simple_problem):
    problem = copy.deepcopy(simple_problem)
    with pytest.raises(ValueError):
        problem.mcnp_version = (4, 5, 3)
    problem.mcnp_version = (6, 2, 5)
    assert problem.mcnp_version == (6, 2, 5)


def test_problem_duplicate_surface_remover():
    problem = montepy.read_input("tests/inputs/test_redundant_surf.imcnp")
    nums = list(problem.surfaces.numbers)
    survivors = (
        nums[0:3] + nums[5:8] + [nums[9]] + nums[11:13] + [nums[13]] + [nums[-2]]
    )
    problem.remove_duplicate_surfaces(1e-4)
    assert list(problem.surfaces.numbers) == survivors
    cell_surf_answer = "-1 3 -6"
    assert cell_surf_answer in problem.cells[2].format_for_mcnp_input((6, 2, 0))[1]


def test_surface_periodic():
    problem = montepy.read_input("tests/inputs/test_surfaces.imcnp")
    periodic = problem.surfaces[2]
    surf = problem.surfaces[3]
    assert surf.periodic_surface == periodic
    assert "3 -2 PZ" in surf.format_for_mcnp_input((6, 2, 0))[0]
    surf.periodic_surface = problem.surfaces[3]
    assert surf.periodic_surface == problem.surfaces[3]
    del surf.periodic_surface
    assert surf.periodic_surface is None
    with pytest.raises(TypeError):
        surf.periodic_surface = 5


def test_surface_transform():
    problem = montepy.read_input("tests/inputs/test_surfaces.imcnp")
    surf = problem.surfaces[1]
    transform = problem.data_inputs[0]
    del surf.periodic_surface
    surf.transform = transform
    assert surf.transform == transform
    assert "1 1 SO" in surf.format_for_mcnp_input((6, 2, 0))[0]
    del surf.transform
    assert surf.transform is None
    assert "1 SO" in surf.format_for_mcnp_input((6, 2, 0))[0]
    with pytest.raises(TypeError):
        surf.transform = 5


def test_materials_setter(simple_problem):
    problem = copy.deepcopy(simple_problem)
    with pytest.raises(TypeError):
        problem.materials = 5
    with pytest.raises(TypeError):
        problem.materials = [5]
    size = len(problem.materials)
    problem.materials = list(problem.materials)
    assert len(problem.materials) == size
    problem.materials = problem.materials
    assert len(problem.materials) == size


def test_reverse_pointers(simple_problem):
    problem = copy.deepcopy(simple_problem)
    complements = list(problem.cells[99].cells_complementing_this)
    assert problem.cells[5] in complements
    assert len(complements) == 1
    cells = list(problem.materials[1].cells)
    assert problem.cells[1] in cells
    assert len(cells) == 1


def test_cells_complementing_this_skips_full_parse_of_non_referencing_cells():
    # Cell.cells_complementing_this used to scan every cell in the problem
    # and force a full parse of each one just to check its complements --
    # catastrophic for a problem with many still-JIT cells. It should now
    # pre-filter with a cheap raw-text search first, and only fully parse
    # cells that could plausibly match.
    problem = montepy.read_input("tests/inputs/test_tally.imcnp")
    c1, c2, c3 = problem.cells[1], problem.cells[2], problem.cells[3]
    assert not c1.fully_parsed and not c2.fully_parsed and not c3.fully_parsed

    found = {c.number for c in problem.cells[99].cells_complementing_this}

    assert not c1.fully_parsed and not c2.fully_parsed and not c3.fully_parsed
    assert found == {5}
    cells = list(problem.surfaces[1005].cells)
    assert problem.cells[2] in problem.surfaces[1005].cells
    assert len(cells) == 2


def test_surface_card_pass_through():
    problem = montepy.read_input("tests/inputs/test_surfaces.imcnp")
    surf = problem.surfaces[1]
    # Test input pass through
    answer = ["1 SO -5"]
    assert surf.format_for_mcnp_input((6, 2, 0)) == answer
    # Test changing periodic surface
    new_prob = copy.deepcopy(problem)
    surf = new_prob.surfaces[3]
    new_prob.surfaces[2].number = 5
    assert int(surf.format_for_mcnp_input((6, 2, 0))[0].split()[1]) == -5
    # Test changing transform
    new_prob = copy.deepcopy(problem)
    surf = new_prob.surfaces[4]
    surf.transform.number = 5
    assert int(surf.format_for_mcnp_input((6, 2, 0))[0].split()[1]) == 5
    # test changing surface constants
    new_prob = copy.deepcopy(problem)
    surf = new_prob.surfaces[4]
    surf.location = 2.5
    assert float(surf.format_for_mcnp_input((6, 2, 0))[0].split()[-1]) == 2.5


def test_surface_broken_link():
    with pytest.raises(montepy.exceptions.MalformedInputError):
        montepy.read_input("tests/inputs/test_broken_surf_link.imcnp", jit_parse=False)
    with pytest.raises(MalformedInputError):
        montepy.read_input(
            "tests/inputs/test_broken_transform_link.imcnp", jit_parse=False
        )


def test_material_broken_link():
    with pytest.raises(montepy.exceptions.BrokenObjectLinkError):
        problem = montepy.read_input(
            "tests/inputs/test_broken_mat_link.imcnp", jit_parse=False
        )


def test_cell_surf_broken_link():
    with pytest.raises(montepy.exceptions.BrokenObjectLinkError):
        problem = montepy.read_input(
            "tests/inputs/test_broken_cell_surf_link.imcnp", jit_parse=False
        )


def test_cell_complement_broken_link():
    with pytest.raises(montepy.exceptions.BrokenObjectLinkError):
        problem = montepy.read_input(
            "tests/inputs/test_broken_complement.imcnp", jit_parse=False
        )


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


def test_thermal_scattering_pass_through(simple_problem):
    problem = copy.deepcopy(simple_problem)
    mat = problem.materials[3]
    therm = mat.thermal_scattering
    mat.number = 5
    output = therm.format_for_mcnp_input((6, 2, 0))
    # Filter out comment lines
    output_filtered = [line for line in output if not line.startswith("C")]
    assert output_filtered == ["MT5 lwtr.23t h-zr.20t h/zr.28t"]


def test_cutting_comments_parse():
    problem = montepy.read_input("tests/inputs/breaking_comments.imcnp")
    comments = problem.cells[1].comments
    assert len(comments) == 3
    assert "this is a cutting comment" in list(comments)[2].contents
    comments = problem.materials[2].comments
    assert len(comments) == 2


def test_cutting_comments_print_no_mutate():
    problem = montepy.read_input("tests/inputs/breaking_comments.imcnp")
    cell = problem.cells[1]
    output = cell.format_for_mcnp_input((6, 2, 0))
    assert len(output) == 5
    assert "c this is a cutting comment" == output[3]
    material2 = problem.materials[2]
    output = material2.format_for_mcnp_input((6, 2, 0))
    assert len(output) == 5
    assert "c          26057.80c        2.12" == output[3]


def test_cutting_comments_print_mutate():
    problem = montepy.read_input("tests/inputs/breaking_comments.imcnp")
    cell = problem.cells[1]
    cell.number = 8
    output = cell.format_for_mcnp_input((6, 2, 0))
    print(output)
    assert len(output) == 5
    assert "c this is a cutting comment" == output[3]
    material2 = problem.materials[2]
    material2.number = 5
    output = material2.format_for_mcnp_input((6, 2, 0))
    print(output)
    assert len(output) == 5
    assert "c          26057.80c        2.12" == output[3]


def test_comments_setter(simple_problem):
    simple_problem = copy.deepcopy(simple_problem)
    cell = copy.deepcopy(simple_problem.cells[1])
    comment = simple_problem.surfaces[1000].comments[0]
    cell.leading_comments = [comment]
    assert cell.comments[0] == comment
    cell.leading_comments = comment
    assert cell.comments[0] == comment
    with pytest.raises(TypeError):
        cell.leading_comments = [5]
    with pytest.raises(TypeError):
        cell.leading_comments = 5


def test_comments_setter_multiple_comments(simple_problem):
    cell = copy.deepcopy(simple_problem.cells[1])
    comment = simple_problem.surfaces[1000].comments[0]
    comments = [comment, copy.deepcopy(comment)]
    cell.leading_comments = comments
    assert len(cell.leading_comments) == 2
    assert [comment.contents for comment in cell.leading_comments] == [
        comment.contents for comment in comments
    ]


def test_object_comments_are_collection(simple_problem):
    cell = simple_problem.cells[1]
    assert isinstance(cell.comments, montepy.CommentCollection)
    assert isinstance(cell.leading_comments, montepy.CommentCollection)
    # an object can be found by its comment text (#185)
    assert "hidden vertical" in cell.comments
    assert "not actually in there" not in cell.comments
    # both search pattern types work against an object's comments
    assert len(cell.comments.search("hidden")) == 1
    assert len(cell.comments.search(re.compile(r"(?i)HIDDEN"))) == 1


def test_object_search(simple_problem):
    assert simple_problem.cells[3].search("1005")
    assert not simple_problem.cells[3].search("9999")
    # An object made from scratch has no input text to search.
    assert not montepy.Cell(number=1).search("1")


def test_problem_linker():
    cell = montepy.Cell()
    with pytest.raises(TypeError):
        cell.link_to_problem(5)


def test_importance_parsing(importance_problem, simple_problem):
    importance_problem = copy.deepcopy(importance_problem)
    simple_problem = copy.deepcopy(simple_problem)
    cell = importance_problem.cells[1]
    assert cell.importance.neutron == 1.0
    assert cell.importance.photon == 1.0
    assert cell.importance.electron == 0.0
    cell = simple_problem.cells[1]
    assert cell.importance.neutron == 1.0
    assert cell.importance.photon == 1.0


def test_importance_format_unmutated(importance_problem):
    importance_problem = copy.deepcopy(importance_problem)
    imp = importance_problem.cells._importance
    output = imp.format_for_mcnp_input((6, 2, 0))
    print(output)
    assert len(output) == 4
    assert "imp:n,p 1 1 1r 0 3" == output[1]
    assert "imp:e   0 2r 1 r" == output[3]


def test_importance_format_mutated(importance_problem):
    problem = copy.deepcopy(importance_problem)
    imp = problem.cells._importance
    problem.cells[1].importance.neutron = 0.5
    with pytest.warns(LineExpansionWarning):
        output = imp.format_for_mcnp_input((6, 2, 0))
    print(output)
    # the comment trails imp:n,p, so it must only appear once, before imp:e (#1048)
    assert len(output) == 5
    assert "imp:n 0.5 1 1r 0 3" in output
    assert output.count("c special comment related to #520") == 1
    assert "c special comment related to #520" == output[3]
    assert "imp:e   0 2r 1 r" == output[4]


def test_importance_write_unmutated(importance_problem):
    fh = io.StringIO()
    problem = copy.deepcopy(importance_problem)
    problem.write_problem(fh)
    found_np = False
    found_e = False
    fh.seek(0)
    for line in fh.readlines():
        print(line.rstrip())
        if "imp:n,p 1" in line:
            found_np = True
        elif "imp:e   0 2r 1 r" in line:
            found_e = True
    assert found_np
    assert found_e
    fh.close()


def test_importance_write_mutated(importance_problem):
    fh = io.StringIO()
    problem = copy.deepcopy(importance_problem)
    problem.cells[1].importance.neutron = 0.5
    with pytest.warns(LineExpansionWarning):
        problem.write_problem(fh)
    found_n = False
    found_e = False
    fh.seek(0)
    for line in fh.readlines():
        print(line.rstrip())
        if "imp:n 0.5" in line:
            found_n = True
        elif "imp:e   0 2r 1 r" in line:
            found_e = True
    assert found_n
    assert found_e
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


def test_set_mode(importance_problem):
    problem = copy.deepcopy(importance_problem)
    problem.set_mode("e p")
    particles = {Particle.ELECTRON, Particle.PHOTON}
    assert len(problem.mode) == 2
    for part in particles:
        assert part in problem.mode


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


def test_check_volume_calculated(simple_problem):
    simple_problem = copy.deepcopy(simple_problem)
    assert not simple_problem.cells[1].volume_mcnp_calc


def test_redundant_volume():
    with pytest.raises(montepy.exceptions.MalformedInputError):
        montepy.read_input(os.path.join("tests", "inputs", "test_vol_redundant.imcnp"))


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


def test_cell_multi_volume():
    in_str = "1 0 -1 VOL=1 VOL 5"
    with pytest.raises(ValueError):
        montepy.Cell(
            Input([in_str], montepy.input_parser.block_type.BlockType.CELL),
            jit_parse=False,
        )


def test_universe_cell_parsing(simple_problem):
    simple_problem = copy.deepcopy(simple_problem)
    answers = [350] + [0] * 4
    for cell, answer in zip(simple_problem.cells, answers):
        print(cell, answer)
        assert cell.universe.number == answer


def test_universe_fill_data_parsing(data_universe_problem):
    problem = copy.deepcopy(data_universe_problem)
    answers = [350, 0, 0, 1]
    for cell, answer in zip(problem.cells, answers):
        print(cell, answer)
        assert cell.universe.number == answer
    for cell in problem.cells:
        print(cell)
        if cell.number != 99:
            assert not cell.not_truncated
        else:
            assert cell.not_truncated
    assert problem.cells[99].not_truncated
    answers = [None, None, 350, None, None]
    for cell, answer in zip(problem.cells, answers):
        print(cell.number, cell.fill.universe, answer)
        if answer is None:
            assert cell.fill.universe is None
        else:
            assert cell.fill.universe.number == answer


def test_universe_cells1(data_universe_problem):
    problem = copy.deepcopy(data_universe_problem)
    answers = {350: [1], 0: [2, 3, 5], 1: [99]}
    for uni_number, cell_answers in answers.items():
        for cell, answer in zip(problem.universes[uni_number].cells, cell_answers):
            assert cell.number == answer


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


def test_universe_setter(simple_problem):
    problem = copy.deepcopy(simple_problem)
    universe = problem.universes[350]
    cell = problem.cells[3]
    cell.universe = universe
    assert cell.universe == universe
    assert cell.universe.number == 350
    with pytest.raises(TypeError):
        cell.universe = 5


def test_universe_cell_formatter(simple_problem):
    problem = copy.deepcopy(simple_problem)
    universe = problem.universes[350]
    cell = problem.cells[3]
    cell.universe = universe
    cell.not_truncated = True
    with pytest.warns(LineExpansionWarning):
        output = cell.format_for_mcnp_input((6, 2, 0))
    assert "U=-350" in " ".join(output)


def test_universe_data_formatter(data_universe_problem):
    problem = copy.deepcopy(data_universe_problem)
    # test unmutated
    output = problem.cells._universe.format_for_mcnp_input((6, 2, 0))
    print(output)
    assert "u 350 2J -1 J" in [line.rstrip() for line in output]
    universe = problem.universes[350]
    # test mutated
    cell = problem.cells[3]
    cell.universe = universe
    cell.not_truncated = True
    with pytest.warns(LineExpansionWarning):
        output = problem.cells._universe.format_for_mcnp_input((6, 2, 0))
    print(output)
    assert "u 350 J -350 -1 J" in [line.rstrip() for line in output]
    # test appending a new mutated cell
    new_cell = cell.clone()
    new_cell.number = 1000
    new_cell.universe = universe
    new_cell.not_truncated = False
    problem.cells.append(new_cell)
    with pytest.warns(LineExpansionWarning):
        output = problem.cells._universe.format_for_mcnp_input((6, 2, 0))
    print(output)
    assert "u 350 J -350 -1 J 350 " in output
    # test appending a new UNmutated cell
    problem = copy.deepcopy(data_universe_problem)
    cell = problem.cells[3]
    new_cell = cell.clone()
    new_cell.number = 1000
    new_cell.universe = universe
    new_cell.not_truncated = False
    # lazily implement pulling cell in from other model
    problem.cells.append(new_cell)
    with pytest.warns(LineExpansionWarning):
        output = problem.cells._universe.format_for_mcnp_input((6, 2, 0))
    print(output)
    assert "u 350 2J -1 J 350 " in output


def test_universe_number_collision():
    problem = montepy.read_input(
        os.path.join("tests", "inputs", "test_universe_data.imcnp")
    )
    with pytest.raises(montepy.exceptions.NumberConflictError):
        problem.universes[0].number = 350

    with pytest.raises(montepy.exceptions.NumberConflictError):
        problem.universes[350].number = 0


def test_universe_repr(simple_problem):
    uni = simple_problem.universes[0]
    output = repr(uni)
    assert "number=0" in output


def test_lattice_format_data(simple_problem):
    problem = copy.deepcopy(simple_problem)
    cells = problem.cells
    cells[1].lattice_type = 1
    cells[99].lattice_type = 2
    problem.print_in_data_block["lat"] = True
    answer = "LAT 1 2J 2"
    output = cells._lattice.format_for_mcnp_input((6, 2, 0))
    assert answer in output[0]


def test_lattice_push_to_cells(simple_problem):
    problem = copy.deepcopy(simple_problem)
    lattices = [1, 2, Jump(), Jump()]
    lattice_str = "Lat " + " ".join(list(map(str, lattices)))
    lattice = montepy.data_inputs.lattice_input.LatticeInput(lattice_str)
    lattice.link_to_problem(problem)
    lattice.push_to_cells()
    for cell, answer in zip(problem.cells, lattices):
        print(cell.number, answer)
        if isinstance(answer, int):
            assert cell.lattice_type.value == answer
        else:
            assert cell.lattice_type is None


def test_universe_problem_parsing(universe_problem):
    problem = copy.deepcopy(universe_problem)
    universes = {1: 1, 11: 11}
    for cell in problem.cells:
        assert cell.universe.number == universes.get(cell.number, 0)


def test_importance_end_repeat(universe_problem):
    problem = copy.deepcopy(universe_problem)
    for cell in problem.cells:
        if cell.number in {99, 5}:
            cell.importance.photon = 1.0
        else:
            cell.importance.photon = 0.0
    problem.print_in_data_block["IMP"] = True
    output = problem.cells._importance.format_for_mcnp_input((6, 2, 0))
    # OG value was 0.5 so 0.0 is correct.
    assert "imp:p 0 0.0" in output


def test_fill_parsing(universe_problem):
    problem = copy.deepcopy(universe_problem)
    answers = [None, np.array([[[1], [0]], [[1], [0]]]), None, 1, 1]
    for cell, answer in zip(problem.cells, answers):
        if answer is None:
            assert cell.fill.universe is None
        elif isinstance(answer, np.ndarray):
            assert cell.fill.multiple_universes
            assert (cell.fill.min_index == np.array([0.0, 0.0, 0.0])).all()
            assert (cell.fill.max_index == np.array([1.0, 1.0, 0.0])).all()
            assert cell.fill.universes[0][0][0].number == answer[0][0][0]
            assert cell.fill.universes[1][1][0].number == answer[1][1][0]
            assert cell.fill.transform is problem.transforms[5]
        else:
            assert cell.fill.universe.number == answer


def test_fill_transform_setter(universe_problem):
    problem = copy.deepcopy(universe_problem)
    transform = problem.transforms[5]
    cell = problem.cells[5]
    cell.fill.transform = transform
    assert cell.fill.transform == transform
    assert not cell.fill.hidden_transform
    cell.fill.transform = None
    assert cell.fill.transform is None
    with pytest.raises(TypeError):
        cell.fill.transform = "hi"
    cell.fill.transform = transform
    del cell.fill.transform
    assert cell.fill.transform is None


def test_fill_toggle_degrees_keeps_one_modifier(universe_problem):
    problem = copy.deepcopy(universe_problem)
    fill = problem.cells[5].fill
    for _ in range(2):
        fill.transform.is_in_degrees = True
        assert fill.format_for_mcnp_input((6, 2, 0))[0].startswith("*fill=")
        fill.transform.is_in_degrees = False
        assert fill.format_for_mcnp_input((6, 2, 0))[0].startswith("fill=")
    assert fill._tree["classifier"].modifier.value == ""


def test_fill_cell_format(simple_problem, universe_problem):
    problem = copy.deepcopy(universe_problem)
    fill = problem.cells[5].fill
    output = fill.format_for_mcnp_input((6, 2, 0))
    answer = "fill=1 (1 0.0 0.0)"
    assert output[0] == answer
    # test *fill
    fill.transform.is_in_degrees = True
    output = fill.format_for_mcnp_input((6, 2, 0))
    answer = "*fill=1 (1 0.0 0.0)"
    assert output[0] == answer
    # test changing the transform
    fill.transform.displacement_vector[0] = 2.0
    output = fill.format_for_mcnp_input((6, 2, 0))
    assert output[0] == "*fill=1 (2 0.0 0.0)"
    # test without transform
    fill.transform = None
    answer = "fill=1 "
    output = fill.format_for_mcnp_input((6, 2, 0))
    assert output[0] == answer
    # test with no fill
    fill.universe = None
    output = fill.format_for_mcnp_input((6, 2, 0))
    assert len(output) == 0
    # test with complex universe lattice fill
    fill = problem.cells[2].fill
    output = fill.format_for_mcnp_input((6, 2, 0))
    answers = ["fill= 0:1 0:1 0:0 1 0 1 (5)"]
    assert output == answers
    problem.print_in_data_block["FILL"] = True
    # test that complex fill is not printed in data block
    with pytest.raises(ValueError):
        problem.cells._fill.format_for_mcnp_input((6, 2, 0))
    problem = copy.deepcopy(simple_problem)
    problem.cells[5].fill.transform = None
    problem.print_in_data_block["FILL"] = True
    output = problem.cells._fill.format_for_mcnp_input((6, 2, 0))
    assert output == ["FILL 4J 350 "]


def test_universe_cells_claim(universe_problem):
    problem = copy.deepcopy(universe_problem)
    universe = problem.universes[1]
    universe.claim(problem.cells[2])
    assert problem.cells[2].universe == universe
    universe.claim(list(problem.cells[1:5]))
    for cell in problem.cells[1:5]:
        assert cell.universe is universe
    universe = montepy.Universe(5)
    problem.universes.append(universe)
    universe.claim(problem.cells)
    for cell in problem.cells:
        assert cell.universe == universe
    with pytest.raises(TypeError):
        universe.claim("hi")
    with pytest.raises(TypeError):
        universe.claim(["hi"])


def test_universe_cells2(universe_problem):
    problem = copy.deepcopy(universe_problem)
    answers = [1]
    universe = problem.universes[1]
    assert len(answers) == len(list(universe.cells))
    for cell, answer in zip(universe.cells, answers):
        assert cell.number == answer


def test_data_print_control_str(simple_problem):
    assert (
        str(simple_problem.print_in_data_block)
        == "Print data in data block: {'vol': True, 'imp': False, 'u': False, 'lat': False, 'fill': False}"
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


def test_importance_rewrite(simple_problem):
    out_file = "test_import_data_1"
    problem = copy.deepcopy(simple_problem)
    problem.print_in_data_block["imp"] = True
    try:
        problem.write_problem(out_file)
        problem = montepy.read_input(out_file)
        os.remove(out_file)
        problem.print_in_data_block["imp"] = False
        problem.write_problem(out_file)
        found_n = False
        found_p = False
        found_vol = False
        with open(out_file, "r") as fh:
            for line in fh:
                print(line.rstrip())
                if "IMP:N 1 2R" in line:
                    found_n = True
                if "IMP:P 1 0.5" in line:
                    found_p = True
                if "vol NO 2J 1 1.5 J" in line:
                    found_vol = True
        assert not found_n
        assert not found_p
        assert found_vol
    finally:
        try:
            os.remove(out_file)
        except FileNotFoundError:
            pass


def test_parsing_error():
    in_file = os.path.join("tests", "inputs", "test_bad_syntax.imcnp")
    with pytest.raises(montepy.exceptions.ParsingError):
        problem = montepy.read_input(in_file, jit_parse=False)


def test_leading_comments(simple_problem):
    cell = copy.deepcopy(simple_problem.cells[1])
    leading_comments = cell.leading_comments
    assert "cells" in leading_comments[0].contents
    del cell.leading_comments
    assert not cell.leading_comments
    cell.leading_comments = leading_comments[0:1]
    assert "cells" in cell.leading_comments[0].contents
    assert len(cell.leading_comments) == 1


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


def test_alternate_encoding():
    with pytest.raises(UnicodeDecodeError):
        montepy.read_input(
            os.path.join("tests", "inputs", "bad_encoding.imcnp"), replace=False
        )
    montepy.read_input(
        os.path.join("tests", "inputs", "bad_encoding.imcnp"), replace=True
    )


"""
file_path: {line_number (0-indexed): flag}

Flags: 
    0: skip line in both files
    1: skip line in output file
    2+: skip line in gold file
"""
_SKIP_LINES = {
    # I don't care about the edge case of shortcuts in a material def.
    # Also technically this file's importance is invalid, but a good test of defaults,
    # allow expansion
    "tests/inputs/test_complement_edge.imcnp": {2: 0, 6: 0, 15: 0, 37: 0, 38: 0, 39: 0},
}


@pytest.mark.parametrize(
    "file",
    set((Path("tests") / "inputs").iterdir())
    - {
        Path("tests")
        / "inputs"
        / p  #                           Skip complexity of read
        for p in constants.BAD_INPUTS
        | constants.IGNORE_FILES
        | {"testRead.imcnp", "readEdgeCase.imcnp"}
    },
)
def test_read_write_cycle(file):
    """
    Warning: this test is a Rube Goldberg machine of edge cases.

    Please ask @micahgale before modifying it.
    """
    print(f"Testing against {file} *********************")
    if ".swp" in file.suffixes:
        return
    problem = montepy.read_input(file)
    SKIPPERS = _SKIP_LINES.get(str(file), {})
    fh = io.StringIO()
    # make string unclosable to keep open after reading.
    fh.close = lambda: None
    problem.write_problem(fh)
    fh.seek(0)
    lines = [line.rstrip() for line in fh]
    [print(line) for line in lines]
    fh.seek(0)
    # test valid syntax
    new_problem = montepy.read_input(fh)
    # verify lines are similar
    with open(file, "r") as gold_fh:
        gold_fh_iter = iter(gold_fh)
        lines_iter = iter(lines)
        for i, (gold_line, new_line) in enumerate(zip(gold_fh_iter, lines_iter)):
            if i in SKIPPERS:
                # True means skip new file line
                if SKIPPERS[i] == 1:
                    new_line = next(lines_iter)
                elif SKIPPERS[i] == 0:
                    continue
                else:
                    gold_line = next(gold_fh_iter)
            # edge case override for not fixing #527.
            if str(file) == "tests/inputs/test_interp_edge.imcnp" and i == 1:
                assert (
                    new_line == "10214   0    (1  2I 4 )"
                    or new_line == gold_line.rstrip().expandtabs(8)
                )
                continue
            try:
                assert new_line == gold_line.rstrip().expandtabs(
                    8
                ), f"line {i} is not matching"
            except AssertionError as e:
                # handle case of making importance explicit
                if "IMP:n=0.0" in new_line:
                    assert (
                        new_line.replace("IMP:n=0.0", "").rstrip() == gold_line.rstrip()
                    )
                else:
                    raise e


def test_arbitrary_parse(simple_problem):
    simple_problem = simple_problem.clone()
    for append in [False, True]:
        cell = simple_problem.parse("20 0 -1005", append)
        assert (cell in simple_problem.cells) == append
        assert cell.number == 20
        assert cell.surfaces[1005] in simple_problem.surfaces
        surf = simple_problem.parse("5 SO 7.5", append)
        assert (surf in simple_problem.surfaces) == append
        assert surf.number == 5
        mat = simple_problem.parse("m123 1001.80c 1.0 8016.80c 2.0", append)
        assert (mat in simple_problem.materials) == append
        assert (mat in simple_problem.data_inputs) == append
        assert mat.number == 123
        transform = simple_problem.parse("tr25 0 0 1", append)
        assert (transform in simple_problem.transforms) == append
        with pytest.raises(ParsingError):
            simple_problem.parse("123 hello this is invalid")
        with pytest.raises(ParsingError):
            simple_problem.parse("hello this is invalid")


def test_volume_setter(simple_problem):
    cell = simple_problem.cells[1]
    cell.volume = 10
    assert cell.volume == pytest.approx(10.0)
    with pytest.raises(TypeError):
        cell.volume = "hi"
    with pytest.raises(ValueError):
        cell.volume = -1


def test_problem_jit_parse():
    problem = montepy.read_input(Path("tests") / "inputs" / "test.imcnp")
    for objects in (problem.cells, problem.surfaces, problem.data_inputs):
        for obj in objects:
            assert not obj.fully_parsed


# based on #1048
def test_duplicate_importance_trailing_comment(importance_problem):
    problem = copy.deepcopy(importance_problem)
    imp = problem.cells._importance
    comment = "c special comment related to #520"
    problem.cells[1].importance.neutron = 0.5
    assert imp.mcnp_str().count(comment) == 1
