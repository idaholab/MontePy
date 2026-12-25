# Copyright 2026, Battelle Energy Alliance, LLC All Rights Reserved.


import copy
import pytest
import os
import montepy
from montepy.exceptions import *
from montepy.particle import Particle


def test_set_mode(importance_problem):
    problem = copy.deepcopy(importance_problem)
    problem.set_mode("e p")
    particles = {Particle.ELECTRON, Particle.PHOTON}
    assert len(problem.mode) == 2
    for part in particles:
        assert part in problem.mode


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
