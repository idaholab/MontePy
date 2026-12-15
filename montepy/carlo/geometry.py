# Copyright 2026, Battelle Energy Alliance, LLC All Rights Reserved.
"""
Geometry Conversion

"""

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
