# Copyright 2026, Battelle Energy Alliance, LLC All Rights Reserved.


import copy
import pytest
import os
import montepy
from montepy.exceptions import *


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


def test_surface_broken_link():
    with pytest.raises(montepy.exceptions.MalformedInputError):
        montepy.read_input("tests/inputs/test_broken_surf_link.imcnp", jit_parse=False)
    with pytest.raises(MalformedInputError):
        montepy.read_input(
            "tests/inputs/test_broken_transform_link.imcnp", jit_parse=False
        )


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


def test_material_broken_link():
    with pytest.raises(montepy.exceptions.BrokenObjectLinkError):
        problem = montepy.read_input(
            "tests/inputs/test_broken_mat_link.imcnp", jit_parse=False
        )


@pytest.fixture(scope="module", params=[True, False])
def simple_problem(request):
    # jit_parse flag for the problem instance
    return montepy.read_input(
        os.path.join("tests", "inputs", "test.imcnp"),
        jit_parse=request.param,
    )


def test_surface_type_generators_filter_by_type():
    problem = montepy.read_input(os.path.join("tests", "inputs", "test.imcnp"))
    surfaces = problem.surfaces
    assert len(surfaces) > 0
    for surf in surfaces:
        getter = getattr(surfaces, surf.surface_type.name.lower())
        assert surf in list(getter)
        assert all(s.surface_type == surf.surface_type for s in getter)
