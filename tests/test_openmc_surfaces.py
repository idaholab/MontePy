# Copyright 2026, Battelle Energy Alliance, LLC All Rights Reserved.
import pytest
import openmc
import openmc.model
import montepy
from montepy.carlo.geometry import _pair_periodic_surfaces
from montepy.carlo.surface_objects import surface_from_openmc


@pytest.fixture(autouse=True)
def reset_openmc_ids():
    """Free OpenMC IDs so reused IDs do not raise IDWarning, which pytest treats as an error."""
    openmc.reset_auto_ids()


_BASE_KWARGS = {"x0": 1.0, "y0": 2.0, "z0": 3.0}


class TestSurfaceFromOpenmc:

    @pytest.mark.parametrize(
        "omc_class, kwargs, monte_class, constants",
        [
            (openmc.XPlane, {"x0": 1.5}, montepy.XPlane, [1.5]),
            (openmc.YPlane, {"y0": -1.5}, montepy.YPlane, [-1.5]),
            (openmc.ZPlane, {"z0": 2.5}, montepy.ZPlane, [2.5]),
            (
                openmc.Plane,
                {"a": 1.0, "b": 2.0, "c": 3.0, "d": 4.0},
                montepy.GeneralPlane,
                [1.0, 2.0, 3.0, 4.0],
            ),
            (openmc.XCylinder, {"r": 2.0}, montepy.XCylinder, [2.0]),
            (openmc.YCylinder, {"r": 2.0}, montepy.YCylinder, [2.0]),
            (openmc.ZCylinder, {"r": 2.0}, montepy.ZCylinder, [2.0]),
            (
                openmc.XCylinder,
                {"y0": 1.0, "r": 2.0},
                montepy.XCylinderParAxis,
                [1.0, 0.0, 2.0],
            ),
            (
                openmc.YCylinder,
                {"z0": 1.0, "r": 2.0},
                montepy.YCylinderParAxis,
                [0.0, 1.0, 2.0],
            ),
            (
                openmc.ZCylinder,
                {"x0": 1.0, "y0": -1.0, "r": 2.0},
                montepy.ZCylinderParAxis,
                [1.0, -1.0, 2.0],
            ),
            (openmc.Sphere, {"r": 3.0}, montepy.SphereAtOrigin, [3.0]),
            (openmc.Sphere, {"x0": 1.0, "r": 3.0}, montepy.XSphere, [1.0, 3.0]),
            (openmc.Sphere, {"y0": 1.0, "r": 3.0}, montepy.YSphere, [1.0, 3.0]),
            (openmc.Sphere, {"z0": 1.0, "r": 3.0}, montepy.ZSphere, [1.0, 3.0]),
            (
                openmc.Sphere,
                {**_BASE_KWARGS, "r": 4.0},
                montepy.GeneralSphere,
                [1.0, 2.0, 3.0, 4.0],
            ),
            (openmc.XCone, {"x0": 1.0, "r2": 0.25}, montepy.XCone, [1.0, 0.25]),
            (openmc.YCone, {"y0": 1.0, "r2": 0.25}, montepy.YCone, [1.0, 0.25]),
            (openmc.ZCone, {"z0": 1.0, "r2": 0.25}, montepy.ZCone, [1.0, 0.25]),
            (
                openmc.XCone,
                {**_BASE_KWARGS, "r2": 0.25},
                montepy.XConeParAxis,
                [1.0, 2.0, 3.0, 0.25],
            ),
            (
                openmc.YCone,
                {**_BASE_KWARGS, "r2": 0.25},
                montepy.YConeParAxis,
                [1.0, 2.0, 3.0, 0.25],
            ),
            (
                openmc.ZCone,
                {**_BASE_KWARGS, "r2": 0.25},
                montepy.ZConeParAxis,
                [1.0, 2.0, 3.0, 0.25],
            ),
            (
                openmc.XTorus,
                {**_BASE_KWARGS, "a": 5.0, "b": 1.0, "c": 2.0},
                montepy.XTorus,
                [1, 2, 3, 5, 1, 2],
            ),
            (
                openmc.YTorus,
                {**_BASE_KWARGS, "a": 5.0, "b": 1.0, "c": 2.0},
                montepy.YTorus,
                [1, 2, 3, 5, 1, 2],
            ),
            (
                openmc.ZTorus,
                {**_BASE_KWARGS, "a": 5.0, "b": 1.0, "c": 2.0},
                montepy.ZTorus,
                [1, 2, 3, 5, 1, 2],
            ),
            (
                openmc.Quadric,
                dict(zip("abcdefghjk", range(1, 11))),
                montepy.GeneralQuadric,
                list(range(1, 11)),
            ),
        ],
    )
    def test_type_and_constants(_, omc_class, kwargs, monte_class, constants):
        omc_surf = omc_class(surface_id=7, **kwargs)
        surf = surface_from_openmc(omc_surf)
        assert type(surf) is monte_class
        assert surf.number == 7
        assert surf.surface_constants == pytest.approx(constants)

    @pytest.mark.parametrize(
        "omc_class, kwargs",
        [
            (openmc.Cylinder, {"r": 1.0, "dx": 1.0, "dy": 1.0, "dz": 0.0}),
            (openmc.Cone, {"r2": 0.25, "dx": 0.0, "dy": 1.0, "dz": 1.0}),
        ],
    )
    def test_general_to_gq(_, omc_class, kwargs):
        omc_surf = omc_class(**kwargs)
        surf = surface_from_openmc(omc_surf)
        assert type(surf) is montepy.GeneralQuadric
        assert surf.surface_constants == pytest.approx(
            list(omc_surf._get_base_coeffs())
        )

    def test_unsupported_type(_):
        class CustomPlane(openmc.XPlane):
            pass

        with pytest.raises(TypeError, match="no MCNP equivalent"):
            surface_from_openmc(CustomPlane(x0=1.0))

    @pytest.mark.parametrize(
        "boundary_type, reflecting, white",
        [
            ("transmission", False, False),
            ("vacuum", False, False),
            ("periodic", False, False),
            ("reflective", True, False),
            ("white", False, True),
        ],
    )
    def test_boundary_type(_, boundary_type, reflecting, white):
        surf = surface_from_openmc(openmc.XPlane(x0=1.0, boundary_type=boundary_type))
        assert surf.is_reflecting == reflecting
        assert surf.is_white_boundary == white

    @pytest.mark.parametrize("boundary_type", ["reflective", "periodic", "white"])
    def test_albedo_rejected(_, boundary_type):
        omc_surf = openmc.XPlane(x0=1.0, boundary_type=boundary_type, albedo=0.5)
        with pytest.raises(ValueError, match="albedo"):
            surface_from_openmc(omc_surf)

    @pytest.mark.parametrize("boundary_type", ["transmission", "vacuum"])
    def test_albedo_ignored(_, boundary_type):
        # OpenMC ignores albedo for these boundary types.
        surface_from_openmc(
            openmc.XPlane(x0=1.0, boundary_type=boundary_type, albedo=0.5)
        )

    @pytest.mark.parametrize(
        "omc_surf_factory",
        [
            lambda: openmc.ZCylinder(r=2.0, boundary_type="reflective"),
            lambda: openmc.Plane(a=3**-0.5, b=1.0, d=2.0, boundary_type="white"),
            lambda: openmc.Sphere(x0=1.0, y0=2.0, z0=3.0, r=4.0),
            lambda: openmc.Quadric(a=1.0, b=2.0, c=3.0, k=-4.0),
        ],
    )
    def test_mcnp_round_trip(_, omc_surf_factory):
        surf = surface_from_openmc(omc_surf_factory())
        parsed = montepy.surfaces.parse_surface(surf.mcnp_str())
        assert type(parsed) is type(surf)
        assert parsed.number == surf.number
        assert parsed.surface_constants == pytest.approx(
            surf.surface_constants, rel=1e-14
        )
        assert parsed.is_reflecting == surf.is_reflecting
        assert parsed.is_white_boundary == surf.is_white_boundary


def _pair(omc_surfs):
    surf_memo = {omc_surf.id: surface_from_openmc(omc_surf) for omc_surf in omc_surfs}
    periodics = {
        omc_surf.id: omc_surf
        for omc_surf in omc_surfs
        if omc_surf.boundary_type == "periodic"
    }
    _pair_periodic_surfaces(periodics, surf_memo)
    return surf_memo


def _assert_paired(surf_memo, omc1, omc2):
    assert surf_memo[omc1.id].periodic_surface is surf_memo[omc2.id]
    assert surf_memo[omc2.id].periodic_surface is surf_memo[omc1.id]


def _prism_surfaces(prism):
    return [getattr(prism, name) for name in prism._surface_names]


class TestPairPeriodicSurfaces:

    def test_no_periodics(_):
        omc_surfs = [
            openmc.XPlane(x0=-1.0, boundary_type="reflective"),
            openmc.XPlane(x0=1.0),
        ]
        surf_memo = _pair(omc_surfs)
        assert all(surf.periodic_surface is None for surf in surf_memo.values())

    def test_implicit_by_type(_):
        x_min = openmc.XPlane(x0=-1.0, boundary_type="periodic")
        x_max = openmc.XPlane(x0=+1.0, boundary_type="periodic")
        y_min = openmc.YPlane(y0=-1.0, boundary_type="periodic")
        y_max = openmc.YPlane(y0=+1.0, boundary_type="periodic")
        other = openmc.XPlane(x0=0.0)
        surf_memo = _pair([x_min, x_max, y_min, y_max, other])
        _assert_paired(surf_memo, x_min, x_max)
        _assert_paired(surf_memo, y_min, y_max)
        assert surf_memo[other.id].periodic_surface is None

    def test_explicit_and_implicit(_):
        x_min = openmc.XPlane(x0=-1.0, boundary_type="periodic")
        x_max = openmc.XPlane(x0=+1.0, boundary_type="periodic")
        x_min.periodic_surface = x_max
        y_min = openmc.YPlane(y0=-1.0, boundary_type="periodic")
        y_max = openmc.YPlane(y0=+1.0, boundary_type="periodic")
        surf_memo = _pair([x_min, x_max, y_min, y_max])
        _assert_paired(surf_memo, x_min, x_max)
        _assert_paired(surf_memo, y_min, y_max)

    @pytest.mark.parametrize("axis", ["x", "y", "z"])
    def test_rectangular_prism(_, axis):
        prism = openmc.model.RectangularPrism(
            2.0, 3.0, axis=axis, boundary_type="periodic"
        )
        surf_memo = _pair(_prism_surfaces(prism))
        _assert_paired(surf_memo, prism.min_x1, prism.max_x1)
        _assert_paired(surf_memo, prism.min_x2, prism.max_x2)

    def test_two_rectangular_prisms(_):
        prisms = [
            openmc.model.RectangularPrism(
                2.0, 2.0, origin=origin, boundary_type="periodic"
            )
            for origin in [(0.0, 0.0), (10.0, 10.0)]
        ]
        surf_memo = _pair([surf for prism in prisms for surf in _prism_surfaces(prism)])
        for prism in prisms:
            _assert_paired(surf_memo, prism.min_x1, prism.max_x1)
            _assert_paired(surf_memo, prism.min_x2, prism.max_x2)

    @pytest.mark.parametrize("orientation", ["x", "y"])
    def test_hexagonal_prism(_, orientation):
        prism = openmc.model.HexagonalPrism(
            1.0, orientation=orientation, boundary_type="periodic"
        )
        surf_memo = _pair(_prism_surfaces(prism))
        _assert_paired(surf_memo, prism.plane_min, prism.plane_max)
        _assert_paired(surf_memo, prism.upper_right, prism.lower_left)
        _assert_paired(surf_memo, prism.lower_right, prism.upper_left)

    def test_mcnp_round_trip(_):
        x_min = openmc.XPlane(x0=-1.0, boundary_type="periodic")
        x_max = openmc.XPlane(x0=+1.0, boundary_type="periodic")
        surf_memo = _pair([x_min, x_max])
        parsed = montepy.surfaces.parse_surface(surf_memo[x_min.id].mcnp_str())
        assert parsed.number == x_min.id
        assert parsed.old_periodic_surface == x_max.id

    @pytest.mark.parametrize("count", [1, 3])
    def test_unpaired_count(_, count):
        omc_surfs = [
            openmc.XPlane(x0=float(i), boundary_type="periodic") for i in range(count)
        ]
        with pytest.raises(ValueError, match="pairs of exactly 2"):
            _pair(omc_surfs)

    def test_not_plane(_):
        cylinder = openmc.ZCylinder(r=1.0, boundary_type="periodic")
        with pytest.raises(ValueError, match="must be planes"):
            _pair([cylinder])
