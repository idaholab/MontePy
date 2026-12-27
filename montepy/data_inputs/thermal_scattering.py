# Copyright 2024-2026, Battelle Energy Alliance, LLC All Rights Reserved.
from __future__ import annotations
import warnings

import montepy
from montepy.utilities import *
from montepy.data_inputs.data_input import DataInputAbstract, InitInput
from montepy.input_parser.thermal_parser import ThermalParser
from montepy import mcnp_object
from montepy.exceptions import *
import montepy.types as ty
from montepy.utilities import *
from typing import TYPE_CHECKING

# circular imports: montepy/__init__.py binds these names at runtime for beartype
if TYPE_CHECKING:
    from montepy.data_inputs.material import Material


class ThermalScatteringLaw(DataInputAbstract):
    """Class to hold MT Inputs

    This is designed to be called two ways.
    The first is with a read input file using input_card, comment
    The second is after a read with a material and a comment (using named inputs)

    MCNP Manual references
    ----------------------

    .. mcnp-manuals::

       :632: 5.6.2
       :631: 5.6.2
       :63: 5.6.2
       :62: 110
       :4c: 377
       :4b: 337
       :3a: 264
       :2: 171

    .. versionchanged:: 1.6.0

        Added ``jit_parse`` parameter

    Parameters
    ----------
    input : Input | str
        the Input object representing this data input
    material : Material
        the parent Material object that owns this
    jit_parse : bool
        Parse the object just-in-time, when the information is actually needed, if True.
    """

    _parser = ThermalParser

    def __init__(
        self,
        input: InitInput = "",
        material: Material | None = None,
        *,
        jit_parse: bool = True,
    ):
        super().__init__(input, jit_parse=jit_parse)
        if material is not None:
            self._parent_material = material

    _KEYS_TO_PRESERVE = {"_parent_material"}

    def _init_blank(self):
        self._old_number = self._generate_default_node(int, -1)
        self._parent_material = None
        self._scattering_laws = []

    def _parse_tree(self):
        super()._parse_tree()
        self._old_number = self._input_number
        self._scattering_laws = self._tree["data"].nodes

    def _jit_light_init(self, input: Input):
        super()._jit_light_init(input)
        self._old_number = self._input_number

    @staticmethod
    def _class_prefix():
        return "mt"

    @staticmethod
    def _has_number():
        return True

    @staticmethod
    def _has_classifier():
        return 0

    @make_prop_val_node("_old_number")
    def old_number(self):
        """The material number from the file

        Returns
        -------
        int
        """
        pass

    @property
    def parent_material(self):
        """The Material object this is tied to.

        Returns
        -------
        Material
        """
        return self._parent_material

    @property
    @needs_full_ast
    def thermal_scattering_laws(self) -> list[str]:
        """The thermal scattering laws to use for this material as strings.

        Returns
        -------
        list[str]
        """
        ret = []
        for law in self._scattering_laws:
            ret.append(law.value)
        return ret

    @thermal_scattering_laws.setter
    @needs_full_cst
    @beartype
    def thermal_scattering_laws(
        self, laws: ty.Annotated[ty.Iterable[str], ty.every(str)]
    ):
        self._scattering_laws.clear()
        for law in laws:
            self._scattering_laws.append(self._generate_default_node(str, law))

    @needs_full_cst
    def add_scattering_law(self, law):
        """Adds the requested scattering law to this material

        Parameters
        ----------
        law : str
            the thermal scattering law to add.
        """
        self._scattering_laws.append(self._generate_default_node(str, law))

    def validate(self):
        if len(self._scattering_laws) == 0:
            if self.parent_material is not None:
                message = f"No thermal scattering laws given for MT{self.parent_material.number}."
            else:
                message = f"No thermal scattering laws given for thermal scattering {hex(id(self))}"
            raise IllegalState(message)

    def format_for_mcnp_input(self, mcnp_version):
        if hasattr(self, "_not_parsed"):
            self.full_parse()
        return super().format_for_mcnp_input(mcnp_version)

    def _update_values(self):
        if self.parent_material is not None:
            self._tree["classifier"].number.value = self.parent_material.number
        else:
            raise MalformedInputError(
                self._input,
                f"MT{self.old_number} input is detached from a parent material",
            )

    @beartype
    def _link_to_parent(self, mat: Material):
        if mat.thermal_scattering:
            warnings.warn(
                f"Multiple MT inputs were specified for this material: {self.old_number}.",
                MalformedInputWarning,
            )
        self._parent_material = mat
