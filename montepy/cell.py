# Copyright 2024-2025, Battelle Energy Alliance, LLC All Rights Reserved.
from __future__ import annotations

import copy
import itertools
import sly
from typing import Annotated, Union
import collections.abc
import warnings

import montepy
from montepy.cells import Cells
from montepy.data_inputs import importance, fill, lattice_input, universe_input, volume
from montepy.data_inputs.data_parser import PREFIX_MATCHES
from montepy.input_parser.cell_parser import CellParser, JitCellParser
from montepy.data_inputs.material import Material
from montepy.geometry_operators import Operator
from montepy.input_parser import syntax_node
from montepy.input_parser.cell_parser import CellParser
from montepy.numbered_mcnp_object import Numbered_MCNP_Object, InitInput
from montepy.surface_collection import Surfaces
from montepy.surfaces.half_space import HalfSpace, UnitHalfSpace
from montepy.surfaces.surface import Surface
from montepy.universe import Universe
from montepy.exceptions import *
from montepy.utilities import *
import montepy.types as ty


def _link_geometry_to_cell(self, geom):
    # raises before anything is changed if the new geometry isn't fully linked
    geom._get_leaf_objects()
    if self._geometry is not None:
        self._geometry._link_to_cell(None)
    geom._link_to_cell(self)
    self._update_dividers(geom)


def _lattice_deprecation_warning():
    warnings.warn(
        message="Cell.lattice is deprecated since 1.0.0 in favor of Cell.lattice_type",
        category=DeprecationWarning,
    )


class Cell(Numbered_MCNP_Object):
    """Object to represent a single MCNP cell defined in CSG.

    Examples
    ^^^^^^^^

    First the cell needs to be initialized.

    .. testcode:: python

        import montepy
        cell = montepy.Cell()

    Then a number can be set.
    By default the cell is voided:

    .. doctest:: python

        >>> cell.number = 5
        >>> print(cell.material)
        None
        >>> mat = montepy.Material()
        >>> mat.number = 20
        >>> mat.add_nuclide("1001.80c", 1.0)
        >>> cell.material = mat
        >>> # mass and atom density are different
        >>> cell.mass_density = 0.1

    Cells can be inverted with ``~`` to make a geometry definition that is a compliment of
    that cell.

    .. testcode:: python

        complement = ~cell

    MCNP Manual references
    ----------------------

    .. mcnp-manuals::

       :632sec: 5.2
       :631sec: 5.2
       :63sec: 5.2
       :62: 55
       :4c: 264
       :4b: 237
       :3a: 183
       :2: 129
       :1: 14

    .. versionchanged:: 1.0.0

        Added number parameter

    .. versionchanged:: 1.6.0

        Added ``jit_parse`` parameter

    Parameters
    ----------
    input : Input | str
        The Input syntax object this will wrap and parse.
    number : ty.PositiveInt
        The number to set for this object.
    jit_parse : bool
        Parse the object just-in-time, when the information is actually needed, if True.
    """

    _POINTER_ATTRS = {"material", "complements", "surfaces", "fill"}  # TODO special

    _ALLOWED_KEYWORDS = {
        "IMP",
        "VOL",
        "PWT",
        "EXT",
        "FCL",
        "WWN",
        "DXC",
        "NONU",
        "PD",
        "TMP",
        "U",
        "TRCL",
        "LAT",
        "FILL",
        "ELPT",
        "COSY",
        "BFLCL",
        "UNC",
    }
    _INPUTS_TO_PROPERTY = {
        importance.Importance: ("_importance", False),
        volume.Volume: ("_volume", True),
        universe_input.UniverseInput: ("_universe", True),
        lattice_input.LatticeInput: ("_lattice", True),
        fill.Fill: ("_fill", True),
    }

    _KEYS_TO_PRESERVE = {v[0] for v in _INPUTS_TO_PROPERTY.values()}
    _KEYS_TO_PRESERVE |= {"_collection_ref"}

    def _load_old_data(self, old_data):
        cell_mod_keys = {v[0] for v in self._INPUTS_TO_PROPERTY.values()}
        for key, value in old_data.items():
            if key in cell_mod_keys:
                new_obj = getattr(self, key)
                # Transfer the parked value so that when full_parse() is triggered
                # later (via @needs_full_ast), it applies the data-block value.
                # Calling _accept_and_update directly would be cleared by full_parse().
                if hasattr(value, "_parked_value"):
                    new_obj._parked_value = value._parked_value
            else:
                setattr(self, key, value)

    @staticmethod
    def _parent_collections():
        return (("cells", "complements", True), ("tallies", "groups", True))

    _parser = CellParser
    _JitParser = JitCellParser

    @args_checked
    def __init__(
        self,
        input: InitInput = None,
        number: ty.PositiveInt = None,
        problem: montepy.MCNP_Problem = None,
        *,
        jit_parse: bool = True,
    ):
        try:
            super().__init__(input, number, jit_parse=jit_parse)
        # Add more information to issue that parser can't access
        except UnsupportedFeature as e:
            base_mesage = e.message
            token = sly.lex.Token()
            token.value = ""
            lineno = 0
            index = 0
            for lineno, line in enumerate(input.input_lines):
                if "like" in line.lower():
                    index = line.lower().index("like")
                    # get real capitalization
                    token.value = line[index : index + 5]
                    break
            err = {"message": "", "token": token, "line": lineno + 1, "index": index}

            raise UnsupportedFeature(base_mesage, input, [err]) from e

    def _init_blank(self):
        self._BLOCK_TYPE = montepy.input_parser.block_type.BlockType.CELL
        self._CHILD_OBJ_MAP = {
            "material": Material,
            "surfaces": Surface,
            "complements": Cell,
            "_fill_transform": montepy.data_inputs.transform.Transform,
        }
        self._material = None
        self._old_number = self._generate_default_node(int, -1)
        self._load_blank_modifiers()
        self._old_mat_number = self._generate_default_node(int, -1)
        self._density_node = self._generate_default_node(float, None)
        self._surfaces = Surfaces()
        self._complements = Cells()
        self._geometry = None

    def full_parse(self):
        super().full_parse()
        if self.geometry and self._problem:
            self._geometry.update_pointers(
                self._problem.cells, self._problem.surfaces, self
            )

    def _parse_tree(self):
        self._old_number = copy.deepcopy(self._tree["cell_num"])
        self._number = self._tree["cell_num"]
        mat_tree = self._tree["material"]
        self._old_mat_number = mat_tree["mat_number"]
        self._density_node = mat_tree["density"]
        self._density_node.is_negatable_float = True
        if self.old_mat_number != 0:
            self._is_atom_dens = not self._density_node.is_negative
        else:
            self._is_atom_dens = None
        self._parse_geometry()
        self._parse_keyword_modifiers()

    def _parse_geometry(self):
        """Parses the cell's geometry definition, and stores it"""
        geometry = self._tree["geometry"]
        if geometry is not None:
            self._geometry = HalfSpace.parse_input_node(geometry)
            self._geometry._link_to_cell(self)
        else:
            self._geometry = None

    def _update_dividers(self, geometry):
        """Makes :attr:`surfaces` and :attr:`complements` match the given geometry.

        Parameters
        ----------
        geometry : HalfSpace
            the geometry, which must already be linked to this cell.
        """
        cells, surfaces = geometry._get_leaf_objects()
        for container, used in (
            (self.complements, cells),
            (self.surfaces, surfaces),
        ):
            used_ids = {id(divider) for divider in used}
            for divider in list(container):
                if id(divider) not in used_ids:
                    container.remove(divider)
        geometry._add_new_children_to_cell(geometry)

    def _geometry_tree_changed(self):
        """Updates this cell after a part of its geometry tree was changed."""
        self._geometry._link_to_cell(self)
        if not any(isinstance(leaf.divider, ty.Integral) for leaf in self._geometry):
            self._update_dividers(self._geometry)

    def _parse_keyword_modifiers(self):
        """Parses the parameters to make the object and load as an attribute"""
        found_class_prefixes = set()
        for key, value in self.parameters.nodes.items():
            for prefix, input_class in PREFIX_MATCHES.items():
                if input_class in Cell._INPUTS_TO_PROPERTY and prefix in key.lower():
                    attr, ban_repeat = Cell._INPUTS_TO_PROPERTY[input_class]
                    key = str(value["classifier"]).lower()
                    found_class_prefixes.add(value["classifier"].prefix.value.lower())
                    input = input_class(
                        in_cell_block=True, key=key, value=value, jit_parse=False
                    )
                    input.link_to_problem(self._problem)
                    if not getattr(self, attr).set_in_cell_block:
                        setattr(self, attr, input)
                    else:
                        if ban_repeat:
                            raise ValueError(
                                f"Cell {self.number}: {input_class._class_prefix().upper()} "
                                "specified more than once in cell block"
                            )
                        getattr(self, attr).merge(
                            input_class(in_cell_block=True, key=key, value=value)
                        )
        # Add defaults to tree
        for input_class, (attr, _) in self._INPUTS_TO_PROPERTY.items():
            has_imp = False
            class_pref = input_class._class_prefix()
            if class_pref in found_class_prefixes:
                continue

            if class_pref == "imp":
                for key in self._tree["parameters"].nodes.keys():
                    if class_pref in key:
                        has_imp = True
                        break
            if (class_pref == "imp" and not has_imp) or class_pref != "imp":
                tree = getattr(self, attr)._tree
                self._tree["parameters"].append(tree, True)

    def _load_blank_modifiers(self):
        """Goes through and populates all the modifier attributes"""
        for input_class, (attr, _) in self._INPUTS_TO_PROPERTY.items():
            setattr(self, attr, input_class(in_cell_block=True))
            getattr(self, attr).link_to_problem(self._problem)

    def _jit_light_init(self, input: Input):
        super()._jit_light_init(input)
        self._old_number = self._number

    @property
    @needs_full_ast
    def importance(self):
        """The importances for this cell for various particle types.

        Each particle's importance is a property of Importance.
        e.g., ``cell.importance.photon = 1.0``.

        Deleting an importance resets it to the default value (1.0).
        e.g., ``del cell.importance.neutron``.

        .. versionchanged:: 1.2.0

            Default importance value changed from 0.0 to 1.0 to match MCNP defaults.

        Returns
        -------
        Importance
            the importance for the Cell.
        """
        if not self._importance.fully_parsed:
            if self._problem:
                self._problem.cells._importance.full_parse()
        return self._importance

    @property
    @needs_full_ast
    def universe(self):
        """The Universe that this cell is in.

        Returns
        -------
        Universe
            the Universe the cell is in.
        """
        return self._universe.universe

    @universe.setter
    @args_checked
    @needs_full_ast
    def universe(self, value: montepy.Universe | None):
        if value is None:
            if self._problem:
                if 0 not in self._problem.universes.numbers:
                    self._problem.universes.append(Universe(0))
                value = self._problem.universes[0]
            else:
                self._universe._universe = None
                return
        self._universe.universe = value

    @universe.deleter
    def universe(self):
        self.universe = None

    @property
    @needs_full_ast
    def fill(self):
        """the Fill object representing how this cell is filled.

        This not only describes the universe that is filling this,
        but more complex things like transformations, and matrix fills.

        Returns
        -------
        Fill
            The Fill object of how this cell is to be filled.
        """
        return self._fill

    @property
    @needs_full_ast
    def _fill_transform(self):
        """A simple wrapper to get the transform of the fill or None."""
        if self.fill:
            return self.fill.transform
        return None  # pragma: no cover

    @property
    @needs_full_ast
    def not_truncated(self):
        """Indicates if this cell has been marked as not being truncated for optimization.

        See Note 1 from section 3.3.1.5.1 of the user manual (LA-UR-17-29981).

        Note this can be set to True iff that this cell is not in Universe 0.

            Note 1. A problem will run faster by preceding the U card entry with a minus sign for any
            cell that is not truncated by the boundary of any higher-level cell. (The minus sign indicates
            that calculating distances to boundary in higher-level cells can be omitted.) Use this
            capability with EXTREME CAUTION; MCNP6 cannot detect errors in this feature because
            the logic that enables detection is omitted by the presence of the negative universe. Extremely
            wrong answers can be quietly calculated. Plot several views of the geometry or run with the
            VOID card to check for errors.

            -- LA-UR-17-29981.

        Returns
        -------
        bool
            True if this cell has been marked as not being truncated by
            the parent filled cell.
        """
        if self.universe.number == 0:
            return False
        return self._universe.not_truncated

    @not_truncated.setter
    @args_checked
    @needs_full_ast
    def not_truncated(self, value: bool):
        if self.universe.number == 0 and value:
            raise ValueError("can't specify if cell is truncated for universe 0")
        self._universe._not_truncated = value

    @property
    @needs_full_ast
    def old_universe_number(self):
        """The original universe number read in from the input file.

        Returns
        -------
        int
            the number of the Universe for the cell in the input file.
        """
        return self._universe.old_number

    @property
    @needs_full_ast
    def lattice_type(self):
        """The type of lattice being used by the cell.

        Returns
        -------
        LatticeType
            the type of lattice being used
        """
        return self._lattice.lattice

    @lattice_type.setter
    @args_checked
    @needs_full_ast
    def lattice_type(
        self,
        value: (
            montepy.LatticeType
            | Annotated[ty.Integral, ty.greater_than(1, True), ty.less_than(2, True)]
            | None
        ) = None,
    ):
        self._lattice.lattice = value

    @lattice_type.deleter
    @needs_full_ast
    def lattice_type(self):
        self._lattice.lattice = None

    @property
    @needs_full_ast
    def lattice(self):
        """
        .. deprecated:: 1.0.0

            Use :func:`lattice_type` instead.
        """
        _lattice_deprecation_warning()
        return self.lattice_type

    @lattice.setter
    @args_checked
    @needs_full_ast
    def lattice(self, value: montepy.LatticeType):
        _lattice_deprecation_warning()
        self.lattice_type = value

    @lattice.deleter
    @needs_full_ast
    def lattice(self):
        _lattice_deprecation_warning()
        self.lattice_type = None

    @property
    @needs_full_ast
    def volume(self):
        """The volume for the cell.

        Will only return a number if the volume has been manually set.

        Returns
        -------
        float, None
            the volume that has been manually set or None.
        """
        return self._volume.volume

    @volume.setter
    @args_checked
    @needs_full_cst
    def volume(self, value: ty.PositiveReal):
        self._volume.volume = value

    @volume.deleter
    @needs_full_cst
    def volume(self):
        del self._volume.volume

    @property
    @needs_full_ast
    def volume_mcnp_calc(self):
        """Indicates whether or not MCNP will attempt to calculate the cell volume.

        This can be disabled by either manually setting the volume or disabling
        this calculation globally.
        This does not guarantee that MCNP will able to calculate the volume.
        Complex geometries may make this impossible.

        See :attr:`~montepy.Cells.allow_mcnp_volume_calc`

        Returns
        -------
        bool
            True iff MCNP will try to calculate the volume for this
            cell.
        """
        return self._volume.is_mcnp_calculated

    @property
    @needs_full_ast
    def volume_is_set(self):
        """Whether or not the volume for this cell has been set.

        Returns
        -------
        bool
            true if the volume is manually set.
        """
        return self._volume.set

    @make_prop_val_node("_old_number")
    def old_number(self):
        """The original cell number provided in the input file

        Returns
        -------
        int
        """
        pass

    @prop_pointer_from_problem(
        "_material",
        "old_mat_number",
        "materials",
        (Material, type(None)),
        deletable=True,
    )
    @needs_full_ast
    def material(self):
        """The Material object for the cell.

        If the material is None this is considered to be voided.

        Returns
        -------
        Material
        """
        pass

    @make_prop_pointer("_geometry", HalfSpace, validator=_link_geometry_to_cell)
    @needs_full_ast
    def geometry(self):
        """The Geometry for this problem.

        The HalfSpace tree that is able to represent this cell's geometry.
        MontePy's geometry is based upon dividers, which includes both Surfaces, and cells.
        A half-space is created by choosing one side of the divider.
        A divider will always create two half-spaces; only one of which can be finite.

        For instance a plane creates two infinite half-spaces, one above and one below.
        A finite cell also creates two half-spaces; inside, and outside.

        These halfspaces can then be combined with set-logic to make a new half-space.

        To generate a halfspace from a surface you must specify the positive or negative side:

        .. code-block:: python

            half_space = +plane

        To complement a cell you must invert it:

        .. code-block:: python

           half_space = ~cell

        To create more complex geometry you can use binary and ``&`` as an intersection, and binary or ``|`` as a
        union:

        .. code-block:: python

            half_space = -cylinder & + bottom & - top

        For better documentation please refer to `OpenMC
        <https://docs.openmc.org/en/stable/usersguide/geometry.html>`_.

        Returns
        -------
        HalfSpace
            this cell's geometry
        """
        pass

    @make_prop_val_node(
        "_density_node", (float, int, type(None)), base_type=float, deletable=True
    )
    @needs_full_ast
    def _density(self):
        """This is a wrapper to allow using the prop_val_node with mass_density and atom_density."""
        pass

    @property
    @needs_full_ast
    def atom_density(self) -> float:
        """The atom density of the material in the cell, in a/b-cm.

        Returns
        -------
        float, None
            the atom density. If no density is set or it is in mass
            density will return None.
        """
        if self._density and not self._is_atom_dens:
            raise AttributeError(f"Cell {self.number} is in mass density.")
        return self._density

    @atom_density.setter
    @args_checked
    @needs_full_cst
    def atom_density(self, density: ty.PositiveReal):
        self._is_atom_dens = True
        self._density = float(density)

    @atom_density.deleter
    @needs_full_cst
    def atom_density(self):
        self._density = None

    @property
    @needs_full_ast
    def mass_density(self) -> float:
        """The mass density of the material in the cell, in g/cc.

        Returns
        -------
        float, None
            the mass density. If no density is set or it is in atom
            density will return None.
        """
        if self._density and self._is_atom_dens:
            raise AttributeError(f"Cell {self.number} is in atom density.")
        return self._density

    @mass_density.setter
    @args_checked
    @needs_full_cst
    def mass_density(self, density: ty.PositiveReal):
        self._is_atom_dens = False
        self._density = float(density)

    @mass_density.deleter
    @needs_full_cst
    def mass_density(self):
        self._density = None

    @property
    @needs_full_ast
    def is_atom_dens(self):
        """Whether or not the density is in atom density [a/b-cm].

        True means it is in atom density, False means mass density [g/cc].

        Returns
        -------
        bool
        """
        return self._is_atom_dens

    @property
    def is_mass_dens(self) -> bool | None:
        """Whether or not the density is in mass density [g/cc].

        This is the logical complement of :func:`is_atom_dens`. True means
        it is in mass density, False means atom density [a/b-cm]. If no
        density is set this will return ``None``.

        .. versionadded:: 1.5.0

        Returns
        -------
        bool, None
        """
        if self._is_atom_dens is not None:
            return not self._is_atom_dens

    @make_prop_val_node("_old_mat_number")
    def old_mat_number(self):
        """The material number provided in the original input file

        Returns
        -------
        int
        """
        pass

    @make_prop_pointer("_surfaces")
    @needs_full_ast
    def surfaces(self):
        """List of the Surface objects associated with this cell.

        This list does not convey any of the CGS Boolean logic

        Returns
        -------
        Surfaces
        """
        if (
            not self._surfaces
            and self._problem is not None
            and self._geometry is not None
        ):
            self._geometry.update_pointers(
                self._problem.cells, self._problem.surfaces, self
            )
        return self._surfaces

    @property
    def tallies(self):
        """Generator of tallies in the parent problem that score this cell.

        Yields
        ------
        Tally

        .. versionadded:: 1.6.0b2
        """
        if self._problem:
            for t in self._possible_referrers(self._problem.tallies):
                if self in t:
                    yield t

    @property
    @needs_full_ast
    def parameters(self) -> dict[str, str]:
        """A dictionary of the additional parameters for the object.

        e.g.: ``1 0 -1 u=1 imp:n=0.5`` has the parameters
        ``{"U": "1", "IMP:N": "0.5"}``

        Returns
        -------
        dict[str, str]
            a dictionary of the key-value pairs of the parameters.
        """
        return self._parameters

    @parameters.setter
    @args_checked
    @needs_full_cst
    def parameters(self, params: dict):
        self._parameters = params

    @property
    @needs_full_ast
    def complements(self):
        """The Cell objects that this cell is a complement of

        :rtype: :class:`montepy.Cells`
        """
        if (
            not self._complements
            and self._problem is not None
            and self._geometry is not None
        ):
            self._geometry.update_pointers(
                self._problem.cells, self._problem.surfaces, self
            )
        return self._complements

    @property
    def cells_complementing_this(self):
        """The cells which are a complement of this cell.

        This returns a generator.

        Returns
        -------
        collections.abc.Generator[Cell, None, None]
        """
        if self._problem:
            for cell in self._possible_referrers(self._problem.cells):
                if cell != self and self in cell.complements:
                    yield cell

    @args_checked
    @needs_full_cst
    def remove_duplicate_surfaces(self, deleting_dict: dict):
        """Updates old surface numbers to prepare for deleting surfaces.

        .. versionchanged:: 1.0.0

            The form of the deleting_dict was changed as :class:`~montepy.Surface` is no longer hashable.

        Parameters
        ----------
        deleting_dict : dict[ty.PositiveInt, tuple[Surface, Surface]]
            a dict of the surfaces to delete, mapping the old surface to
            the new surface to replace it. The keys are the number of
            the old surface. The values are a tuple of the old surface,
            and then the new surface.
        """
        new_deleting_dict = {}

        def get_num(obj):
            if isinstance(obj, ty.Integral):
                return obj
            return obj.number

        for num, (dead_surface, new_surface) in deleting_dict.items():
            if dead_surface in self.surfaces:
                new_deleting_dict[get_num(dead_surface)] = (dead_surface, new_surface)
        if len(new_deleting_dict) > 0:
            self.geometry.remove_duplicate_surfaces(new_deleting_dict)
            for dead_surface, _ in new_deleting_dict.values():
                self.surfaces.remove(dead_surface)

    def _update_values(self):
        if self.material is not None:
            mat_num = self.material.number
            self._tree["material"]["density"].is_negative = not self.is_atom_dens
        else:
            mat_num = 0
        self._tree["material"]["mat_number"].value = mat_num
        self._geometry._update_values()
        self._tree.nodes["geometry"] = self.geometry.node
        for input_class, (attr, _) in self._INPUTS_TO_PROPERTY.items():
            getattr(self, attr)._update_values()

    def _generate_default_tree(self, number: ty.Integral = None):
        material = syntax_node.SyntaxNode(
            "material",
            {
                "mat_number": self._generate_default_node(int, 0),
                "density": self._generate_default_node(float, None),
            },
        )
        geom_node = self._generate_default_node(int, -1)
        self._tree = syntax_node.SyntaxNode(
            "cell",
            {
                "cell_num": self._generate_default_node(int, number),
                "material": material,
                "geometry": None,
                "parameters": syntax_node.ParametersNode(),
            },
        )

    def validate(self):
        """Validates that the cell is in a usable state."""
        if self._density and self.material is None:
            raise IllegalState(f"Cell {self.number} has a density set but no material")
        if self.material is not None and not self._density:
            raise IllegalState(
                f"Cell {self.number} has a non-void material but no density"
            )
        if self.geometry is None or len(self.geometry) == 0:
            raise IllegalState(f"Cell {self.number} has no geometry defined.")

    @args_checked
    def link_to_problem(
        self,
        problem: montepy.MCNP_Problem = None,
        *,
        deepcopy: bool = False,
    ):
        """Links the input to the parent problem for this input.

        This is done so that inputs can find links to other objects.

        .. versionchanged:: 1.6.0
            Added the ``deepcopy`` parameter.

        Parameters
        ----------
        problem : MCNP_Problem
            The problem to link this input to.
        deepcopy : bool
            If this is occurring during a problem level deepcopy.
        """
        super().link_to_problem(problem)
        if not hasattr(self, "_not_parsed"):
            for attr, _ in Cell._INPUTS_TO_PROPERTY.values():
                input = getattr(self, attr, None)
                if input:
                    input.link_to_problem(problem, deepcopy=deepcopy)

    def __lt__(self, other):
        return self.number < other.number

    def __invert__(self):
        if not self.number:
            raise IllegalState(
                f"Cell number must be set for a cell to be used in a geometry definition."
            )
        base_node = UnitHalfSpace(self, True, True)
        return HalfSpace(base_node, Operator.COMPLEMENT)

    def format_for_mcnp_input(
        self, mcnp_version: tuple[ty.Integral, ty.Integral, ty.Integral]
    ) -> list[str]:
        """Creates a string representation of this MCNP_Object that can be
        written to file.

        Parameters
        ----------
        mcnp_version : tuple
            The tuple for the MCNP version that must be exported to.

        Returns
        -------
        list
            a list of strings for the lines that this input will occupy.
        """
        if hasattr(self, "_not_parsed"):
            lines = self._input.input_lines
            if lines and lines[-1] and not lines[-1][-1].isspace():
                lines = list(lines)
                lines[-1] = lines[-1] + " "
            return lines
        self.validate()
        self._update_values()
        self._tree.check_for_graveyard_comments()
        modifier_keywords = {
            cls._class_prefix(): cls for cls in self._INPUTS_TO_PROPERTY.keys()
        }

        def cleanup_last_line(ret):
            last_line = ret.splitlines()[-1]
            # check if adding to end of comment
            if last_line.lower().startswith("c ") and last_line[-1] != "\n":
                return ret + "\n" + " " * BLANK_SPACE_CONTINUE
            if not last_line[-1].isspace():
                return ret + " "
            return ret

        ret = ""
        with warnings.catch_warnings(record=True) as ws:

            for key, node in self._tree.nodes.items():
                if key != "parameters":
                    ret += node.format()
                else:
                    printed_importance = False
                    final_param = next(reversed(node.nodes.values()))
                    for param in node.nodes.values():
                        if (
                            param["classifier"].prefix.value.lower()
                            in modifier_keywords
                        ):
                            cls = modifier_keywords[
                                param["classifier"].prefix.value.lower()
                            ]
                            attr, _ = self._INPUTS_TO_PROPERTY[cls]
                            if attr == "_importance":
                                if printed_importance:
                                    continue
                                printed_importance = True
                            # add trailing space to comment if necessary
                            ret = cleanup_last_line(ret)
                            ret += "\n".join(
                                getattr(self, attr).format_for_mcnp_input(
                                    mcnp_version, param is not final_param
                                )
                            )
                        else:
                            # add trailing space to comment if necessary
                            ret = cleanup_last_line(ret)
                            ret += param.format()
            # check for accidental empty lines from subsequent cell modifiers that didn't print
        self._flush_line_expansion_warning(ret, ws)
        ret = "\n".join([l for l in ret.splitlines() if l.strip()])
        return self.wrap_string_for_mcnp(ret, mcnp_version, True)

    @args_checked
    @needs_full_cst
    def clone(
        self,
        clone_material: bool = False,
        clone_region: bool = False,
        starting_number: ty.PositiveInt = None,
        step: ty.PositiveInt = None,
        add_collect: bool = True,
    ):
        """Create a new almost independent instance of this cell with a new number.

        This relies mostly on ``copy.deepcopy``.
        All properties and attributes will be a deep copy unless otherwise requested.
        The one exception is this will still be internally linked to the original problem.
        Even if ``clone_region`` is ``True`` the actual region object will be a copy.
        This means that changes to the new cell's geometry will be independent, but may or may not
        refer to the original surfaces.

        .. versionadded:: 0.5.0

        Parameters
        ----------
        clone_material : bool
            Whether to create a new clone of the material.
        clone_region : bool
            Whether to clone the underlying objects (Surfaces, Cells) of
            this cell's region.
        starting_number : ty.PositiveInt
            The starting number to request for a new cell number.
        step : ty.PositiveInt
            the step size to use to find a new valid number.

        Returns
        -------
        Cell
            a cloned copy of this cell.
        """
        if starting_number is None:
            starting_number = (
                self._problem.cells.starting_number if self._problem else 1
            )
        if step is None:
            step = self._problem.cells.step if self._problem else 1
        # get which properties to copy over
        keys = set(vars(self))
        keys -= {"_material", "_not_parsed"}
        result = Cell.__new__(Cell)
        if clone_material:
            if self.material is not None:
                result._material = self._material.clone()
            else:
                result._material = None
        else:
            result._material = self._material
        special_keys = {"_surfaces", "_complements"}
        keys -= special_keys
        # the copied geometry must point to the new cell, not to a copy of this one.
        memo = {id(self): result}

        def num(obj):
            if isinstance(obj, ty.Integral):
                return obj
            return obj.number

        # copy simple stuff
        for key in keys:
            attr = getattr(self, key)
            setattr(result, key, copy.deepcopy(attr, memo))
        # Clear collection ref so cloned cell isn't linked to original collection
        # This prevents number conflict checks against the original collection
        # The clone will be properly linked when added to a collection
        result._collection_ref = None
        # copy geometry
        for special in special_keys:
            new_objs = []
            collection = getattr(self, special)
            region_change_map = {}
            # get starting number
            if not self._problem:
                child_starting_number = starting_number
            else:
                child_starting_number = None
            # ensure the new geometry gets mapped to the new surfaces
            for obj in collection:
                if clone_region:
                    new_obj = obj.clone(
                        starting_number=child_starting_number, step=step
                    )
                    # avoid num collision of problem isn't handling this.
                    if child_starting_number:
                        child_starting_number = new_obj.number + step
                else:
                    new_obj = obj
                region_change_map[num(obj)] = (obj, new_obj)
                new_objs.append(new_obj)
            setattr(result, special, type(collection)(new_objs))
            if self.geometry:
                result.geometry.remove_duplicate_surfaces(region_change_map)
        if self._problem:
            result.number = self._problem.cells.request_number(starting_number, step)
            if add_collect:
                self._problem.cells.append(result)
        else:
            for number in itertools.count(starting_number, step):
                result.number = number
                if number != self.number:
                    break
        return result
