# Copyright 2026, Battelle Energy Alliance, LLC All Rights Reserved.
"""
Surface instances converted from OpenMC

AI Disclosure:
    Model:      Claude Opus 5.5
    Harness:    Claude Desktop
    Effort:     High
"""

import openmc
import montepy
from math import isclose

_BOUNDARY_FLAGS = {"reflective": "is_reflecting", "white": "is_white_boundary"}

# MontePy class for each OpenMC type; it takes the coefficients in OpenMC's ``_coeff_keys`` order.
_GENERAL = {
    openmc.XPlane: montepy.XPlane,
    openmc.YPlane: montepy.YPlane,
    openmc.ZPlane: montepy.ZPlane,
    openmc.Plane: montepy.GeneralPlane,
    openmc.XCylinder: montepy.XCylinderParAxis,
    openmc.YCylinder: montepy.YCylinderParAxis,
    openmc.ZCylinder: montepy.ZCylinderParAxis,
    openmc.Sphere: montepy.GeneralSphere,
    openmc.XCone: montepy.XConeParAxis,
    openmc.YCone: montepy.YConeParAxis,
    openmc.ZCone: montepy.ZConeParAxis,
    openmc.Quadric: montepy.GeneralQuadric,
    openmc.XTorus: montepy.XTorus,
    openmc.YTorus: montepy.YTorus,
    openmc.ZTorus: montepy.ZTorus,
}

# Shorter MCNP forms, tried in order, used when all the listed coefficients are zero.
# The remaining coefficients keep their ``_coeff_keys`` order.
_REDUCED = {
    openmc.XCylinder: {montepy.XCylinder: ("y0", "z0")},
    openmc.YCylinder: {montepy.YCylinder: ("x0", "z0")},
    openmc.ZCylinder: {montepy.ZCylinder: ("x0", "y0")},
    openmc.Sphere: {
        montepy.SphereAtOrigin: ("x0", "y0", "z0"),
        montepy.XSphere: ("y0", "z0"),
        montepy.YSphere: ("x0", "z0"),
        montepy.ZSphere: ("x0", "y0"),
    },
    openmc.XCone: {montepy.XCone: ("y0", "z0")},
    openmc.YCone: {montepy.YCone: ("x0", "z0")},
    openmc.ZCone: {montepy.ZCone: ("x0", "y0")},
}


def describe(omc_surf):
    desc = f"Surface {omc_surf.id}"
    if omc_surf.name:
        desc += f" ({omc_surf.name})"
    return desc


def _select(omc_surf):
    omc_type = type(omc_surf)
    keys = omc_surf._coeff_keys
    for target, zero_keys in _REDUCED.get(omc_type, {}).items():
        if all(getattr(omc_surf, k) == 0.0 for k in zero_keys):
            return target, [getattr(omc_surf, k) for k in keys if k not in zero_keys]
    if omc_type in _GENERAL:
        return _GENERAL[omc_type], [getattr(omc_surf, k) for k in keys]
    # General Cylinder and Cone have no MCNP equivalent except GQ
    if isinstance(omc_surf, (openmc.Cylinder, openmc.Cone)):
        return montepy.GeneralQuadric, list(omc_surf._get_base_coeffs())
    raise TypeError(
        f"{describe(omc_surf)}: OpenMC surface type {omc_type.__name__} has no MCNP equivalent."
    )


def surface_from_openmc(omc_surf: openmc.Surface) -> montepy.Surface:
    """Convert an OpenMC surface to the equivalent MontePy surface.

    CAUTION: This will NOT set the periodic surface. That must be done later.

    The shortest MCNP form is used: ``openmc.ZCylinder(r=1.0)`` becomes ``CZ``,
    and ``openmc.ZCylinder(x0=1.0, r=1.0)`` becomes ``C/Z``.
    OpenMC's general ``Cylinder`` and ``Cone`` become ``GQ``.

    Parameters
    ----------
    omc_surf : openmc.Surface
        The surface to convert

    Returns
    -------
    montepy.Surface
        A new surface with the same number, constants, and boundary condition

    Raises
    ------
    TypeError
        If the OpenMC surface type has no MCNP equivalent.
    ValueError
        If the surface has an albedo other than 1.
    """
    if omc_surf.boundary_type in {"reflective", "periodic", "white"} and not isclose(
        omc_surf.albedo, 1.0
    ):
        raise ValueError(
            f"{describe(omc_surf)} has an albedo of {omc_surf.albedo}. Only an albedo of 1 is supported."
        )
    surf_class, constants = _select(omc_surf)
    surf = surf_class(number=omc_surf.id)
    surf.surface_constants = [float(c) for c in constants]
    boundary_condition = _BOUNDARY_FLAGS.get(omc_surf.boundary_type)
    if boundary_condition:
        setattr(surf, boundary_condition, True)
    return surf
