# Copyright 2026, Battelle Energy Alliance, LLC All Rights Reserved.
"""
Geometry Conversion

"""

import functools
import operator
import openmc
import montepy
from montepy.carlo.surface_objects import surface_from_openmc, describe


def convert_geometry(
    deck: montepy.MCNP_Problem,
    geom: openmc.Geometry,
):
    # Convert surfaces first.
    surf_memo = {}
    periodics = {}
    for surf_id, omc_surf in geom.get_all_surfaces().items():
        monte_surf = surface_from_openmc(omc_surf)
        surf_memo[surf_id] = monte_surf
        if omc_surf.boundary_type == "periodic":
            periodics[surf_id] = omc_surf
    _pair_periodic_surfaces(periodics, surf_memo)
    deck.surfaces = montepy.Surfaces(surf_memo.values())
    # Convert materials, cells, ...
    for cell_id, omc_cell in geom.get_all_cells().items():
        omc_cell.region  # stuff
        raise NotImplementedError("Convert cell")


def _pair_periodic_surfaces(
    periodics: dict[int, openmc.Surface],
    surf_memo: dict[int, montepy.Surface],
):
    """Pair periodic surfaces

    Surfaces with an explicit OpenMC partner, such as those of a ``RectangularPrism``, are paired with it.
    The rest are paired assuming that there are only 2 of each type.

    Parameters:
    -----------
    periodics: dict[int, openmc.Surface]
        Dictionary of {surface_id: periodic OpenMC surface}
    surf_memo: dict[int, montepy.Surface]
        Dictionary of {surface_id: converted surface} for all surfaces
    """
    by_type = {}
    for surf_id, omc_surf in periodics.items():
        if not isinstance(omc_surf, openmc.Plane):
            descript = f"{describe(omc_surf)} is periodic, but MCNP periodic surfaces must be planes."
            raise ValueError(descript)
        if omc_surf.periodic_surface is not None:
            self_periodic = surf_memo[omc_surf.periodic_surface.id]
            surf_memo[surf_id].periodic_surface = self_periodic
            continue
        surf_type = type(omc_surf)
        if surf_type not in by_type:
            by_type[surf_type] = {}
        by_type[surf_type][surf_id] = surf_memo[surf_id]
    for surf_type, surfs in by_type.items():
        if len(surfs) != 2:
            descript = (
                "Periodic surfaces must be in pairs of exactly 2. Guilty surfaces: "
                + " ".join([describe(periodics[surf_id]) for surf_id in surfs])
            )
            raise ValueError(descript)
        surf1, surf2 = surfs.values()
        surf1.periodic_surface = surf2
        surf2.periodic_surface = surf1


def region_from_openmc(
    region: openmc.Region,
    surf_memo: dict[int, montepy.Surface],
) -> montepy.HalfSpace:
    """Convert an OpenMC region to the equivalent MontePy geometry.

    A ``Complement`` is converted by :func:`_complement`.

    Parameters
    ----------
    region : openmc.Region
        The region to convert
    surf_memo : dict[int, montepy.Surface]
        Dictionary of {surface_id: converted surface} for all surfaces in the region

    Returns
    -------
    montepy.HalfSpace
        The equivalent geometry, built from the surfaces in ``surf_memo``

    Raises
    ------
    ValueError
        If the region contains an empty ``Intersection`` or ``Union``.
    TypeError
        If the region contains an unsupported type.
    """
    if isinstance(region, openmc.Halfspace):
        surf = surf_memo[region.surface.id]
        return +surf if region.side == "+" else -surf
    if isinstance(region, openmc.Complement):
        return _complement(region_from_openmc(region.node, surf_memo))
    if isinstance(region, openmc.Intersection):
        combine = operator.and_
    elif isinstance(region, openmc.Union):
        combine = operator.or_
    else:
        raise TypeError(f"Region type {type(region).__name__} has no MCNP equivalent.")
    if len(region) == 0:
        raise ValueError(f"An empty {type(region).__name__} has no MCNP equivalent.")
    children = [region_from_openmc(node, surf_memo) for node in region]
    return functools.reduce(combine, children)


def _complement(half_space: montepy.HalfSpace) -> montepy.HalfSpace:
    """Complement geometry built from surfaces.

    A single surface flips to its other side, because MontePy writes the complement
    of a single surface as a cell complement (``#n``).
    A double complement cancels out.
    Anything else becomes ``#(...)``.

    Parameters
    ----------
    half_space : montepy.HalfSpace
        The geometry to complement

    Returns
    -------
    montepy.HalfSpace
        The complemented geometry
    """
    if isinstance(half_space, montepy.UnitHalfSpace):
        surf: montepy.Surface = half_space.divider
        return -surf if half_space.side else +surf
    if half_space.operator is montepy.Operator.COMPLEMENT:
        return half_space.left
    return ~half_space
