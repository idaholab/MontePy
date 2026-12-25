# Copyright 2026, Battelle Energy Alliance, LLC All Rights Reserved.


import copy
import pytest
import os
import montepy
from montepy.exceptions import *


def test_surface_type_generators_filter_by_type_inline():
    problem = montepy.MCNP_Problem("")
    problem.surfaces.append(montepy.Surface("1 SO 5"))
    problem.surfaces.append(montepy.Surface("2 PZ 3"))
    problem.surfaces.append(montepy.Surface("3 SO 7"))
    sphere_numbers = sorted(s.number for s in problem.surfaces.so)
    assert sphere_numbers == [1, 3]
    assert [s.number for s in problem.surfaces.pz] == [2]
    assert list(problem.surfaces.cx) == []
