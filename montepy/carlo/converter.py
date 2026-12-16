# Copyright 2026, Battelle Energy Alliance, LLC All Rights Reserved.
"""
Model Conversion

"""

import openmc
import montepy
from montepy.carlo.geometry import pair_periodic_surfaces, region_from_openmc
from montepy.carlo.surface_objects import surface_from_openmc
from montepy.carlo.material_objects import OpenmcCompatMaterial


def convert_materials(
        omc_materials: openmc.Materials,
        xs_library,
        xs_overrides,
        tsl_library,
):
    monte_materials = {}
    for omc_mat in omc_materials:
        monte_materials[omc_mat.id] = OpenmcCompatMaterial(
            omc_mat,
            xs_library,
            xs_overrides,
            tsl_library,
        )
    return monte_materials


def convert_geometry(
        deck: montepy.MCNP_Problem,
        geom: openmc.Geometry,
        mats: dict[int, montepy.Material],
):
    """Convert the problem geometry

    Parameters:
    -----------
    deck: montepy.MCNP_Problem
        The MCNP problem to add the cells and surfaces to
    geom: openmc.Geometry
        The OpenMC geometry to be converted to MCNP
    mats: dict[int, montepy.Material]
        Dictionary of {material_id: converted_material}

    Returns:
    --------
    tbd
    """
    # Convert surfaces first.
    surf_memo = {}
    periodics = {}
    for surf_id, omc_surf in geom.get_all_surfaces().items():
        monte_surf = surface_from_openmc(omc_surf)
        surf_memo[surf_id] = monte_surf
        if omc_surf.boundary_type == "periodic":
            periodics[surf_id] = omc_surf
    pair_periodic_surfaces(periodics, surf_memo)
    deck.surfaces = montepy.Surfaces(surf_memo.values())
    # Convert Cells, ...
    for cell_id, omc_cell in geom.get_all_cells().items():
        monte_cell = montepy.Cell(number=omc_cell.id)
        monte_cell.geometry = region_from_openmc(omc_cell.region, surf_memo)
        if isinstance(omc_cell.fill, openmc.Material):
            monte_cell.material = mats[omc_cell.fill.id]
        elif isinstance(omc_cell.fill, openmc.Universe):
            raise NotImplementedError("Convert universes")
        elif isinstance(omc_cell.fill, openmc.Lattice):
            raise NotImplementedError("Convert lattices")
        else:
            raise TypeError(f"Unknown fill type: {type(omc_cell.fill)}")
        # ....
        deck.cells.append(monte_cell)
    #
    return
