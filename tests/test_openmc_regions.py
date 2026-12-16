# Copyright 2026, Battelle Energy Alliance, LLC All Rights Reserved.
"""
AI Disclosure:
    Model:      Claude Opus 5.5
    Harness:    Claude Desktop
    Effort:     High
"""

import pytest
import openmc
import montepy
from montepy.carlo.geometry import region_from_openmc


@pytest.fixture(autouse=True)
def reset_openmc_ids():
    """Free OpenMC IDs so reused IDs do not raise IDWarning, which pytest treats as an error."""
    openmc.reset_auto_ids()


def _planes():
    omc_surfs = [openmc.ZPlane(z0=float(i), surface_id=i) for i in (1, 2, 3)]
    surf_memo = {}
    for omc_surf in omc_surfs:
        surf = montepy.ZPlane(number=omc_surf.id)
        surf.surface_constants = [omc_surf.z0]
        surf_memo[omc_surf.id] = surf
    return omc_surfs, surf_memo


@pytest.mark.parametrize(
    "build, expected",
    [
        (lambda a, b, c: -a, "-1"),
        (lambda a, b, c: +a, "1"),
        (lambda a, b, c: -a & +b, "-1 2"),
        (lambda a, b, c: -a | +b, "-1 : 2"),
        (lambda a, b, c: (-a | +b) & -c, "(-1 : 2) -3"),
        (lambda a, b, c: (-a & +b) | -c, "-1 2 : -3"),
        (lambda a, b, c: openmc.Complement(+a), "-1"),
        (lambda a, b, c: openmc.Complement(-a), "1"),
        (lambda a, b, c: openmc.Complement(openmc.Complement(+a)), "1"),
        (lambda a, b, c: openmc.Complement(-a & +b), "#(-1 2)"),
        (lambda a, b, c: openmc.Complement(-a | +b), "#(-1 : 2)"),
        (
            lambda a, b, c: openmc.Complement(openmc.Complement(-a & +b)),
            "-1 2",
        ),
        (lambda a, b, c: openmc.Intersection([+a]), "1"),
        (lambda a, b, c: openmc.Complement(openmc.Union([+a])), "-1"),
        (lambda a, b, c: -a & openmc.Complement(+b | -c), "-1 #(2 : -3)"),
    ],
)
def test_region_from_openmc(build, expected):
    omc_surfs, surf_memo = _planes()
    half_space = region_from_openmc(build(*omc_surfs), surf_memo)
    # MontePy pads some operators with two spaces, e.g., "-1  #(2 : -3)".
    assert " ".join(half_space.mcnp_str().split()) == expected


def test_uses_memo_surfaces():
    (a, b, c), surf_memo = _planes()
    half_space = region_from_openmc((-a | +b) & openmc.Complement(-c), surf_memo)
    assert [unit.divider for unit in half_space] == [
        surf_memo[1],
        surf_memo[2],
        surf_memo[3],
    ]


@pytest.mark.parametrize("region_class", [openmc.Intersection, openmc.Union])
def test_empty_rejected(region_class):
    _, surf_memo = _planes()
    with pytest.raises(ValueError, match="empty"):
        region_from_openmc(region_class([]), surf_memo)


def test_unsupported_type():
    _, surf_memo = _planes()
    with pytest.raises(TypeError, match="no MCNP equivalent"):
        region_from_openmc(object(), surf_memo)
