# Copyright 2026, Battelle Energy Alliance, LLC All Rights Reserved.

"""
Material instances and their related objects
"""

import openmc
import numbers
import montepy.data_inputs.nuclide
import montepy.data_inputs.material
import montepy.data_inputs.thermal_scattering
from .s_alpha_beta_tables import mcnp_sab_name


def _determine_density(
    omc_mat: openmc.Material, frac_total: float
) -> tuple[float, bool]:
    """
    Parameters:
    -----------
    omc_mat : openmc.Material
        The existing OpenMC material with a set density
    frac_total : float
        The sum of all nuclide fractions, in case the units are 'sum'

    Returns:
    --------
    density: float
        The density of the material.

    is_atom_dens: bool
        Whether the material is in atom density.
        If False, it is in mass density in g/cc.
    """
    is_atom_dens = True
    if omc_mat.density_units == "sum":
        return frac_total, is_atom_dens
    if not isinstance(omc_mat.density, numbers.Real):
        raise TypeError(f"Material density must be a real number.")
    if omc_mat.density_units == "atom/b-cm":
        return omc_mat.density, is_atom_dens
    if omc_mat.density_units in ("atom/cm3", "atom/cc"):
        return omc_mat.density * 1e24, is_atom_dens
    is_atom_dens = False
    if omc_mat.density_units in ("g/cm3", "g/cc"):
        return omc_mat.density, is_atom_dens
    if omc_mat.density_units == "kg/m3":
        gcc_to_kgm3 = 1000
        return omc_mat.density / gcc_to_kgm3, is_atom_dens
    raise ValueError(f"Unsupported density in MCNP: {omc_mat.density_units}")


class OpenmcCompatMaterial(montepy.data_inputs.material.Material):
    """A nuclide converted from OpenMC

    Parameters
    ----------
    omc_mat : openmc.Material
        The existing OpenMC material to convert
    xs_library : str
        Cross section library suffix for all nuclides unless overridden
    xs_overrides : dict of {str : str} or None
        Mapping of {nuclide : xs_library} for specific nuclides
    tsl_library : str or None
        Thermal scattering law library suffix (e.g. "40t")
    """

    def __init__(
        self,
        omc_mat: openmc.Material,
        xs_library: str,
        xs_overrides: dict[str, str] = None,
        tsl_library: str = None,
    ):
        if xs_overrides is None:
            xs_overrides = {}
        super().__init__(number=omc_mat.id)
        namestr = f"Material {omc_mat.id}"
        if omc_mat.name:
            namestr += f'" ({omc_mat.name})"'
        # Get all the material components
        if not omc_mat.nuclides:
            raise ValueError(f"{namestr} has no nuclides.")
        frac_total = 0.0
        for name, frac, frac_type in omc_mat.nuclides:
            frac_total += frac
            suffix = xs_overrides.get(name, xs_library)
            nuc = montepy.data_inputs.nuclide.Nuclide(
                name.replace("_", ""), library=suffix
            )
            self.add_nuclide(nuc, frac)
        if frac_type == "wo":
            self.is_atom_fraction = False
        self._density_value, self._is_atom_dens = _determine_density(
            omc_mat, frac_total
        )
        # Thermal scattering laws
        if omc_mat._sab and tsl_library is None:
            raise ValueError(
                f"{namestr} has S(a,b) tables {[sab for sab, _ in omc_mat._sab]} "
                "but no tsl_library was given."
            )
        for sab, frac in omc_mat._sab:  # not exposed by OpenMC
            if frac != 1.0:
                raise ValueError(
                    f"{namestr} has {sab} at a fraction of {frac}. "
                    "Partial S(a,b) tables are not permitted in MCNP."
                )
            try:
                law = mcnp_sab_name(sab, tsl_library)
            except (KeyError, ValueError) as err:
                raise ValueError(
                    f"{namestr}: cannot map {sab} to MCNP with suffix "
                    f"{tsl_library!r}: {err.args[0]}"
                ) from err
            self.add_thermal_scattering(law)

    @property
    def density_value(self):
        return self._density_value

    @property
    def is_atom_dens(self):
        return self._is_atom_dens
