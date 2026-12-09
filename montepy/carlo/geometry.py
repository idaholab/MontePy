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
    geom.get_all_surfaces()
    for surf_id, omc_surf in geom.get_all_surfaces().items():
        monte_surf = surface_from_openmc(omc_surf)
        surf_memo[surf_id] = monte_surf
        if omc_surf.boundary_type == "periodic":
            surf_type = type(omc_surf)
            if surf_type not in periodics:
                periodics[surf_type] = {}
            periodics[surf_type][surf_id] = monte_surf
    # TODO: Handle things like RectangularPrism.
    _pair_periodic_surfaces(periodics)
    deck.surfaces = montepy.Surfaces(surf_memo.values())
    # Convert materials, cells, ...
    for cell_id, omc_cell in geom.get_all_cells().items():
        omc_cell.region  # stuff
        raise NotImplementedError("Convert cell")


def _pair_periodic_surfaces(periodics: dict[type, dict[int, montepy.Surface]]):
    """Pair periodic surfaces assuming that there are only 2 of each type

    Parameters:
    -----------
    periodics: dict[type, dict[int, montepy.Surface]]
        Dictionary of {SurfaceClass: {surface_id: periodic surface}}
    """
    for surf_type, surfs in periodics.items():
        if len(surfs) != 2:
            descript = (
                "Periodic surfaces must be in pairs of exactly 2. Guilty surfaces: "
                " ".join([f"{describe(surf)}" for surf in surfs])
            )
            raise ValueError(descript)
        surf1, surf2 = surfs.values()
        surf1.periodic_surface = surf2.periodic_surface
        surf2.periodic_surface = surf1.periodic_surface
