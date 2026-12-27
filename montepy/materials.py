# Copyright 2024-2026, Battelle Energy Alliance, LLC All Rights Reserved.

from __future__ import annotations
import collections as co
import copy
from collections.abc import Generator

import montepy
from montepy.data_inputs.nuclide import NuclideLike
from montepy.numbered_object_collection import NumberedDataObjectCollection
from montepy.utilities import *
import montepy.types as ty
from typing import TYPE_CHECKING

# circular imports: montepy/__init__.py binds these names at runtime for beartype
if TYPE_CHECKING:
    from montepy.data_inputs.nuclide import Library
    from montepy.particle import LibraryType
    from montepy.mcnp_problem import MCNP_Problem
    from montepy.data_inputs.thermal_scattering import ThermalScatteringLaw

Material = montepy.data_inputs.material.Material


class Materials(NumberedDataObjectCollection):
    """A container of multiple :class:`~montepy.Material` instances.

    This collection can be sliced to get a subset of the materials.
    Slicing is done based on the material numbers, not their order in the input.
    For example, ``problem.materials[1:10]`` will return a new `Materials` collection
    containing materials with numbers from 1 to 10, inclusive.

    See also
    --------
    :class:`~montepy.numbered_object_collection.NumberedObjectCollection`


    Notes
    -----
    When items are added to this (and this object is linked to a problem),
    they will also be added to :attr:`montepy.MCNP_Problem.data_inputs`.

    Notes
    -----

    For examples see the ``NumberedObjectCollection`` :ref:`collect ex`.

    Parameters
    ----------
    objects : list[Material]
        the list of materials to start with if needed
    """

    @beartype
    def __init__(
        self,
        objects: ty.Annotated[list[Material], ty.every(Material)] | None = None,
        problem: MCNP_Problem | None = None,
    ):
        super().__init__(Material, objects, problem)
        self._tsl_queue = {}

    @beartype
    def append(self, obj: Material | ThermalScatteringLaw, **kwargs):
        if isinstance(obj, montepy.Material):
            if obj.number in self._tsl_queue:
                tsl = self._tsl_queue.pop(obj.number)
                tsl._link_to_parent(obj)
                obj._thermal_scattering = tsl
            super().append(obj, **kwargs)
        elif isinstance(obj, montepy.ThermalScatteringLaw):
            try:
                mat = self[obj._old_number.value]
                obj._link_to_parent(mat)
                mat._thermal_scattering = obj
            except KeyError:
                self._tsl_queue[obj._old_number.value] = obj

    def finalize_init(self, jit_parse: bool = False):
        # Raise error for unflushed connection
        for num, tsl in self._tsl_queue.items():
            raise MalformedInputError(
                tsl._input,
                f'Thermal scattering Law "MT" input has no parent material with number: {num}',
            )

    @beartype
    def get_containing_any(
        self,
        *nuclides: NuclideLike,
        threshold: ty.Real = 0.0,
        strict: bool = False,
    ) -> Generator[Material, None, None]:
        """Get all materials that contain any of these these nuclides.

        This uses :func:`~montepy.Material.contains_all` under the hood.
        See that documentation for more guidance.

        Examples
        ^^^^^^^^

        One example would to be find all water bearing materials:

        .. testcode::

            import montepy
            problem = montepy.read_input("foo.imcnp")
            for mat in problem.materials.get_containing_any("H-1", "U-235", threshold = 0.3):
                print(mat)

        .. testoutput::

            Material: 1

        .. versionadded:: 1.0.0

        Parameters
        ----------
        *nuclides : Nuclide | Nucleus | Element | str | int
            a plurality of nuclides to check for.
        threshold : float
            the minimum concentration of a nuclide to be considered. The
            material components are not first normalized.
        strict : bool
            If True this does not let an elemental nuclide match all
            child isotopes, isomers, nor will an isotope match all
            isomers, nor will a blank library match all libraries.

        Returns
        -------
        Generator[Material, None, None]
            A generator of all matching materials

        Raises
        ------
        TypeError
            if any argument is of the wrong type.
        ValueError
            if the fraction is not positive or zero, or if nuclide
            cannot be interpreted as a Nuclide.
        """
        return self._contains_arb(
            *nuclides, bool_func=any, threshold=threshold, strict=strict
        )

    @beartype
    def get_containing_all(
        self,
        *nuclides: NuclideLike,
        threshold: ty.Real = 0.0,
        strict: bool = False,
    ) -> Generator[Material, None, None]:
        """Get all materials that contain all of these nuclides.

        This uses :func:`~montepy.Material.contains_all` under the hood.
        See that documentation for more guidance.

        Examples
        ^^^^^^^^

        One example would to be find all water bearing materials:

        .. testcode::

            import montepy
            problem = montepy.read_input("foo.imcnp")
            for mat in problem.materials.get_containing_all("H-1", "O-16", threshold = 0.3):
                print(mat)

        .. testoutput::

            Material: 1

        .. versionadded:: 1.0.0

        Parameters
        ----------
        *nuclides : Nuclide | Nucleus | Element | str | int
            a plurality of nuclides to check for.
        threshold : float
            the minimum concentration of a nuclide to be considered. The
            material components are not first normalized.
        strict : bool
            If True this does not let an elemental nuclide match all
            child isotopes, isomers, nor will an isotope match all
            isomers, nor will a blank library match all libraries.

        Returns
        -------
        Generator[Material, None, None]
            A generator of all matching materials

        Raises
        ------
        TypeError
            if any argument is of the wrong type.
        ValueError
            if the fraction is not positive or zero, or if nuclide
            cannot be interpreted as a Nuclide.
        """
        return self._contains_arb(
            *nuclides, bool_func=all, threshold=threshold, strict=strict
        )

    def _contains_arb(
        self,
        *nuclides: NuclideLike,
        bool_func: co.abc.Callable[co.abc.Iterable[bool]],
        threshold: ty.Real = 0.0,
        strict: bool = False,
    ) -> Generator[Material, None, None]:
        nuclide_finders = []
        for nuclide in nuclides:
            nuclide_finders.append(Material._promote_nuclide(nuclide, strict))

        def sort_by_type(nuclide):
            type_map = {
                montepy.data_inputs.element.Element: 0,
                montepy.Nucleus: 1,
                montepy.data_inputs.nuclide.Nuclide: 2,
            }
            return type_map[type(nuclide)]

        # optimize by most hashable and fail fast
        nuclide_finders = sorted(nuclide_finders, key=sort_by_type)
        for material in self:
            if material._contains_arb(
                *nuclide_finders,
                bool_func=bool_func,
                threshold=threshold,
                strict=strict,
            ):
                # maybe? Maybe not?
                # should Materials act like a set?
                yield material

    @property
    def default_libraries(self) -> dict[LibraryType, Library]:
        """The default libraries for this problem defined by ``M0``.

        Examples
        ^^^^^^^^

        To set the default libraries for a problem you need to set this dictionary
        to a Library or string.

        .. testcode:: python

            import montepy
            problem = montepy.read_input("foo.imcnp")

            # set neutron default to ENDF/B-VIII.0
            problem.materials.default_libraries["nlib"] = "00c"
            # set photo-atomic
            problem.materials.default_libraries[montepy.LibraryType.PHOTO_ATOMIC] = montepy.Library("80p")

        .. versionadded:: 1.0.0

        Returns
        -------
        dict[LibraryType, Library]
            the default libraries in use
        """
        try:
            return self[0].default_libraries
        except KeyError:
            default = Material()
            default.number = 0
            self.append(default)
            return self.default_libraries

    @beartype
    def mix(
        self,
        materials: ty.Annotated[list[Material], ty.every(Material)],
        fractions: ty.ListOfNonNegativeReals,
        starting_number: ty.PositiveInt | None = None,
        step: ty.PositiveInt | None = None,
    ) -> Material:
        """Mix the given materials in the provided fractions to create a new material.

        All materials must use the same fraction type, either atom fraction or mass fraction.
        The fractions given to this method are interpreted in that way as well.

        This new material will automatically be added to this collection.

        Examples
        --------

        An example way to mix materials is to first create the materials to mix:

        .. testcode::

            import montepy
            mats = montepy.Materials()
            h2o = montepy.Material()
            h2o.number = 1
            h2o.add_nuclide("1001.80c", 2.0)
            h2o.add_nuclide("8016.80c", 1.0)

            boric_acid = montepy.Material()
            boric_acid.number = 2
            for nuclide, fraction in {
                "1001.80c": 3.0,
                "B-10.80c": 1.0 * 0.189,
                "B-11.80c": 1.0 * 0.796,
                "O-16.80c": 3.0
            }.items():
                boric_acid.add_nuclide(nuclide, fraction)

        Then to make the material mixture you just need to specify the fractions:

        .. testcode::

            boron_ppm = 10
            boric_conc = boron_ppm * 1e-6
            borated_water = mats.mix([h2o, boric_acid], [1 - boric_conc, boric_conc])

        Parameters
        ----------
        materials : list[Material]
            the materials to mix.
        fractions
            the corresponding fractions for each material in either atom
            or mass fractions, depending on the materials fraction type.
        starting_number : int | None
            the starting number to assign this new material.
        step : int | None
            the step size to take when finding a new number.

        Returns
        -------
        Material
            a new material with the mixed components of the given
            materials

        Raises
        ------
        TypeError
            if invalid objects are given.
        ValueError
            if the number of elements in the two lists mismatch, or if
            not all the materials are of the same fraction type, or if a
            negative starting_number or step are given.
        """
        if len(materials) == 0:
            raise ValueError(f"materials must be non-empty. {materials} given.")
        for mat in materials:
            if mat.is_atom_fraction != materials[0].is_atom_fraction:
                raise ValueError(
                    f"All materials must have the same is_atom_fraction value. {mat} is the odd one out."
                )
        if len(fractions) != len(materials):
            raise ValueError(
                f"Length of materials and fractions don't match. The lengths are, materials: {len(materials)}, fractions: {len(fractions)}"
            )
        ret = Material()
        if starting_number is None:
            starting_number = self.starting_number
        if step is None:
            step = self.step
        ret.number = self.request_number(starting_number, step)
        ret.is_atom_fraction = materials[0].is_atom_fraction
        new_mats = copy.deepcopy(materials)
        for mat, fraction in zip(new_mats, fractions):
            mat.normalize()
            for nuclide, frac in mat._components:
                frac = copy.deepcopy(frac)
                frac.value *= fraction
                ret._components.append((nuclide, frac))
        return ret
