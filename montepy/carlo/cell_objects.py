# Copyright 2026, Battelle Energy Alliance, LLC All Rights Reserved.

"""
Cell instances and their related objects
"""

import openmc
import montepy.data_inputs.thermal_scattering
from .material_objects import OpenmcCompatMaterial


FillType = None | openmc.Material | openmc.Lattice | openmc.Universe


class OpenmcCompatCell(montepy.cell.Cell):
    """A nuclide converted from OpenMC

    Parameters
    ----------
    omc_cell : openmc.Cell
        The existing OpenMC cell to convert
    """
    def __init__(
            self,
            omc_cell: openmc.Cell,
    ):
        super().__init__(number=omc_cell.id)


    def set_fill(
            self,
            omc_fill: FillType,
            materials: dict[int, OpenmcCompatMaterial],
    ):
        """Set the fill type for this cell

        Only void and Material are supported at this time.

        Parameters:
        -----------
        omc_fill : None or OpenMC Material, Universe, or Lattice
            The fill material or geometry of the OpenMC cell.
        materials: dict[int, OpenmcCompatMaterial]
            Dictionary of {material_id: converted_material}
        """
        if not omc_fill:
            # Then it's void.
            return
        if isinstance(omc_fill, openmc.Material):
            self.material = materials[omc_fill.id]
            if self.material.is_atom_dens:
                self.atom_density = self.material.density_value
            else:
                self.mass_density = self.material.density_value
            return
        elif isinstance(omc_fill, openmc.Universe):
            raise NotImplementedError("Convert universes")
        elif isinstance(omc_fill, openmc.Lattice):
            raise NotImplementedError("Convert lattices")
        else:
            raise TypeError(f"Unknown fill type: {type(omc_fill)}")
