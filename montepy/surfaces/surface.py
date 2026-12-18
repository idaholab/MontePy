# Copyright 2024-2026, Battelle Energy Alliance, LLC All Rights Reserved.
from __future__ import annotations
import copy
import functools
from collections.abc import Callable
from dataclasses import dataclass, field, replace
import math
import numpy as np
from typing import Annotated, Any, Union
import warnings

import montepy
import montepy._check_value as cv
from montepy.data_inputs import transform
from montepy.exceptions import *
from montepy.input_parser.surface_parser import JitSurfParser, SurfaceParser
from montepy.input_parser import syntax_node
from montepy._exception_context import _ExceptionContextAdder
from montepy.numbered_mcnp_object import Numbered_MCNP_Object, InitInput
from montepy.surfaces import half_space
from montepy.surfaces.surface_type import SurfaceType
from montepy.utilities import *
import montepy.types as ty


def _surf_type_validator(self, surf_type):
    if surf_type not in self._allowed_surface_types():
        raise ValueError(
            f"{type(self).__name__} must be a surface of type: {[e.value for e in self._allowed_surface_types()]}"
        )


@dataclass
class _Param:
    """Specification for one of a surface type's parameters.

    ``index`` is where the parameter is found in the surface constants:
    an ``int`` for a single value, or a ``slice`` for a tuple of values.
    ``type`` is the type annotation enforced by ``args_checked`` when the
    parameter is set. For a tuple it applies to each element.
    ``cast`` is the type that single values are converted to.
    ``aliases`` maps additional property names for the same data to their
    descriptions.
    ``counts`` is for surfaces that can be given in multiple forms. It lists
    the numbers of surface constants for which this parameter exists.
    ``None`` means it always exists.
    ``available`` is for forms that aren't determined by the number of surface
    constants. It is given the list of surface constant nodes, and returns
    whether this parameter exists.
    """

    name: str
    index: int | slice
    description: str
    type: Any = ty.Real
    aliases: dict[str, str] = field(default_factory=dict)
    counts: tuple[int, ...] = None
    cast: type = float
    available: Callable = None

    def exists_in(self, constants: list) -> bool:
        """Whether this parameter exists for the given surface constants."""
        if self.counts is not None and len(constants) not in self.counts:
            return False
        return self.available is None or self.available(constants)

    def with_aliases(self):
        """This parameter, followed by a parameter for each of its aliases."""
        yield self
        for name, description in self.aliases.items():
            yield replace(self, name=name, description=description, aliases={})

    @property
    def is_tuple(self):
        return isinstance(self.index, slice)

    @property
    def length(self):
        return self.index.stop - self.index.start if self.is_tuple else 1


@dataclass
class _SurfaceTypeSpec:
    """
    Specification for a class for a surface type.

    Parameters are inherited from the parent class's specification, so a
    child class only needs to list the parameters it adds. A parameter with
    the same name as an inherited one replaces it.

    The number of surface constants is determined by the parameters.
    ``counts`` only needs to be given for surfaces that can be given in
    multiple forms, and lists every valid number of surface constants.
    It is also inherited.
    """

    surface_types: set[SurfaceType]
    params: list[_Param] = field(default_factory=list)
    equation: Callable = None
    counts: tuple[int, ...] = None


class _SurfaceClassFactory(_ExceptionContextAdder):
    """A metaclass for building :class:`Surface` instances.

    This will take a specification and add the necessary properties
    to the class. It will load the required class attributes so that
    the init function is able to load the right data into the new attributes.
    """

    def __new__(cls, name, bases, namespace, spec: _SurfaceTypeSpec = None, **kwargs):
        if spec is None:
            return super().__new__(cls, name, bases, namespace, **kwargs)
        params = {}
        for base in reversed(bases):
            params.update(getattr(base, "_PARAM_SPECS", {}))
        for param in spec.params:
            params.update({p.name: p for p in param.with_aliases()})
        _SurfaceClassFactory.build_params_props(namespace, params.values())
        namespace["_PARAM_SPECS"] = params
        namespace["_NUM_PARAMS"] = max(
            p.index.stop if p.is_tuple else p.index + 1 for p in params.values()
        )
        if spec.counts is not None:
            namespace["_VALID_COUNTS"] = spec.counts
        namespace["_ALLOWED_SURFACE_TYPES"] = spec.surface_types
        namespace["__equation"] = spec.equation
        # default surface_type scenario
        if len(spec.surface_types) == 1:
            surf_type = next(iter(spec.surface_types))
            namespace["_surface_type"] = surf_type

            def __init__(
                self,
                input: InitInput = None,
                number: ty.PositiveInt = None,
                *,
                jit_parse: bool = True,
            ):
                Surface.__init__(
                    self,
                    input,
                    number,
                    surface_type=surf_type,
                    jit_parse=jit_parse,
                    **kwargs,
                )

            namespace["__init__"] = __init__
        return super().__new__(cls, name, bases, namespace, **kwargs)

    @classmethod
    def build_params_props(metaclass, namespace, params):
        for param in params:
            if param.is_tuple:
                build = metaclass.build_tuple_prop
            else:
                build = metaclass.build_scalar_prop
            prop = build(param, namespace["__qualname__"])
            if param.counts is not None or param.available is not None:
                prop = metaclass.restrict_to_form(prop, param)
            namespace[param.name] = prop

    @classmethod
    def restrict_to_form(metacls, prop, param):
        """Guards a property so it is only used with the forms that have it."""

        @needs_full_ast
        @functools.wraps(prop.fget)
        def getter(self):
            if not param.exists_in(self._surface_constants):
                return self._get_param_not_in_form(param.name)
            return prop.fget(self)

        @needs_full_cst
        @functools.wraps(prop.fset)
        def setter(self, value):
            if not param.exists_in(self._surface_constants):
                raise IllegalState(self._param_not_in_form_message(param.name))
            prop.fset(self, value)

        return property(getter, setter, doc=prop.__doc__)

    @classmethod
    def build_tuple_prop(metacls, param, owner):
        attr_name = f"_{param.name}"
        base_func = metacls.gen_tuple_getter(attr_name)
        base_func.__name__ = param.name
        base_func.__doc__ = base_func.__doc__.format(
            description=param.description,
            tuple_str=", ".join(["float"] * param.length),
        )

        def setter(self, value):
            cv.check_length(
                f"{owner}.{param.name}", param.name, value, param.length, param.length
            )
            # convert everything first so that a failure doesn't leave a partial update
            converted = [float(x) for x in value]
            for node, val in zip(getattr(self, attr_name), converted):
                node.value = val

        setter = metacls.check_setter(setter, param, owner, ty.Sequence[param.type])
        return property(base_func, setter)

    @classmethod
    def build_scalar_prop(metacls, param, owner):
        attr_name = f"_{param.name}"
        if param.cast is int:
            base_func = metacls.gen_integer_getter(attr_name)
        else:
            base_func = metacls.gen_scalar_getter()
        base_func.__name__ = param.name
        base_func.__doc__ = base_func.__doc__.format(description=param.description)

        return make_prop_val_node(attr_name, param.type, param.cast)(base_func)

    @classmethod
    def check_setter(metacls, setter, param, owner, annotation):
        """Applies ``args_checked`` to a generated setter, using the given annotation."""
        setter.__name__ = param.name
        setter.__qualname__ = f"{owner}.{param.name}"
        setter.__annotations__ = {"value": annotation}
        return needs_full_cst(args_checked(setter))

    @classmethod
    def gen_scalar_getter(meta_class):
        def dummy_function(self) -> float:
            """
            {description}

            .. versionchanged:: 1.6.0

                Can be set with any :class:`numbers.Real`.

            Returns
            -------
            float
            """
            pass

        return dummy_function

    @classmethod
    def gen_integer_getter(meta_class, hidden_param):
        def dummy_integer_function(self) -> int:
            """
            {description}

            .. versionchanged:: 1.6.0

                This is now an integer, and is validated when set.

            Returns
            -------
            int
            """
            value = getattr(self, hidden_param).value
            # values are parsed as floats; leave anything invalid as it was read
            if isinstance(value, float) and value.is_integer():
                return int(value)
            return value

        return dummy_integer_function

    @classmethod
    def gen_tuple_getter(meta_class, hidden_param):
        @needs_full_ast
        def dummy_tuple_function(self) -> float:
            """
            {description}

            .. versionchanged:: 1.6.0

                Values are type checked as :class:`numbers.Real`.

            Returns
            -------
            tuple[{tuple_str}]
            """
            data = getattr(self, hidden_param)
            return tuple(x.value for x in data)

        return dummy_tuple_function


_PLANE_TYPES = {SurfaceType.P, SurfaceType.PX, SurfaceType.PY, SurfaceType.PZ}


def _validate_periodic_surface(surface, partner):
    for surf in (surface, partner):
        if not isinstance(surf, (AxisPlane, GeneralPlane)):
            raise TypeError(
                f"periodic_surface can only be set between planes, but got {type(surf).__name__}: {surf}"
            )
    for surf in (surface, partner):
        if surf.transform is not None:
            raise IllegalState(
                f"Surface {surf.number} has a transform, and periodic planes cannot have a transform."
            )


def _validate_transform_not_periodic(surface, value):
    if surface.periodic_surface is not None:
        raise IllegalState(
            f"Surface {surface.number} is periodic, and periodic planes cannot have a transform. "
            "Delete its periodic_surface first."
        )


class Surface(Numbered_MCNP_Object, metaclass=_SurfaceClassFactory):
    """Object to hold a single MCNP surface

    MCNP Manual references
    ----------------------

    .. mcnp-manuals::

       :632sec: 5.3
       :631sec: 5.3
       :63sec: 5.3
       :62: 57
       :4c: 266
       :4b: 240
       :3a: 185
       :2: 131
       :1: 16

    .. versionchanged:: 1.0.0

        Added number parameter

    .. versionchanged:: 1.6.0

        Added ``jit_parse`` parameter

    Parameters
    ----------
    input : InitInput
        The Input object representing the input
    number : PositiveInt
        The number to set for this object.
    surface_type: SurfaceType | str
        The surface_type to set for this object
    jit_parse : bool
        Parse the object just-in-time, when the information is actually needed, if True.
    """

    _JitParser = JitSurfParser
    _BLOCK_TYPE = montepy.input_parser.block_type.BlockType.SURFACE
    _PARAM_SPECS: dict = {}
    _NUM_PARAMS: int = 0
    _ALLOWED_SURFACE_TYPES: set = None
    _VALID_COUNTS: tuple = None

    _POINTER_ATTRS = {"transform", "periodic_surface"}

    @staticmethod
    def _parent_collections():
        return (("cells", "surfaces", True), ("surfaces", "periodic_surface", False))

    @args_checked
    def __init__(
        self,
        input: InitInput = None,
        number: ty.PositiveInt = None,
        surface_type: SurfaceType | str = None,
        *,
        jit_parse: bool = True,
    ):
        super().__init__(
            input,
            number=number,
            surface_type=surface_type,
            jit_parse=jit_parse,
        )

    @staticmethod
    def _parser():
        return SurfaceParser()

    def _init_blank(self):
        self._CHILD_OBJ_MAP = {
            "periodic_surface": Surface,
            "transform": transform.Transform,
        }
        self._BLOCK_TYPE = montepy.input_parser.block_type.BlockType.SURFACE
        self._periodic_surface = None
        self._old_periodic_surface = self._generate_default_node(int, None)
        self._old_periodic_surface.is_negatable_identifier = True
        self._transform = None
        self._old_transform_number = self._generate_default_node(int, None)
        self._old_transform_number.is_negatable_identifier = True
        self._is_reflecting = False
        self._is_white_boundary = False
        self._surface_constants = []
        self._surface_type = self._generate_default_node(str, None)
        self._modifier = self._generate_default_node(str, None)

    def _parse_tree(self):
        self._number = self._tree["surface_num"]["number"]
        self._number.convert_to_int()
        self._old_number = copy.deepcopy(self._number)
        if "modifier" in self._tree["surface_num"]:
            self._modifier = self._tree["surface_num"]["modifier"]
            if self._modifier.value == "*":
                self._is_reflecting = True
            elif self._number.token and "+" in self._number.token:
                self._is_white_boundary = True
                self._number._token = self._number.token.replace("+", "")
                self._modifier = self._generate_default_node(str, "+", None, True)
                self._tree["surface_num"].nodes["modifier"] = self._modifier
        self._surface_type = self._tree["surface_type"]
        # parse the parameters
        for entry in self._tree["data"]:
            self._surface_constants.append(entry)
        self._enforce_values()
        self._load_constants()

    def _jit_light_init(self, input: Input):
        super()._jit_light_init(input)
        self._enforce_values()
        return self

    def _enforce_values(self):
        num = self._number.value if hasattr(self, "_number") else None
        try:
            if num is not None:
                assert num > 0
        except AssertionError:
            raise MalformedInputError(
                self._input,
                f"{num} could not be parsed as a valid surface number.",
            )
        if hasattr(self, "_tree"):
            if "pointer" in self._tree and self._tree["pointer"].value is not None:
                val = self._tree["pointer"]
                val.is_negatable_identifier = True
                if val.is_negative:
                    self._old_periodic_surface = val
                else:
                    self._old_transform_number = val
            if "surface_type" in self._tree:
                self._surface_type = self._tree["surface_type"]
        if not hasattr(self, "_surface_type"):
            return
        # parse surface mnemonic
        try:
            # enforce enums
            self._surface_type.convert_to_enum(
                SurfaceType, allow_none=True, switch_to_upper=True
            )
        # this should never be reached due to SLY rules.
        # still if it is somehow reached this error is more helpful to the user.
        except ValueError:  # pragma: no cover
            raise MalformedInputError(
                self._input,
                f"{self._surface_type.value} could not be parsed as a surface type mnemonic.",
            )
        surf_type_val = self._surface_type.value
        if (
            surf_type_val is not None
            and surf_type_val not in self._allowed_surface_types()
        ):
            raise ValueError(
                f"{type(self).__name__} must be a surface of type: {[e.value for e in self._allowed_surface_types()]}"
            )
        self._enforce_periodic_is_plane(surf_type_val)

    def _enforce_periodic_is_plane(self, surf_type):
        if surf_type is None or self._old_periodic_surface.value is None:
            return
        if surf_type not in _PLANE_TYPES:
            raise MalformedInputError(
                self._input,
                f"Surface {self._number.value} is periodic, but is a {surf_type.value}. "
                "Periodic surfaces must be planes.",
            )

    def _load_constants(self):
        if self._PARAM_SPECS:
            self._load_params()

    def _load_params(self):
        self._enforce_constants()
        for param in self._PARAM_SPECS.values():
            data = self._surface_constants[param.index]
            if param.is_tuple:
                data = tuple(data)
            setattr(self, f"_{param.name}", data)

    def _enforce_constants(self, _validation_call=False):
        if not self._PARAM_SPECS:
            return
        valid = self._VALID_COUNTS or (self._number_of_params(),)
        given = len(self._surface_constants)
        if given not in valid:
            message = (
                f"{type(self).__name__} must be given {' or '.join(map(str, valid))} "
                f"surface constants, but {given} were given"
            )
            if _validation_call:
                raise IllegalState(message)
            raise ValueError(message)

    def _param_not_in_form_message(self, name: str) -> str:
        return (
            f"{name} is not defined for surface {self.number}, "
            f"which is given with {len(self._surface_constants)} surface constants."
        )

    def _get_param_not_in_form(self, name: str):
        """Called when getting a parameter that this form of the surface doesn't have."""
        return None

    @classmethod
    def _number_of_params(cls):
        """
        The number of defaults parameters to load into the syntax tree.

        Returns
        -------
        int
        """
        return cls._NUM_PARAMS

    @classmethod
    def _allowed_surface_types(cls):
        """
        The allowed surface types for this surface type.

        Returns
        -------
        set[SurfaceType]
        """
        if cls._ALLOWED_SURFACE_TYPES is None:
            return set(SurfaceType)
        return cls._ALLOWED_SURFACE_TYPES

    def _generate_default_tree(
        self, number: int = None, surface_type: SurfaceType | str = None
    ):
        """
        Creates a default syntax tree.

        Parameters
        ----------
        number: int
            the default number for the syntax tree, should be passed from __init__
        surface_type: SurfaceType | str
            The surface_type to set for this object

        Other Parameters
        ----------------
        self._number_of_params: int
            the number of surface constants in the default syntax tree.
        """
        data = syntax_node.ListNode("surf list")
        for _ in range(self._number_of_params()):
            data.append(self._generate_default_node(float, None))
        num = self._generate_default_node(int, number)
        num.is_negatable_identifier = True
        pointer = self._generate_default_node(int, None)
        pointer.is_negatable_identifier = True
        if surface_type is not None:
            if isinstance(surface_type, SurfaceType):
                surface_type = surface_type.value
        surf_type = self._generate_default_node(str, surface_type)
        surf_num = syntax_node.SyntaxNode(
            "surf_num",
            {
                "modifier": syntax_node.ValueNode(None, str, never_pad=True),
                "number": num,
            },
        )
        self._tree = syntax_node.SyntaxNode(
            "Surf tree",
            {
                "start_pad": syntax_node.PaddingNode(),
                "surface_num": surf_num,
                "pointer": pointer,
                "surface_type": surf_type,
                "data": data,
            },
        )

    @make_prop_val_node(
        "_surface_type", (SurfaceType, str), SurfaceType, validator=_surf_type_validator
    )
    def surface_type(self):
        """The mnemonic for the type of surface.

        E.g. :attr:`~montepy.SurfaceType.CZ`, :attr:`~montepy.SurfaceType.CZ` etc.

        Returns
        -------
        SurfaceType
        """
        pass

    @make_prop_pointer("_is_reflecting", bool)
    @needs_full_ast
    def is_reflecting(self):
        """If true this surface is a reflecting boundary.

        Returns
        -------
        bool
        """
        pass

    @make_prop_pointer("_is_white_boundary", bool)
    @needs_full_ast
    def is_white_boundary(self):
        """If true this surface is a white boundary.

        Returns
        -------
        bool
        """
        pass

    @property
    @needs_full_ast
    def surface_constants(self):
        """The constants defining the surface

        Returns
        -------
        list
        """
        ret = []
        for val in self._surface_constants:
            ret.append(val.value)
        return ret

    @surface_constants.setter
    @args_checked
    @needs_full_cst
    def surface_constants(self, constants: ty.Sequence[ty.Real]):
        if len(constants) != len(self._surface_constants):
            raise ValueError(f"Cannot change the length of the surface constants.")
        for i, value in enumerate(constants):
            self._surface_constants[i].value = value

    @make_prop_val_node("_old_transform_number")
    @needs_full_ast
    def old_transform_number(self):
        """The transformation number for this surface in the original file.

        Returns
        -------
        int
        """
        pass

    @make_prop_val_node("_old_periodic_surface")
    @needs_full_ast
    def old_periodic_surface(self):
        """The surface number this is periodic with reference to in the original file.

        Returns
        -------
        int
        """
        pass

    # TODO handle case of deleting value, but the access looks for old value again.
    @prop_pointer_from_problem(
        "_periodic_surface",
        "old_periodic_surface",
        "surfaces",
        types=object,
        validator=_validate_periodic_surface,
        deletable=True,
    )
    @needs_full_ast
    def periodic_surface(self):
        """The surface that this surface is periodic with respect to

        Both this surface and the periodic surface must be planes
        (:class:`~montepy.AxisPlane` or :class:`~montepy.GeneralPlane`),
        but they do not need to be the same class.

        .. versionchanged:: 1.6.0
            Any plane class can be paired with any other plane class, e.g., a ``PX`` with a ``P``.
            Setting it on a surface that is not a plane, or to a surface that is not a plane, now raises a
            :class:`TypeError`.
            Setting it when either surface has a transform now raises an :class:`~montepy.exceptions.IllegalState`.

        Returns
        -------
        Surface

        Raises
        ------
        TypeError
            If this surface or the given surface is not a plane.
        IllegalState
            If this surface or the given surface has a :attr:`transform`.

        See Also
        --------

        * :manual63:`5.3.1`
        """
        pass

    @periodic_surface.deleter
    @needs_full_cst
    def periodic_surface(self):
        self._periodic_surface = None
        self._old_periodic_surface.value = None

    @prop_pointer_from_problem(
        "_transform",
        "old_transform_number",
        "transforms",
        transform.Transform,
        validator=_validate_transform_not_periodic,
        deletable=True,
    )
    @needs_full_ast
    def transform(self):
        """The Transform object that translates this surface

        Periodic planes cannot have a transform (:manual63:`5.3.1`).

        .. versionchanged:: 1.6.0
            Setting it on a surface with a :attr:`periodic_surface` now raises an
            :class:`~montepy.exceptions.IllegalState`.

        Returns
        -------
        Transform

        Raises
        ------
        IllegalState
            If this surface has a :attr:`periodic_surface`.
        """
        pass

    @transform.deleter
    @needs_full_cst
    def transform(self):
        self._transform = None
        self._old_transform_number.value = None

    @make_prop_val_node("_old_number")
    def old_number(self):
        """The surface number that was used in the read file

        Returns
        -------
        int
        """
        pass

    @property
    def cells(self):
        """A generator of Cells that use this surface.

        Returns
        -------
        collections.abc.Generator
        """
        if self._problem:
            for cell in self._problem.cells:
                if self in cell.surfaces:
                    yield cell

    def validate(self):
        if self.number is None or self.number < 1:
            raise IllegalState(
                f"Surface: {self.number} does not have a valid number set."
            )
        if self.surface_type is None:
            raise IllegalState(
                f"Surface: {self.number} does not have a surface type set."
            )
        self._enforce_constants(_validation_call=True)
        if any(c is None for c in self.surface_constants):
            raise IllegalState(
                f"Surface: {self.number} does not have all required constants set."
            )

    def _update_values(self):
        modifier = self._tree["surface_num"]["modifier"]
        if self.is_reflecting:
            modifier.value = "*"
        elif self.is_white_boundary:
            modifier.value = "+"
        else:
            modifier.value = ""
        if self.transform is not None:
            self._old_transform_number.value = self.transform.number
            self._old_transform_number.is_negative = False
            self._tree.nodes["pointer"] = self._old_transform_number
        elif self.periodic_surface is not None:
            self._old_periodic_surface.value = self.periodic_surface.number
            self._old_periodic_surface.is_negative = True
            self._tree.nodes["pointer"] = self._old_periodic_surface
        else:
            self._tree.nodes["pointer"].value = None

    def __lt__(self, other):
        return self.number < other.number

    def __eq__(self, other):
        if not isinstance(other, type(self)):
            return False
        return (
            self.number == other.number
            and self.surface_type == other.surface_type
            and self.is_reflecting == other.is_reflecting
            and self.is_white_boundary == other.is_white_boundary
            and self.surface_constants == other.surface_constants
        )

    def __ne__(self, other):
        return not self == other

    @args_checked
    def find_duplicate_surfaces(
        self, surfaces: montepy.Surfaces, tolerance: ty.PositiveReal
    ):
        """Finds all surfaces that are effectively the same as this one.

        Parameters
        ----------
        surfaces : list
            a list of the surfaces to compare against this one.
        tolerance : float
            the amount of relative error to allow

        Returns
        -------
        list
            A list of the surfaces that are identical
        """
        if self.old_periodic_surface:
            return []
        ret = []
        # do not assume transform and periodic surfaces are the same.
        for surface in surfaces:
            if surface == self or surface.surface_type != self.surface_type:
                continue
            if surface.old_periodic_surface:
                continue
            # the same type of surface can be given in forms of different lengths
            if len(surface.surface_constants) != len(self.surface_constants):
                continue
            if (self.transform is None) != (surface.transform is None):
                continue
            if self.transform and not self.transform.equivalent(
                surface.transform, tolerance
            ):
                continue
            if np.all(
                np.isclose(
                    self.surface_constants,
                    surface.surface_constants,
                    rtol=tolerance,
                )
            ):
                ret.append(surface)
        return ret

    def __neg__(self):
        if not self.number or self.number <= 0:
            raise IllegalState(
                f"Surface number must be set for a surface to be used in a geometry definition."
            )
        return half_space.UnitHalfSpace(self, False, False)

    def __pos__(self):
        if not self.number or self.number <= 0:
            raise IllegalState(
                f"Surface number must be set for a surface to be used in a geometry definition."
            )
        return half_space.UnitHalfSpace(self, True, False)


# ---------------------------------------------------------------------------
# CylinderOnAxis  (CX, CY, CZ)
# ---------------------------------------------------------------------------

_cylinder_on_axis_spec = _SurfaceTypeSpec(
    surface_types={SurfaceType.CX, SurfaceType.CY, SurfaceType.CZ},
    params=[
        _Param(
            "radius",
            0,
            "The radius :math:`R` of the cylinder",
            type=ty.NonNegativeReal,
        )
    ],
)


class CylinderOnAxis(
    Surface, metaclass=_SurfaceClassFactory, spec=_cylinder_on_axis_spec
):
    """Represents surfaces CX, CY, CZ: an infinite cylinder whose axis lies on
    a coordinate axis.

    The surface equation (e.g. for CZ) is:

    .. math::

        x^2 + y^2 - R^2 = 0

    .. tip::

        Since version 1.4.0 this has not been the preferred class for working with ``CX``, ``CY``, and ``CZ`` surfaces.
        Instead :class:`~montepy.XCylinder`, :class:`~montepy.YCylinder`, and :class:`~montepy.ZCylinder` are preferred.
        There is no plan at this time to deprecate this class, but its use is not going to be promoted.

    .. versionchanged:: 1.0.0

        Added number parameter

    .. versionchanged:: 1.6.0

        Added ``jit_parse`` parameter

    Parameters
    ----------
    input : Input | str
        The Input object representing the input
    number : PositiveInt
        The number to set for this object.
    surface_type : SurfaceType | str
        The surface_type to set for this object
    jit_parse : bool
        Parse the object just-in-time, when the information is actually needed, if True.
    """


# ---------------------------------------------------------------------------
# XCylinder, YCylinder, ZCylinder  (CX, CY, CZ — axis-specific)
# ---------------------------------------------------------------------------

_x_cylinder_spec = _SurfaceTypeSpec(
    surface_types={SurfaceType.CX},
    equation=lambda x, y, z, c: y**2 + z**2 - c[0] ** 2,
)

_y_cylinder_spec = _SurfaceTypeSpec(
    surface_types={SurfaceType.CY},
    equation=lambda x, y, z, c: x**2 + z**2 - c[0] ** 2,
)

_z_cylinder_spec = _SurfaceTypeSpec(
    surface_types={SurfaceType.CZ},
    equation=lambda x, y, z, c: x**2 + y**2 - c[0] ** 2,
)


class XCylinder(CylinderOnAxis, metaclass=_SurfaceClassFactory, spec=_x_cylinder_spec):
    """Represents surface CX: an infinite cylinder whose axis is the X-axis.

    The surface equation is:

    .. math::

        y^2 + z^2 - R^2 = 0

    .. versionadded:: 1.4.0

    .. versionchanged:: 1.6.0

        Added ``jit_parse`` parameter

    Parameters
    ----------
    input : Input | str
        The Input object representing the input
    number : PositiveInt
        The number to set for this object.
    jit_parse : bool
        Parse the object just-in-time, when the information is actually needed, if True.
    """

    pass


class YCylinder(CylinderOnAxis, metaclass=_SurfaceClassFactory, spec=_y_cylinder_spec):
    """Represents surface CY: an infinite cylinder whose axis is the Y-axis.

    The surface equation is:

    .. math::

        x^2 + z^2 - R^2 = 0

    .. versionadded:: 1.4.0

    .. versionchanged:: 1.6.0

        Added ``jit_parse`` parameter

    Parameters
    ----------
    input : Input | str
        The Input object representing the input
    number : PositiveInt
        The number to set for this object.
    jit_parse : bool
        Parse the object just-in-time, when the information is actually needed, if True.
    """

    pass


class ZCylinder(CylinderOnAxis, metaclass=_SurfaceClassFactory, spec=_z_cylinder_spec):
    """Represents surface CZ: an infinite cylinder whose axis is the Z-axis.

    The surface equation is:

    .. math::

        x^2 + y^2 - R^2 = 0

    .. versionadded:: 1.4.0

    .. versionchanged:: 1.6.0

        Added ``jit_parse`` parameter

    Parameters
    ----------
    input : Input | str
        The Input object representing the input
    number : PositiveInt
        The number to set for this object.
    jit_parse : bool
        Parse the object just-in-time, when the information is actually needed, if True.
    """

    pass


# ---------------------------------------------------------------------------
# CylinderParAxis  (C/X, C/Y, C/Z)
# ---------------------------------------------------------------------------

_cylinder_par_axis_spec = _SurfaceTypeSpec(
    surface_types={SurfaceType.C_X, SurfaceType.C_Y, SurfaceType.C_Z},
    params=[
        _Param(
            "coordinates",
            slice(0, 2),
            "The two off-axis coordinates :math:`(a_1, a_2)` of the cylinder axis",
        ),
        _Param(
            "radius",
            2,
            "The radius :math:`R` of the cylinder",
            type=ty.NonNegativeReal,
        ),
    ],
)


class CylinderParAxis(
    Surface, metaclass=_SurfaceClassFactory, spec=_cylinder_par_axis_spec
):
    """Represents surfaces C/X, C/Y, C/Z: an infinite cylinder whose axis is
    parallel to a coordinate axis but offset from it.

    The surface equation (e.g. for C/Z) is:

    .. math::

        (x - x_0)^2 + (y - y_0)^2 - R^2 = 0

    .. tip::

        Since version 1.4.0 this has not been the preferred class for working with ``C/X``, ``C/Y``, and ``C/Z`` surfaces.
        Instead :class:`~montepy.XCylinderParAxis`, :class:`~montepy.YCylinderParAxis`, and :class:`~montepy.ZCylinderParAxis` are preferred.
        There is no plan at this time to deprecate this class, but its use is not going to be promoted.

    .. versionchanged:: 1.0.0

        Added number parameter

    .. versionchanged:: 1.6.0

        Added ``jit_parse`` parameter


    Parameters
    ----------
    input : InitInput
        The Input object representing the input
    number : PositiveInt
        The number to set for this object.
    surface_type : SurfaceType | str
        The surface type to set for this object
    jit_parse : bool
        Parse the object just-in-time, when the information is actually needed, if True.
    """

    COORDINATE_PAIRS = {
        SurfaceType.C_X: {0: "y", 1: "z"},
        SurfaceType.C_Y: {0: "x", 1: "z"},
        SurfaceType.C_Z: {0: "x", 1: "y"},
    }
    """Which coordinate corresponds to which axis for each cylinder type."""


# ---------------------------------------------------------------------------
# XCylinderParAxis, YCylinderParAxis, ZCylinderParAxis  (axis-specific)
# ---------------------------------------------------------------------------

_x_cylinder_par_axis_spec = _SurfaceTypeSpec(
    surface_types={SurfaceType.C_X},
    params=[
        _Param(
            "coordinates",
            slice(0, 2),
            r"The off-axis coordinates :math:`(y_0, z_0)` of the cylinder axis",
        ),
        _Param(
            "y",
            0,
            r"The :math:`y`-coordinate :math:`y_0` of the cylinder axis",
        ),
        _Param(
            "z",
            1,
            r"The :math:`z`-coordinate :math:`z_0` of the cylinder axis",
        ),
    ],
    equation=lambda x, y, z, c: (y - c[0]) ** 2 + (z - c[1]) ** 2 - c[2] ** 2,
)

_y_cylinder_par_axis_spec = _SurfaceTypeSpec(
    surface_types={SurfaceType.C_Y},
    params=[
        _Param(
            "coordinates",
            slice(0, 2),
            r"The off-axis coordinates :math:`(x_0, z_0)` of the cylinder axis",
        ),
        _Param(
            "x",
            0,
            r"The :math:`x`-coordinate :math:`x_0` of the cylinder axis",
        ),
        _Param(
            "z",
            1,
            r"The :math:`z`-coordinate :math:`z_0` of the cylinder axis",
        ),
    ],
    equation=lambda x, y, z, c: (x - c[0]) ** 2 + (z - c[1]) ** 2 - c[2] ** 2,
)

_z_cylinder_par_axis_spec = _SurfaceTypeSpec(
    surface_types={SurfaceType.C_Z},
    params=[
        _Param(
            "coordinates",
            slice(0, 2),
            r"The off-axis coordinates :math:`(x_0, y_0)` of the cylinder axis",
        ),
        _Param(
            "x",
            0,
            r"The :math:`x`-coordinate :math:`x_0` of the cylinder axis",
        ),
        _Param(
            "y",
            1,
            r"The :math:`y`-coordinate :math:`y_0` of the cylinder axis",
        ),
    ],
    equation=lambda x, y, z, c: (x - c[0]) ** 2 + (y - c[1]) ** 2 - c[2] ** 2,
)


class XCylinderParAxis(
    CylinderParAxis, metaclass=_SurfaceClassFactory, spec=_x_cylinder_par_axis_spec
):
    """Represents surface C/X: an infinite cylinder whose axis is parallel to
    the X-axis, offset to :math:`(y_0, z_0)`.

    The surface equation is:

    .. math::

        (y - y_0)^2 + (z - z_0)^2 - R^2 = 0

    .. versionadded:: 1.4.0

    .. versionchanged:: 1.6.0

        Added ``jit_parse`` parameter

    Parameters
    ----------
    input : Input | str
        The Input object representing the input
    number : PositiveInt
        The number to set for this object.
    jit_parse : bool
        Parse the object just-in-time, when the information is actually needed, if True.
    """

    pass


class YCylinderParAxis(
    CylinderParAxis, metaclass=_SurfaceClassFactory, spec=_y_cylinder_par_axis_spec
):
    """Represents surface C/Y: an infinite cylinder whose axis is parallel to
    the Y-axis, offset to :math:`(x_0, z_0)`.

    The surface equation is:

    .. math::

        (x - x_0)^2 + (z - z_0)^2 - R^2 = 0

    .. versionadded:: 1.4.0

    .. versionchanged:: 1.6.0

        Added ``jit_parse`` parameter

    Parameters
    ----------
    input : Input | str
        The Input object representing the input
    number : PositiveInt
        The number to set for this object.
    jit_parse : bool
        Parse the object just-in-time, when the information is actually needed, if True.
    """

    pass


class ZCylinderParAxis(
    CylinderParAxis, metaclass=_SurfaceClassFactory, spec=_z_cylinder_par_axis_spec
):
    """Represents surface C/Z: an infinite cylinder whose axis is parallel to
    the Z-axis, offset to :math:`(x_0, y_0)`.

    The surface equation is:

    .. math::

        (x - x_0)^2 + (y - y_0)^2 - R^2 = 0

    .. versionadded:: 1.4.0

    .. versionchanged:: 1.6.0

        Added ``jit_parse`` parameter

    Parameters
    ----------
    input : Input | str
        The Input object representing the input
    number : PositiveInt
        The number to set for this object.
    jit_parse : bool
        Parse the object just-in-time, when the information is actually needed, if True.
    """

    pass


# ---------------------------------------------------------------------------
# AxisPlane  (PX, PY, PZ)
# ---------------------------------------------------------------------------

_axis_plane_spec = _SurfaceTypeSpec(
    surface_types={SurfaceType.PX, SurfaceType.PY, SurfaceType.PZ},
    params=[
        _Param(
            "location",
            0,
            "The location :math:`D` of the plane along the axis",
            aliases={
                "D": "Alias for :attr:`location` following MCNP manual notation (:math:`D`)."
            },
        ),
    ],
)


class AxisPlane(Surface, metaclass=_SurfaceClassFactory, spec=_axis_plane_spec):
    """Represents surfaces PX, PY, PZ: a plane normal to a coordinate axis.

    The surface equation (e.g. for PZ) is:

    .. math::

        z - d = 0

    .. tip::

        Since version 1.4.0 this has not been the preferred class for working with ``PX``, ``PY``, and ``PZ`` surfaces.
        Instead :class:`~montepy.XPlane`, :class:`~montepy.YPlane`, and :class:`~montepy.ZPlane` are preferred.
        There is no plan at this time to deprecate this class, but its use is not going to be promoted.

    .. versionchanged:: 1.0.0

        Added number parameter

    .. versionchanged:: 1.6.0

        Added ``jit_parse`` parameter


    Parameters
    ----------
    input : Input | str
        The Input object representing the input
    number : PositiveInt
        The number to set for this object.
    surface_type : SurfaceType | str
        The surface_type to set for this object
    jit_parse : bool
        Parse the object just-in-time, when the information is actually needed, if True.
    """

    COORDINATE = {SurfaceType.PX: "x", SurfaceType.PY: "y", SurfaceType.PZ: "z"}
    """Maps surface type to the axis name for the plane's location."""


# ---------------------------------------------------------------------------
# XPlane, YPlane, ZPlane  (PX, PY, PZ — axis-specific)
# ---------------------------------------------------------------------------

_x_plane_spec = _SurfaceTypeSpec(
    surface_types={SurfaceType.PX},
    params=[
        _Param(
            "x",
            0,
            "The :math:`x`-intercept :math:`D` of the plane",
        ),
    ],
    equation=lambda x, y, z, c: x - c[0],
)

_y_plane_spec = _SurfaceTypeSpec(
    surface_types={SurfaceType.PY},
    params=[
        _Param(
            "y",
            0,
            "The :math:`y`-intercept :math:`D` of the plane",
        ),
    ],
    equation=lambda x, y, z, c: y - c[0],
)

_z_plane_spec = _SurfaceTypeSpec(
    surface_types={SurfaceType.PZ},
    params=[
        _Param(
            "z",
            0,
            "The :math:`z`-intercept :math:`D` of the plane",
        ),
    ],
    equation=lambda x, y, z, c: z - c[0],
)


class XPlane(AxisPlane, metaclass=_SurfaceClassFactory, spec=_x_plane_spec):
    """Represents surface PX: a plane normal to the X-axis.

    The surface equation is:

    .. math::

        x - D = 0

    .. versionadded:: 1.4.0

    .. versionchanged:: 1.6.0

        Added ``jit_parse`` parameter

    Parameters
    ----------
    input : InitInput
        The Input object representing the input
    number : PositiveInt
        The number to set for this object.
    jit_parse : bool
        Parse the object just-in-time, when the information is actually needed, if True.
    """

    pass


class YPlane(AxisPlane, metaclass=_SurfaceClassFactory, spec=_y_plane_spec):
    """Represents surface PY: a plane normal to the Y-axis.

    The surface equation is:

    .. math::

        y - D = 0

    .. versionadded:: 1.4.0

    .. versionchanged:: 1.6.0

        Added ``jit_parse`` parameter

    Parameters
    ----------
    input : InitInput
        The Input object representing the input
    number : PositiveInt
        The number to set for this object.
    jit_parse : bool
        Parse the object just-in-time, when the information is actually needed, if True.
    """

    pass


class ZPlane(AxisPlane, metaclass=_SurfaceClassFactory, spec=_z_plane_spec):
    """Represents surface PZ: a plane normal to the Z-axis.

    The surface equation is:

    .. math::

        z - D = 0

    .. versionadded:: 1.4.0

    .. versionchanged:: 1.6.0

        Added ``jit_parse`` parameter

    Parameters
    ----------
    input : InitInput
        The Input object representing the input
    number : PositiveInt
        The number to set for this object.
    jit_parse : bool
        Parse the object just-in-time, when the information is actually needed, if True.
    """

    pass


# ---------------------------------------------------------------------------
# GeneralPlane  (P)
# ---------------------------------------------------------------------------

_general_plane_spec = _SurfaceTypeSpec(
    surface_types={SurfaceType.P},
    counts=(4, 9),
    params=[
        _Param(
            "A",
            0,
            "Coefficient :math:`A` in :math:`Ax + By + Cz - D = 0`",
            counts=(4,),
        ),
        _Param(
            "B",
            1,
            "Coefficient :math:`B` in :math:`Ax + By + Cz - D = 0`",
            counts=(4,),
        ),
        _Param(
            "C",
            2,
            "Coefficient :math:`C` in :math:`Ax + By + Cz - D = 0`",
            counts=(4,),
        ),
        _Param(
            "D",
            3,
            "Offset :math:`D` in :math:`Ax + By + Cz - D = 0`",
            counts=(4,),
            aliases={"offset": "Alias for :attr:`D`"},
        ),
        _Param(
            "normal",
            slice(0, 3),
            "Normal vector :math:`(A, B, C)` of the plane",
            counts=(4,),
        ),
    ],
    equation=lambda x, y, z, c: c[0] * x + c[1] * y + c[2] * z - c[3],
)


class GeneralPlane(Surface, metaclass=_SurfaceClassFactory, spec=_general_plane_spec):
    """Represents surface P: a general plane.

    The surface equation is:

    .. math::

        Ax + By + Cz - D = 0

    May also be defined by three points (9 surface constants).
    In that case the coefficients are not available, and accessing
    :attr:`A`, :attr:`B`, :attr:`C`, :attr:`D`, :attr:`offset`, or :attr:`normal`
    will raise :class:`~montepy.exceptions.IllegalState`.
    The points can be accessed with :attr:`surface_constants`.

    .. versionchanged:: 1.0.0

        Added number parameter

    .. versionchanged:: 1.6.0

        Added ``jit_parse`` parameter.
        The coefficients can no longer be accessed for a plane defined by three points.

    Parameters
    ----------
    input : InitInput
        The Input object representing the input
    number : PositiveInt
        The number to set for this object.
    jit_parse : bool
        Parse the object just-in-time, when the information is actually needed, if True.
    """

    def _param_not_in_form_message(self, name: str) -> str:
        return (
            f"{name} is not available for surface {self.number}, because it is not "
            "defined by the coefficients of Ax + By + Cz - D = 0, but by three points. "
            "Use surface_constants to access the points."
        )

    def _get_param_not_in_form(self, name: str):
        # the entries exist, but mean something else, so don't return None
        raise IllegalState(self._param_not_in_form_message(name))

    def _enforce_constants(self, _validation_call=False):
        given = len(self._surface_constants)
        if given > 9:
            warnings.warn(
                f"A GeneralPlane must have either 4 or 9 surface constants. "
                f"{given} constants are provided.",
                SurfaceConstantsWarning,
            )
        else:
            super()._enforce_constants(_validation_call)


# ---------------------------------------------------------------------------
# SphereAtOrigin  (SO)
# ---------------------------------------------------------------------------

_sphere_at_origin_spec = _SurfaceTypeSpec(
    surface_types={SurfaceType.SO},
    params=[
        _Param(
            "radius",
            0,
            "The radius :math:`R` of the sphere",
            type=ty.NonNegativeReal,
        ),
    ],
    equation=lambda x, y, z, c: x**2 + y**2 + z**2 - c[0] ** 2,
)


class SphereAtOrigin(
    Surface, metaclass=_SurfaceClassFactory, spec=_sphere_at_origin_spec
):
    """Represents surface SO: a sphere centered at the origin.

    The surface equation is:

    .. math::

        x^2 + y^2 + z^2 - R^2 = 0

    .. versionadded:: 1.3.0

    .. versionchanged:: 1.6.0

        Added ``jit_parse`` parameter

    Parameters
    ----------
    input : InitInput
        The Input object representing the input
    number : PositiveInt
        The number to set for this object.
    jit_parse : bool
        Parse the object just-in-time, when the information is actually needed, if True.
    """

    pass


# ---------------------------------------------------------------------------
# GeneralSphere  (S)
# ---------------------------------------------------------------------------

_general_sphere_spec = _SurfaceTypeSpec(
    surface_types={SurfaceType.S},
    params=[
        _Param(
            "x",
            0,
            "The :math:`x`-coordinate of the sphere center :math:`x_0`",
        ),
        _Param(
            "y",
            1,
            "The :math:`y`-coordinate of the sphere center :math:`y_0`",
        ),
        _Param(
            "z",
            2,
            "The :math:`z`-coordinate of the sphere center :math:`z_0`",
        ),
        _Param(
            "center",
            slice(0, 3),
            "Center coordinates :math:`(x_0, y_0, z_0)` of the sphere",
            aliases={
                "coordinates": "Center coordinates :math:`(x_0, y_0, z_0)` of the sphere"
            },
        ),
        _Param(
            "radius",
            3,
            "The radius :math:`R` of the sphere",
            type=ty.NonNegativeReal,
        ),
    ],
    equation=lambda x, y, z, c: (x - c[0]) ** 2
    + (y - c[1]) ** 2
    + (z - c[2]) ** 2
    - c[3] ** 2,
)


class GeneralSphere(Surface, metaclass=_SurfaceClassFactory, spec=_general_sphere_spec):
    """Represents surface S: a general sphere.

    The surface equation is:

    .. math::

        (x - x_0)^2 + (y - y_0)^2 + (z - z_0)^2 - R^2 = 0

    .. versionadded:: 1.3.0

    .. versionchanged:: 1.6.0

        Added ``jit_parse`` parameter

    Parameters
    ----------
    input : InitInput
        The Input object representing the input
    number : PositiveInt
        The number to set for this object.
    jit_parse : bool
        Parse the object just-in-time, when the information is actually needed, if True.
    """

    pass


# ---------------------------------------------------------------------------
# SphereOnAxis  (SX, SY, SZ)
# ---------------------------------------------------------------------------

_sphere_on_axis_spec = _SurfaceTypeSpec(
    surface_types={SurfaceType.SX, SurfaceType.SY, SurfaceType.SZ},
    params=[
        _Param(
            "location",
            0,
            "The location :math:`x_0` (or :math:`y_0`, or :math:`z_0`) of the sphere center along the axis",
        ),
        _Param(
            "radius",
            1,
            "The radius :math:`R` of the sphere",
            type=ty.NonNegativeReal,
        ),
    ],
)


class SphereOnAxis(Surface, metaclass=_SurfaceClassFactory, spec=_sphere_on_axis_spec):
    """Represents surfaces SX, SY, SZ: a sphere centered on a coordinate axis.

    The surface equation (e.g. for SX) is:

    .. math::

        (x - x_0)^2 + y^2 + z^2 - R^2 = 0

    .. tip::

        Since version 1.4.0 this has not been the preferred class for working with ``SX``, ``SY``, and ``SZ`` surfaces.
        Instead :class:`~montepy.XSphere`, :class:`~montepy.YSphere`, and :class:`~montepy.ZSphere` are preferred.
        There is no plan at this time to deprecate this class, but its use is not going to be promoted.

    .. versionadded:: 1.3.0

    .. versionchanged:: 1.6.0

        Added ``jit_parse`` parameter

    Parameters
    ----------
    input : InitInput
        The Input object representing the input
    number : PositiveInt
        The number to set for this object.
    surface_type : Union[SurfaceType, str]
        The surface type to set for this object
    jit_parse : bool
        Parse the object just-in-time, when the information is actually needed, if True.
    """

    COORDINATE = {SurfaceType.SX: "x", SurfaceType.SY: "y", SurfaceType.SZ: "z"}
    """Maps surface type to the axis name for the sphere's center."""


# ---------------------------------------------------------------------------
# XSphere, YSphere, ZSphere  (SX, SY, SZ — axis-specific)
# ---------------------------------------------------------------------------

_x_sphere_spec = _SurfaceTypeSpec(
    surface_types={SurfaceType.SX},
    params=[
        _Param(
            "location",
            0,
            "The location :math:`x_0` of the sphere center along the axis",
        ),
        _Param(
            "x",
            0,
            "The :math:`x`-coordinate :math:`x_0` of the sphere center",
        ),
    ],
    equation=lambda x, y, z, c: (x - c[0]) ** 2 + y**2 + z**2 - c[1] ** 2,
)

_y_sphere_spec = _SurfaceTypeSpec(
    surface_types={SurfaceType.SY},
    params=[
        _Param(
            "location",
            0,
            "The location :math:`y_0` of the sphere center along the axis",
        ),
        _Param(
            "y",
            0,
            "The :math:`y`-coordinate :math:`y_0` of the sphere center",
        ),
    ],
    equation=lambda x, y, z, c: x**2 + (y - c[0]) ** 2 + z**2 - c[1] ** 2,
)

_z_sphere_spec = _SurfaceTypeSpec(
    surface_types={SurfaceType.SZ},
    params=[
        _Param(
            "location",
            0,
            "The location :math:`z_0` of the sphere center along the axis",
        ),
        _Param(
            "z",
            0,
            "The :math:`z`-coordinate :math:`z_0` of the sphere center",
        ),
    ],
    equation=lambda x, y, z, c: x**2 + y**2 + (z - c[0]) ** 2 - c[1] ** 2,
)


class XSphere(SphereOnAxis, metaclass=_SurfaceClassFactory, spec=_x_sphere_spec):
    """Represents surface SX: a sphere centered on the X-axis.

    The surface equation is:

    .. math::

        (x - x_0)^2 + y^2 + z^2 - R^2 = 0

    .. versionadded:: 1.4.0

    .. versionchanged:: 1.6.0

        Added ``jit_parse`` parameter

    Parameters
    ----------
    input : InitInput
        The Input object representing the input
    number : PositiveInt
        The number to set for this object.
    jit_parse : bool
        Parse the object just-in-time, when the information is actually needed, if True.
    """

    pass


class YSphere(SphereOnAxis, metaclass=_SurfaceClassFactory, spec=_y_sphere_spec):
    """Represents surface SY: a sphere centered on the Y-axis.

    The surface equation is:

    .. math::

        x^2 + (y - y_0)^2 + z^2 - R^2 = 0

    .. versionadded:: 1.4.0

    .. versionchanged:: 1.6.0

        Added ``jit_parse`` parameter

    Parameters
    ----------
    input : InitInput
        The Input object representing the input
    number : PositiveInt
        The number to set for this object.
    jit_parse : bool
        Parse the object just-in-time, when the information is actually needed, if True.
    """

    pass


class ZSphere(SphereOnAxis, metaclass=_SurfaceClassFactory, spec=_z_sphere_spec):
    """Represents surface SZ: a sphere centered on the Z-axis.

    The surface equation is:

    .. math::

        x^2 + y^2 + (z - z_0)^2 - R^2 = 0

    .. versionadded:: 1.4.0

    .. versionchanged:: 1.6.0

        Added ``jit_parse`` parameter

    Parameters
    ----------
    input : InitInput
        The Input object representing the input
    number : PositiveInt
        The number to set for this object.
    jit_parse : bool
        Parse the object just-in-time, when the information is actually needed, if True.
    """

    pass


def _build_cone_sign_property():
    """Builds the property for the optional last entry of a cone, which selects one sheet."""

    @needs_full_ast
    def getter(self):
        constants = self._surface_constants
        if len(constants) <= self._NUM_PARAMS:
            return None
        value = constants[self._NUM_PARAMS].value
        # values are parsed as floats; leave anything invalid as it was read
        if isinstance(value, float) and value.is_integer():
            return int(value)
        return value

    @needs_full_cst
    def deleter(self):
        if len(self._surface_constants) > self._NUM_PARAMS:
            node = self._surface_constants.pop()
            self._tree["data"].remove(node)

    @needs_full_cst
    @args_checked
    def setter(self, value: Annotated[ty.Integral, ty.one_of({-1, 1})] = None):
        if value is None:
            deleter(self)
        elif len(self._surface_constants) > self._NUM_PARAMS:
            self._surface_constants[self._NUM_PARAMS].value = int(value)
        else:
            node = self._generate_default_node(int, int(value))
            self._surface_constants.append(node)
            self._tree["data"].append(node)

    return property(
        getter,
        setter,
        deleter,
        doc="""The optional sign flag selecting a single nappe of the cone.

        A value of ``+1`` selects the upper nappe and ``-1`` the lower nappe.
        Returns ``None`` if the flag was not specified in the input.
        Setting it to ``None``, or deleting it, removes the flag.

        .. versionchanged:: 1.6.0

            This is now always an integer, and is type checked when set.

        Returns
        -------
        int or None
        """,
    )


# ---------------------------------------------------------------------------
# ConeOnAxis  (KX, KY, KZ)
# ---------------------------------------------------------------------------

_cone_on_axis_spec = _SurfaceTypeSpec(
    surface_types={SurfaceType.KX, SurfaceType.KY, SurfaceType.KZ},
    # the last entry is optional, and selects one sheet of the cone
    counts=(2, 3),
    params=[
        _Param(
            "apex",
            0,
            "The position :math:`x_0` (or :math:`y_0`, or :math:`z_0`)  of the cone apex along the axis",
        ),
        _Param(
            "t_squared",
            1,
            r"The squared tangent of the half-angle :math:`t^2`",
        ),
    ],
)


class ConeOnAxis(Surface, metaclass=_SurfaceClassFactory, spec=_cone_on_axis_spec):
    """Represents surfaces KX, KY, KZ: a cone whose apex lies on a coordinate axis.

    The surface equation (e.g. for KZ) is:

    .. math::

        x^2 + y^2 - t^2 (z - z_0)^2 = 0

    The optional third surface constant selects a single nappe
    (``+1`` upper, ``-1`` lower); omitting it gives both nappes.
    Access it via :attr:`sign`.

    .. tip::

        Since version 1.4.0 this has not been the preferred class for working with ``KX``, ``KY``, and ``KZ`` surfaces.
        Instead :class:`~montepy.XCone`, :class:`~montepy.YCone`, and :class:`~montepy.ZCone` are preferred.
        There is no plan at this time to deprecate this class, but its use is not going to be promoted.

    .. versionadded:: 1.4.0

    .. versionchanged:: 1.6.0

        Added ``jit_parse`` parameter

    Parameters
    ----------
    input : InitInput
        The Input object representing the input
    number : PositiveInt
        The number to set for this object.
    surface_type : Union[SurfaceType, str]
        The surface type to set for this object
    jit_parse : bool
        Parse the object just-in-time, when the information is actually needed, if True.
    """

    COORDINATE = {SurfaceType.KX: "x", SurfaceType.KY: "y", SurfaceType.KZ: "z"}
    """Maps surface type to the axis name for the cone's apex."""

    sign = _build_cone_sign_property()


# ---------------------------------------------------------------------------
# XCone, YCone, ZCone  (KX, KY, KZ — axis-specific)
# ---------------------------------------------------------------------------

_x_cone_spec = _SurfaceTypeSpec(
    surface_types={SurfaceType.KX},
    params=[
        _Param(
            "apex",
            0,
            "The position :math:`x_0` of the cone apex along the axis",
        ),
        _Param(
            "x",
            0,
            "The :math:`x`-coordinate :math:`x_0` of the cone apex",
        ),
    ],
    equation=lambda x, y, z, c: y**2 + z**2 - c[1] * (x - c[0]) ** 2,
)

_y_cone_spec = _SurfaceTypeSpec(
    surface_types={SurfaceType.KY},
    params=[
        _Param(
            "apex",
            0,
            "The position :math:`y_0` of the cone apex along the axis",
        ),
        _Param(
            "y",
            0,
            "The :math:`y`-coordinate :math:`y_0` of the cone apex",
        ),
    ],
    equation=lambda x, y, z, c: x**2 + z**2 - c[1] * (y - c[0]) ** 2,
)

_z_cone_spec = _SurfaceTypeSpec(
    surface_types={SurfaceType.KZ},
    params=[
        _Param(
            "apex",
            0,
            "The position :math:`z_0` of the cone apex along the axis",
        ),
        _Param(
            "z",
            0,
            "The :math:`z`-coordinate :math:`z_0` of the cone apex",
        ),
    ],
    equation=lambda x, y, z, c: x**2 + y**2 - c[1] * (z - c[0]) ** 2,
)


class XCone(ConeOnAxis, metaclass=_SurfaceClassFactory, spec=_x_cone_spec):
    """Represents surface KX: a cone whose apex lies on the X-axis.

    The surface equation is:

    .. math::

        y^2 + z^2 - t^2 (x - x_0)^2 = 0

    The optional third surface constant selects a single nappe
    (``+1`` upper, ``-1`` lower); omitting it gives both nappes.
    Access it via :attr:`sign`.

    .. versionadded:: 1.4.0

    .. versionchanged:: 1.6.0

        Added ``jit_parse`` parameter

    Parameters
    ----------
    input : InitInput
        The Input object representing the input
    number : PositiveInt
        The number to set for this object.
    jit_parse : bool
        Parse the object just-in-time, when the information is actually needed, if True.
    """

    pass


class YCone(ConeOnAxis, metaclass=_SurfaceClassFactory, spec=_y_cone_spec):
    """Represents surface KY: a cone whose apex lies on the Y-axis.

    The surface equation is:

    .. math::

        x^2 + z^2 - t^2 (y - y_0)^2 = 0

    The optional last surface constant selects a single nappe
    (``+1`` upper, ``-1`` lower); omitting it gives both nappes.
    Access it via :attr:`sign`.

    .. versionadded:: 1.4.0

    .. versionchanged:: 1.6.0

        Added ``jit_parse`` parameter

    Parameters
    ----------
    input : InitInput
        The Input object representing the input
    number : PositiveInt
        The number to set for this object.
    jit_parse : bool
        Parse the object just-in-time, when the information is actually needed, if True.
    """

    pass


class ZCone(ConeOnAxis, metaclass=_SurfaceClassFactory, spec=_z_cone_spec):
    """Represents surface KZ: a cone whose apex lies on the Z-axis.

    The surface equation is:

    .. math::

        x^2 + y^2 - t^2 (z - z_0)^2 = 0

    The optional last surface constant selects a single nappe
    (``+1`` upper, ``-1`` lower); omitting it gives both nappes.
    Access it via :attr:`sign`.

    .. versionadded:: 1.4.0

    .. versionchanged:: 1.6.0

        Added ``jit_parse`` parameter

    Parameters
    ----------
    input : InitInput
        The Input object representing the input
    number : PositiveInt
        The number to set for this object.
    jit_parse : bool
        Parse the object just-in-time, when the information is actually needed, if True.
    """

    pass


# ---------------------------------------------------------------------------
# ConeParAxis  (K/X, K/Y, K/Z)
# ---------------------------------------------------------------------------

_cone_par_axis_spec = _SurfaceTypeSpec(
    surface_types={SurfaceType.K_X, SurfaceType.K_Y, SurfaceType.K_Z},
    # the last entry is optional, and selects one sheet of the cone
    counts=(4, 5),
    params=[
        _Param(
            "x",
            0,
            "The :math:`x`-coordinate of the cone apex :math:`x_0`",
        ),
        _Param(
            "y",
            1,
            "The :math:`y`-coordinate of the cone apex :math:`y_0`",
        ),
        _Param(
            "z",
            2,
            "The :math:`z`-coordinate of the cone apex :math:`z_0`",
        ),
        _Param(
            "apex",
            slice(0, 3),
            "Apex coordinates :math:`(x_0, y_0, z_0)` of the cone",
        ),
        _Param(
            "t_squared",
            3,
            r"The squared tangent of the half-angle :math:`t^2`",
        ),
    ],
)


class ConeParAxis(Surface, metaclass=_SurfaceClassFactory, spec=_cone_par_axis_spec):
    """Represents surfaces K/X, K/Y, K/Z: a cone whose axis is parallel to a
    coordinate axis with its apex at an arbitrary point.

    The surface equation (e.g. for K/Z) is:

    .. math::

        (x - x_0)^2 + (y - y_0)^2 - t^2 (z - z_0)^2 = 0

    The optional last surface constant selects a single nappe
    (``+1`` upper, ``-1`` lower); omitting it gives both nappes.
    Access it via :attr:`sign`.

    .. tip::

        Since version 1.4.0 this has not been the preferred class for working with ``K/X``, ``K/Y``, and ``K/Z`` surfaces.
        Instead :class:`~montepy.XConeParAxis`, :class:`~montepy.YConeParAxis`, and :class:`~montepy.ZConeParAxis` are preferred.
        There is no plan at this time to deprecate this class, but its use is not going to be promoted.

    .. versionadded:: 1.4.0

    .. versionchanged:: 1.6.0

        Added ``jit_parse`` parameter

    Parameters
    ----------
    input : InitInput
        The Input object representing the input
    number : PositiveInt
        The number to set for this object.
    surface_type : Union[SurfaceType, str]
        The surface type to set for this object
    jit_parse : bool
        Parse the object just-in-time, when the information is actually needed, if True.
    """

    sign = _build_cone_sign_property()


# ---------------------------------------------------------------------------
# XConeParAxis, YConeParAxis, ZConeParAxis  (axis-specific)
# ---------------------------------------------------------------------------

_x_cone_par_axis_spec = _SurfaceTypeSpec(
    surface_types={SurfaceType.K_X},
    equation=lambda x, y, z, c: (y - c[1]) ** 2
    + (z - c[2]) ** 2
    - c[3] * (x - c[0]) ** 2,
)

_y_cone_par_axis_spec = _SurfaceTypeSpec(
    surface_types={SurfaceType.K_Y},
    equation=lambda x, y, z, c: (x - c[0]) ** 2
    + (z - c[2]) ** 2
    - c[3] * (y - c[1]) ** 2,
)

_z_cone_par_axis_spec = _SurfaceTypeSpec(
    surface_types={SurfaceType.K_Z},
    equation=lambda x, y, z, c: (x - c[0]) ** 2
    + (y - c[1]) ** 2
    - c[3] * (z - c[2]) ** 2,
)


class XConeParAxis(
    ConeParAxis, metaclass=_SurfaceClassFactory, spec=_x_cone_par_axis_spec
):
    """Represents surface K/X: a cone whose axis is parallel to the X-axis
    with its apex at an arbitrary point :math:`(x_0, y_0, z_0)`.

    The surface equation is:

    .. math::

        (y - y_0)^2 + (z - z_0)^2 - t^2 (x - x_0)^2 = 0

    The optional last surface constant selects a single nappe
    (``+1`` upper, ``-1`` lower); omitting it gives both nappes.
    Access it via :attr:`sign`.

    .. versionadded:: 1.4.0

    .. versionchanged:: 1.6.0

        Added ``jit_parse`` parameter

    Parameters
    ----------
    input : InitInput
        The Input object representing the input
    number : PositiveInt
        The number to set for this object.
    jit_parse : bool
        Parse the object just-in-time, when the information is actually needed, if True.
    """

    pass


class YConeParAxis(
    ConeParAxis, metaclass=_SurfaceClassFactory, spec=_y_cone_par_axis_spec
):
    """Represents surface K/Y: a cone whose axis is parallel to the Y-axis
    with its apex at an arbitrary point :math:`(x_0, y_0, z_0)`.

    The surface equation is:

    .. math::

        (x - x_0)^2 + (z - z_0)^2 - t^2 (y - y_0)^2 = 0

    The optional last surface constant selects a single nappe
    (``+1`` upper, ``-1`` lower); omitting it gives both nappes.
    Access it via :attr:`sign`.

    .. versionadded:: 1.4.0

    .. versionchanged:: 1.6.0

        Added ``jit_parse`` parameter

    Parameters
    ----------
    input : InitInput
        The Input object representing the input
    number : PositiveInt
        The number to set for this object.
    jit_parse : bool
        Parse the object just-in-time, when the information is actually needed, if True.
    """

    pass


class ZConeParAxis(
    ConeParAxis, metaclass=_SurfaceClassFactory, spec=_z_cone_par_axis_spec
):
    """Represents surface K/Z: a cone whose axis is parallel to the Z-axis
    with its apex at an arbitrary point :math:`(x_0, y_0, z_0)`.

    The surface equation is:

    .. math::

        (x - x_0)^2 + (y - y_0)^2 - t^2 (z - z_0)^2 = 0

    The optional last surface constant selects a single nappe
    (``+1`` upper, ``-1`` lower); omitting it gives both nappes.
    Access it via :attr:`sign`.

    .. versionadded:: 1.4.0

    .. versionchanged:: 1.6.0

        Added ``jit_parse`` parameter

    Parameters
    ----------
    input : InitInput
        The Input object representing the input
    number : PositiveInt
        The number to set for this object.
    jit_parse : bool
        Parse the object just-in-time, when the information is actually needed, if True.
    """

    pass


# ---------------------------------------------------------------------------
# AxisAlignedQuadric  (SQ)
# ---------------------------------------------------------------------------

_axis_aligned_quadric_spec = _SurfaceTypeSpec(
    surface_types={SurfaceType.SQ},
    params=[
        _Param(
            "A",
            0,
            r"Coefficient :math:`A` in :math:`A(x-x_0)^2 + B(y-y_0)^2 + C(z-z_0)^2 + 2D(x-x_0) + 2E(y-y_0) + 2F(z-z_0) + G = 0`",
        ),
        _Param(
            "B",
            1,
            r"Coefficient :math:`B` in :math:`A(x-x_0)^2 + B(y-y_0)^2 + C(z-z_0)^2 + 2D(x-x_0) + 2E(y-y_0) + 2F(z-z_0) + G = 0`",
        ),
        _Param(
            "C",
            2,
            r"Coefficient :math:`C` in :math:`A(x-x_0)^2 + B(y-y_0)^2 + C(z-z_0)^2 + 2D(x-x_0) + 2E(y-y_0) + 2F(z-z_0) + G = 0`",
        ),
        _Param(
            "D",
            3,
            r"Coefficient :math:`D` in :math:`A(x-x_0)^2 + B(y-y_0)^2 + C(z-z_0)^2 + 2D(x-x_0) + 2E(y-y_0) + 2F(z-z_0) + G = 0`",
        ),
        _Param(
            "E",
            4,
            r"Coefficient :math:`E` in :math:`A(x-x_0)^2 + B(y-y_0)^2 + C(z-z_0)^2 + 2D(x-x_0) + 2E(y-y_0) + 2F(z-z_0) + G = 0`",
        ),
        _Param(
            "F",
            5,
            r"Coefficient :math:`F` in :math:`A(x-x_0)^2 + B(y-y_0)^2 + C(z-z_0)^2 + 2D(x-x_0) + 2E(y-y_0) + 2F(z-z_0) + G = 0`",
        ),
        _Param(
            "G",
            6,
            r"Constant :math:`G` in :math:`A(x-x_0)^2 + B(y-y_0)^2 + C(z-z_0)^2 + 2D(x-x_0) + 2E(y-y_0) + 2F(z-z_0) + G = 0`",
        ),
        _Param(
            "x",
            7,
            "The :math:`x`-coordinate of the reference point :math:`x_0`",
        ),
        _Param(
            "y",
            8,
            "The :math:`y`-coordinate of the reference point :math:`y_0`",
        ),
        _Param(
            "z",
            9,
            "The :math:`z`-coordinate of the reference point :math:`z_0`",
        ),
        _Param(
            "center",
            slice(7, 10),
            "Reference point :math:`(x_0, y_0, z_0)` of the quadric",
        ),
    ],
    equation=lambda x, y, z, c: c[0] * (x - c[7]) ** 2
    + c[1] * (y - c[8]) ** 2
    + c[2] * (z - c[9]) ** 2
    + 2 * c[3] * (x - c[7])
    + 2 * c[4] * (y - c[8])
    + 2 * c[5] * (z - c[10])
    + c[6],
)


class AxisAlignedQuadric(
    Surface, metaclass=_SurfaceClassFactory, spec=_axis_aligned_quadric_spec
):
    """Represents surface SQ: an ellipsoid, hyperboloid, or paraboloid whose
    axes are parallel to the coordinate axes.

    The surface equation is:

    .. math::

        A(x-x_0)^2 + B(y-y_0)^2 + C(z-z_0)^2
        + 2D(x-x_0) + 2E(y-y_0) + 2F(z-z_0) + G = 0

    .. versionadded:: 1.4.0

    .. versionchanged:: 1.6.0

        Added ``jit_parse`` parameter

    Parameters
    ----------
    input : InitInput
        The Input object representing the input
    number : PositiveInt
        The number to set for this object.
    jit_parse : bool
        Parse the object just-in-time, when the information is actually needed, if True.
    """

    pass


# ---------------------------------------------------------------------------
# GeneralQuadric  (GQ)
# ---------------------------------------------------------------------------

_general_quadric_spec = _SurfaceTypeSpec(
    surface_types={SurfaceType.GQ},
    params=[
        _Param(
            "A",
            0,
            r"Coefficient :math:`A` in :math:`Ax^2 + By^2 + Cz^2 + Dxy + Eyz + Fxz + Gx + Hy + Jz + K = 0`",
        ),
        _Param(
            "B",
            1,
            r"Coefficient :math:`B` in :math:`Ax^2 + By^2 + Cz^2 + Dxy + Eyz + Fxz + Gx + Hy + Jz + K = 0`",
        ),
        _Param(
            "C",
            2,
            r"Coefficient :math:`C` in :math:`Ax^2 + By^2 + Cz^2 + Dxy + Eyz + Fxz + Gx + Hy + Jz + K = 0`",
        ),
        _Param(
            "D",
            3,
            r"Coefficient :math:`D` in :math:`Ax^2 + By^2 + Cz^2 + Dxy + Eyz + Fxz + Gx + Hy + Jz + K = 0`",
        ),
        _Param(
            "E",
            4,
            r"Coefficient :math:`E` in :math:`Ax^2 + By^2 + Cz^2 + Dxy + Eyz + Fxz + Gx + Hy + Jz + K = 0`",
        ),
        _Param(
            "F",
            5,
            r"Coefficient :math:`F` in :math:`Ax^2 + By^2 + Cz^2 + Dxy + Eyz + Fxz + Gx + Hy + Jz + K = 0`",
        ),
        _Param(
            "G",
            6,
            r"Coefficient :math:`G` in :math:`Ax^2 + By^2 + Cz^2 + Dxy + Eyz + Fxz + Gx + Hy + Jz + K = 0`",
        ),
        _Param(
            "H",
            7,
            r"Coefficient :math:`H` in :math:`Ax^2 + By^2 + Cz^2 + Dxy + Eyz + Fxz + Gx + Hy + Jz + K = 0`",
        ),
        _Param(
            "J",
            8,
            r"Coefficient :math:`J` in :math:`Ax^2 + By^2 + Cz^2 + Dxy + Eyz + Fxz + Gx + Hy + Jz + K = 0`",
        ),
        _Param(
            "K",
            9,
            r"Constant :math:`K` in :math:`Ax^2 + By^2 + Cz^2 + Dxy + Eyz + Fxz + Gx + Hy + Jz + K = 0`",
        ),
    ],
    equation=lambda x, y, z, c: c[0] * x**2
    + c[1] * y**2
    + c[2] * z**2
    + c[3] * x * y
    + c[4] * y * z
    + c[5] * z * x
    + c[6] * x
    + c[7] * y
    + c[8] * z
    + c[9],
)


class GeneralQuadric(
    Surface, metaclass=_SurfaceClassFactory, spec=_general_quadric_spec
):
    """Represents surface GQ: a general quadric surface (cylinder, cone,
    ellipsoid, hyperboloid, or paraboloid) at arbitrary orientation.

    The surface equation is:

    .. math::

        Ax^2 + By^2 + Cz^2 + Dxy + Eyz + Fxz + Gx + Hy + Jz + K = 0

    .. versionadded:: 1.4.0

    .. versionchanged:: 1.6.0

        Added ``jit_parse`` parameter

    Parameters
    ----------
    input : InitInput
        The Input object representing the input
    number : PositiveInt
        The number to set for this object.
    jit_parse : bool
        Parse the object just-in-time, when the information is actually needed, if True.
    """

    pass


# ---------------------------------------------------------------------------
# Torus  (TX, TY, TZ)
# ---------------------------------------------------------------------------

_torus_spec = _SurfaceTypeSpec(
    surface_types={SurfaceType.TX, SurfaceType.TY, SurfaceType.TZ},
    params=[
        _Param(
            "x",
            0,
            "The :math:`x`-coordinate, :math:`x_0`, of the torus center",
        ),
        _Param(
            "y",
            1,
            "The :math:`y`-coordinate, :math:`y_0`, of the torus center",
        ),
        _Param(
            "z",
            2,
            "The :math:`z`-coordinate, :math:`z_0`, of the torus center",
        ),
        _Param(
            "center",
            slice(0, 3),
            "Center coordinates :math:`(x_0, y_0, z_0)` of the torus",
        ),
        _Param(
            "major_radius",
            3,
            "Major radius :math:`A`, the distance from the torus center to the tube center",
            type=ty.Real,
            aliases={"A": "Alias for :attr:`major_radius`"},
        ),
        _Param(
            "minor_radii",
            slice(4, 6),
            r"Minor radii :math:`(B, C)` of the tube cross-section",
            type=ty.NonNegativeReal,
        ),
        _Param(
            "minor_radius_1",
            4,
            "Radius :math:`B` of the tube's cross-section, parallel to the axis of symmetry (e.g., in the :math:`z` direction for TZ)",
            type=ty.NonNegativeReal,
            aliases={"B": "Alias of :attr:`minor_radius_1`"},
        ),
        _Param(
            "minor_radius_2",
            5,
            "Radius :math:`C` of the tube's cross-section, perpendicular to the axis of symmetry (e.g., in the :math:`x`-:math:`y` plane for TZ)",
            type=ty.NonNegativeReal,
            aliases={"C": "Alias of :attr:`minor_radius_2`"},
        ),
    ],
)


class Torus(Surface, metaclass=_SurfaceClassFactory, spec=_torus_spec):
    """Represents surfaces TX, TY, TZ: an elliptical torus whose axis of
    symmetry is parallel to a coordinate axis.

    The surface equation (e.g., for TZ) is:

    .. math::

        \\frac{(z-z_0)^2}{B^2} + \\frac{\\left(\\sqrt{(x-x_0)^2+(y-y_0)^2} - A\\right)^2}{C^2} - 1 = 0

    .. tip::

        Since version 1.4.0 this has not been the preferred class for working with ``TX``, ``TY``, and ``TZ`` surfaces.
        Instead :class:`~montepy.XTorus`, :class:`~montepy.YTorus`, and :class:`~montepy.ZTorus` are preferred.
        There is no plan at this time to deprecate this class, but its use is not going to be promoted.

    .. versionadded:: 1.4.0

    .. versionchanged:: 1.6.0

        Added ``jit_parse`` parameter

    Parameters
    ----------
    input : InitInput
        The Input object representing the input
    number : PositiveInt
        The number to set for this object.
    surface_type : Union[SurfaceType, str]
        The surface type to set for this object
    jit_parse : bool
        Parse the object just-in-time, when the information is actually needed, if True.
    """

    @property
    def minor_radius(self):
        """The minor radius of the torus when the tube cross-section is
        circular, i.e. when :attr:`minor_radius_1`, :math:`B`, and
        :attr:`minor_radius_2`, :math:`C`, are equal.

        Getting this property raises :class:`ValueError` if the two minor
        radii are not approximately equal.

        Setting this property assigns the same value to both
        :attr:`minor_radius_1` and :attr:`minor_radius_2`.

        .. versionchanged:: 1.6.0

            Can be set with any :class:`numbers.Real`.

        Returns
        -------
        float

        Raises
        ------
        ValueError
            If :attr:`minor_radius_1` and :attr:`minor_radius_2` differ.
        """
        r1, r2 = self.minor_radius_1, self.minor_radius_2
        if r1 is None or r2 is None:
            return None
        if not math.isclose(r1, r2):
            raise ValueError(
                f"minor_radius is only defined when minor_radius_1 and "
                f"minor_radius_2 are equal. Got {r1} and {r2}."
            )
        return r1

    @minor_radius.setter
    @args_checked
    def minor_radius(self, value: ty.NonNegativeReal):
        value = float(value)
        self.minor_radius_1 = value
        self.minor_radius_2 = value


# ---------------------------------------------------------------------------
# XTorus, YTorus, ZTorus  (TX, TY, TZ — axis-specific)
# ---------------------------------------------------------------------------

_x_torus_spec = _SurfaceTypeSpec(
    surface_types={SurfaceType.TX},
    params=[
        _Param(
            "minor_radius_1",
            4,
            "Radius :math:`B` of the tube's cross-section in the :math:`x` direction",
            type=ty.NonNegativeReal,
            aliases={"B": "Alias of :attr:`minor_radius_1`"},
        ),
        _Param(
            "minor_radius_2",
            5,
            "Radius :math:`C` of the tube's cross-section in the :math:`y`-:math:`z` plane",
            type=ty.NonNegativeReal,
            aliases={"C": "Alias of :attr:`minor_radius_2`"},
        ),
    ],
    equation=lambda x, y, z, c: (np.sqrt((y - c[1]) ** 2 + (z - c[2]) ** 2) - c[3]) ** 2
    / c[4] ** 2
    + (x - c[0]) ** 2 / c[5] ** 2
    - 1,
)

_y_torus_spec = _SurfaceTypeSpec(
    surface_types={SurfaceType.TY},
    params=[
        _Param(
            "minor_radius_1",
            4,
            "Radius :math:`B` of the tube's cross-section in the :math:`y` direction",
            type=ty.NonNegativeReal,
            aliases={"B": "Alias of :attr:`minor_radius_1`"},
        ),
        _Param(
            "minor_radius_2",
            5,
            "Radius :math:`C` of the tube's cross-section in the :math:`x`-:math:`z` plane",
            type=ty.NonNegativeReal,
            aliases={"C": "Alias of :attr:`minor_radius_2`"},
        ),
    ],
    equation=lambda x, y, z, c: (np.sqrt((x - c[0]) ** 2 + (z - c[2]) ** 2) - c[3]) ** 2
    / c[4] ** 2
    + (y - c[1]) ** 2 / c[5] ** 2
    - 1,
)

_z_torus_spec = _SurfaceTypeSpec(
    surface_types={SurfaceType.TZ},
    params=[
        _Param(
            "minor_radius_1",
            4,
            "Radius :math:`B` of the tube's cross-section in the :math:`z` direction",
            type=ty.NonNegativeReal,
            aliases={"B": "Alias of :attr:`minor_radius_1`"},
        ),
        _Param(
            "minor_radius_2",
            5,
            "Radius :math:`C` of the tube's cross-section in the :math:`x`-:math:`y` plane",
            type=ty.NonNegativeReal,
            aliases={"C": "Alias of :attr:`minor_radius_2`"},
        ),
    ],
    equation=lambda x, y, z, c: (np.sqrt((x - c[0]) ** 2 + (y - c[1]) ** 2) - c[3]) ** 2
    / c[4] ** 2
    + (z - c[2]) ** 2 / c[5] ** 2
    - 1,
)


class XTorus(Torus, metaclass=_SurfaceClassFactory, spec=_x_torus_spec):
    """Represents surface TX: a torus whose axis of symmetry is the X-axis.

    The surface equation is:

    .. math::

        \\frac{(x-x_0)^2}{B^2} + \\frac{\\left(\\sqrt{(y-y_0)^2+(z-z_0)^2} - A\\right)^2}{C^2} - 1 = 0

    .. versionadded:: 1.4.0

    .. versionchanged:: 1.6.0

        Added ``jit_parse`` parameter

    Parameters
    ----------
    input : InitInput
        The Input object representing the input
    number : PositiveInt
        The number to set for this object.
    jit_parse : bool
        Parse the object just-in-time, when the information is actually needed, if True.
    """

    pass


class YTorus(Torus, metaclass=_SurfaceClassFactory, spec=_y_torus_spec):
    """Represents surface TY: a torus whose axis of symmetry is the Y-axis.

    The surface equation is:

    .. math::

        \\frac{(y-y_0)^2}{B^2} + \\frac{\\left(\\sqrt{(x-x_0)^2+(z-z_0)^2} - A\\right)^2}{C^2} - 1 = 0

    .. versionadded:: 1.4.0

    .. versionchanged:: 1.6.0

        Added ``jit_parse`` parameter

    Parameters
    ----------
    input : InitInput
        The Input object representing the input
    number : PositiveInt
        The number to set for this object.
    jit_parse : bool
        Parse the object just-in-time, when the information is actually needed, if True.
    """

    pass


class ZTorus(Torus, metaclass=_SurfaceClassFactory, spec=_z_torus_spec):
    """Represents surface TZ: a torus whose axis of symmetry is the Z-axis.

    The surface equation is:

    .. math::

        \\frac{(z-z_0)^2}{B^2} + \\frac{\\left(\\sqrt{(x-x_0)^2+(y-y_0)^2} - A\\right)^2}{C^2} - 1 = 0

    .. versionadded:: 1.4.0

    .. versionchanged:: 1.6.0

        Added ``jit_parse`` parameter

    Parameters
    ----------
    input : InitInput
        The Input object representing the input
    number : PositiveInt
        The number to set for this object.
    jit_parse : bool
        Parse the object just-in-time, when the information is actually needed, if True.
    """

    pass


# ---------------------------------------------------------------------------
# Box  (BOX)
# ---------------------------------------------------------------------------

_box_spec = _SurfaceTypeSpec(
    surface_types={SurfaceType.BOX},
    counts=(9, 12),
    params=[
        _Param(
            "corner",
            slice(0, 3),
            "Corner point :math:`(v_x, v_y, v_z)` of the box",
        ),
        _Param(
            "edge_1",
            slice(3, 6),
            "First edge vector :math:`\\mathbf{a}_1` of the box",
        ),
        _Param(
            "edge_2",
            slice(6, 9),
            "Second edge vector :math:`\\mathbf{a}_2` of the box",
        ),
        _Param(
            "edge_3",
            slice(9, 12),
            "Third edge vector :math:`\\mathbf{a}_3` of the box",
            counts=(12,),
        ),
    ],
)


class Box(Surface, metaclass=_SurfaceClassFactory, spec=_box_spec):
    """Represents macrobody BOX: a general orthogonal box defined by a corner
    point and three edge vectors.

    If only two edge vectors are given (9 surface constants) the box is infinite
    along the normal to those edges, and :attr:`edge_3` is ``None``.

    .. versionadded:: 1.4.0

    .. versionchanged:: 1.6.0

        Added ``jit_parse`` parameter, and support for infinite boxes with 9 surface constants.

    Parameters
    ----------
    input : InitInput
        The Input object representing the input
    number : PositiveInt
        The number to set for this object.
    jit_parse : bool
        Parse the object just-in-time, when the information is actually needed, if True.
    """

    pass


# ---------------------------------------------------------------------------
# RectangularParallelepiped  (RPP)
# ---------------------------------------------------------------------------

_rpp_spec = _SurfaceTypeSpec(
    surface_types={SurfaceType.RPP},
    params=[
        _Param("x_min", 0, "Minimum :math:`x` extent"),
        _Param("x_max", 1, "Maximum :math:`x` extent"),
        _Param("y_min", 2, "Minimum :math:`y` extent"),
        _Param("y_max", 3, "Maximum :math:`y` extent"),
        _Param("z_min", 4, "Minimum :math:`z` extent"),
        _Param("z_max", 5, "Maximum :math:`z` extent"),
        _Param(
            "x_bounds",
            slice(0, 2),
            ":math:`x` bounds :math:`(x_{min}, x_{max})`",
        ),
        _Param(
            "y_bounds",
            slice(2, 4),
            ":math:`y` bounds :math:`(y_{min}, y_{max})`",
        ),
        _Param(
            "z_bounds",
            slice(4, 6),
            ":math:`z` bounds :math:`(z_{min}, z_{max})`",
        ),
    ],
)


class RectangularParallelepiped(
    Surface, metaclass=_SurfaceClassFactory, spec=_rpp_spec
):
    """Represents macrobody RPP: an axis-aligned rectangular parallelepiped
    defined by min/max extents on each axis.

    .. versionadded:: 1.4.0

    .. versionchanged:: 1.6.0

        Added ``jit_parse`` parameter

    Parameters
    ----------
    input : InitInput
        The Input object representing the input
    number : PositiveInt
        The number to set for this object.
    jit_parse : bool
        Parse the object just-in-time, when the information is actually needed, if True.
    """

    pass


# ---------------------------------------------------------------------------
# SphereMacrobody  (SPH)
# ---------------------------------------------------------------------------

_sphere_macrobody_spec = _SurfaceTypeSpec(
    surface_types={SurfaceType.SPH},
    params=[
        _Param(
            "x",
            0,
            "The :math:`x`-coordinate of the sphere center",
        ),
        _Param(
            "y",
            1,
            "The :math:`y`-coordinate of the sphere center",
        ),
        _Param(
            "z",
            2,
            "The :math:`z`-coordinate of the sphere center",
        ),
        _Param(
            "center",
            slice(0, 3),
            "Center coordinates :math:`(x_0, y_0, z_0)` of the sphere",
        ),
        _Param(
            "radius",
            3,
            "The radius :math:`R` of the sphere",
            type=ty.NonNegativeReal,
        ),
    ],
)


class SphereMacrobody(
    Surface, metaclass=_SurfaceClassFactory, spec=_sphere_macrobody_spec
):
    """Represents macrobody SPH: a sphere defined by center and radius.

    .. versionadded:: 1.4.0

    .. versionchanged:: 1.6.0

        Added ``jit_parse`` parameter

    Parameters
    ----------
    input : InitInput
        The Input object representing the input
    number : PositiveInt
        The number to set for this object.
    jit_parse : bool
        Parse the object just-in-time, when the information is actually needed, if True.
    """

    pass


# ---------------------------------------------------------------------------
# RightCircularCylinder  (RCC)
# ---------------------------------------------------------------------------

_rcc_spec = _SurfaceTypeSpec(
    surface_types={SurfaceType.RCC},
    params=[
        _Param(
            "x",
            0,
            "The :math:`x`-coordinate of the base center",
        ),
        _Param(
            "y",
            1,
            "The :math:`y`-coordinate of the base center",
        ),
        _Param(
            "z",
            2,
            "The :math:`z`-coordinate of the base center",
        ),
        _Param(
            "center",
            slice(0, 3),
            "Base center coordinates :math:`(v_x, v_y, v_z)`",
        ),
        _Param(
            "height_vector",
            slice(3, 6),
            "Height vector :math:`\\mathbf{h}` from base to top center",
        ),
        _Param(
            "radius",
            6,
            "The radius :math:`R` of the cylinder",
            type=ty.NonNegativeReal,
        ),
    ],
)


class RightCircularCylinder(Surface, metaclass=_SurfaceClassFactory, spec=_rcc_spec):
    """Represents macrobody RCC: a right circular cylinder defined by a base
    center, height vector, and radius.

    .. versionadded:: 1.4.0

    .. versionchanged:: 1.6.0

        Added ``jit_parse`` parameter

    Parameters
    ----------
    input : InitInput
        The Input object representing the input
    number : PositiveInt
        The number to set for this object.
    jit_parse : bool
        Parse the object just-in-time, when the information is actually needed, if True.
    """

    pass


# ---------------------------------------------------------------------------
# RightHexagonalPrism  (RHP / HEX)
# ---------------------------------------------------------------------------

_rhp_spec = _SurfaceTypeSpec(
    surface_types={SurfaceType.RHP, SurfaceType.HEX},
    counts=(9, 15),
    params=[
        _Param(
            "x",
            0,
            "The :math:`x`-coordinate of the base center",
        ),
        _Param(
            "y",
            1,
            "The :math:`y`-coordinate of the base center",
        ),
        _Param(
            "z",
            2,
            "The :math:`z`-coordinate of the base center",
        ),
        _Param(
            "center",
            slice(0, 3),
            "Base center coordinates :math:`(v_x, v_y, v_z)`",
        ),
        _Param(
            "height_vector",
            slice(3, 6),
            "Height vector :math:`\\mathbf{h}` from base to top center",
        ),
        _Param(
            "facet_vector_1",
            slice(6, 9),
            "First facet vector from base center to a flat-face midpoint",
        ),
        _Param(
            "facet_vector_2",
            slice(9, 12),
            "Second facet vector from base center to a flat-face midpoint",
            counts=(15,),
        ),
        _Param(
            "facet_vector_3",
            slice(12, 15),
            "Third facet vector from base center to a flat-face midpoint",
            counts=(15,),
        ),
    ],
)


class RightHexagonalPrism(Surface, metaclass=_SurfaceClassFactory, spec=_rhp_spec):
    """Represents macrobodies RHP and HEX: a right hexagonal prism defined by
    a base center, height vector, and three facet vectors.

    A regular hexagonal prism can be given with only the first facet vector (9 surface constants),
    in which case :attr:`facet_vector_2` and :attr:`facet_vector_3` are ``None``.

    .. versionadded:: 1.4.0

    .. versionchanged:: 1.6.0

        Added ``jit_parse`` parameter, and support for regular prisms with 9 surface constants.

    Parameters
    ----------
    input : InitInput
        The Input object representing the input
    number : PositiveInt
        The number to set for this object.
    jit_parse : bool
        Parse the object just-in-time, when the information is actually needed, if True.
    """

    pass


# ---------------------------------------------------------------------------
# RightEllipticalCylinder  (REC)
# ---------------------------------------------------------------------------

_rec_spec = _SurfaceTypeSpec(
    surface_types={SurfaceType.REC},
    counts=(10, 12),
    params=[
        _Param(
            "x",
            0,
            "The :math:`x`-coordinate of the base center",
        ),
        _Param(
            "y",
            1,
            "The :math:`y`-coordinate of the base center",
        ),
        _Param(
            "z",
            2,
            "The :math:`z`-coordinate of the base center",
        ),
        _Param(
            "center",
            slice(0, 3),
            "Base center coordinates :math:`(v_x, v_y, v_z)`",
        ),
        _Param(
            "height_vector",
            slice(3, 6),
            "Height vector :math:`\\mathbf{h}` from base to top center",
        ),
        _Param(
            "semi_major_axis",
            slice(6, 9),
            "Semi-major axis vector :math:`\\mathbf{r}_1` of the elliptical cross-section",
        ),
        _Param(
            "semi_minor_axis",
            slice(9, 12),
            "Semi-minor axis vector :math:`\\mathbf{r}_2` of the elliptical cross-section",
            counts=(12,),
        ),
        _Param(
            "semi_minor_radius",
            9,
            "Semi-minor axis length of the elliptical cross-section, for a surface given with 10 surface constants",
            type=ty.NonNegativeReal,
            counts=(10,),
        ),
    ],
)


class RightEllipticalCylinder(Surface, metaclass=_SurfaceClassFactory, spec=_rec_spec):
    """Represents macrobody REC: a right elliptical cylinder defined by a base
    center, height vector, and semi-axis vectors.

    The second axis can be given as a vector (12 surface constants), available as
    :attr:`semi_minor_axis`, or as only a length (10 surface constants),
    available as :attr:`semi_minor_radius`.
    Whichever is not used is ``None``.

    .. versionadded:: 1.4.0

    .. versionchanged:: 1.6.0

        Added ``jit_parse`` parameter, support for 10 surface constants,
        and :attr:`semi_minor_radius`.

    Parameters
    ----------
    input : InitInput
        The Input object representing the input
    number : PositiveInt
        The number to set for this object.
    jit_parse : bool
        Parse the object just-in-time, when the information is actually needed, if True.
    """

    pass


# ---------------------------------------------------------------------------
# TruncatedRightCone  (TRC)
# ---------------------------------------------------------------------------

_trc_spec = _SurfaceTypeSpec(
    surface_types={SurfaceType.TRC},
    params=[
        _Param(
            "x",
            0,
            "The :math:`x`-coordinate of the base center",
        ),
        _Param(
            "y",
            1,
            "The :math:`y`-coordinate of the base center",
        ),
        _Param(
            "z",
            2,
            "The :math:`z`-coordinate of the base center",
        ),
        _Param(
            "center",
            slice(0, 3),
            "Base center coordinates :math:`(v_x, v_y, v_z)`",
        ),
        _Param(
            "height_vector",
            slice(3, 6),
            "Height vector :math:`\\mathbf{h}` from base center to top center",
        ),
        _Param(
            "base_radius",
            6,
            "The radius :math:`r_1` of the base",
            type=ty.NonNegativeReal,
        ),
        _Param(
            "top_radius",
            7,
            "The radius :math:`r_2` of the top",
            type=ty.NonNegativeReal,
        ),
    ],
)


class TruncatedRightCone(Surface, metaclass=_SurfaceClassFactory, spec=_trc_spec):
    """Represents macrobody TRC: a truncated right-angle cone defined by a base
    center, height vector, and two radii.

    .. versionadded:: 1.4.0

    .. versionchanged:: 1.6.0

        Added ``jit_parse`` parameter

    Parameters
    ----------
    input : InitInput
        The Input object representing the input
    number : PositiveInt
        The number to set for this object.
    jit_parse : bool
        Parse the object just-in-time, when the information is actually needed, if True.
    """

    pass


# ---------------------------------------------------------------------------
# Ellipsoid  (ELL)
# ---------------------------------------------------------------------------


def _ell_is_foci_form(constants):
    radius = constants[6].value
    return radius is None or radius >= 0


_ellipsoid_spec = _SurfaceTypeSpec(
    surface_types={SurfaceType.ELL},
    params=[
        _Param(
            "focus_1",
            slice(0, 3),
            "First focus coordinates :math:`(v_{1x}, v_{1y}, v_{1z})`",
            available=_ell_is_foci_form,
        ),
        _Param(
            "focus_2",
            slice(3, 6),
            "Second focus coordinates :math:`(v_{2x}, v_{2y}, v_{2z})`",
            available=_ell_is_foci_form,
        ),
        _Param(
            "semi_major_axis",
            6,
            "The major radius length",
            type=ty.PositiveReal,
            available=_ell_is_foci_form,
        ),
    ],
)


class Ellipsoid(Surface, metaclass=_SurfaceClassFactory, spec=_ellipsoid_spec):
    """Represents macrobody ELL: an ellipsoid of revolution about its major axis.

    The meaning of the surface constants depends on the sign of the last one, :math:`r`:

    * If :math:`r > 0`: :attr:`focus_1` and :attr:`focus_2` are the coordinates of the two foci,
      and :attr:`semi_major_axis` is the major radius length.
    * If :math:`r < 0`: the surface constants are the coordinates of the center,
      the major axis vector (from the center to a vertex), and the *minor* radius length, as a negative number.
      This form is not supported by the properties yet:
      accessing :attr:`focus_1`, :attr:`focus_2`, or :attr:`semi_major_axis`
      will raise :class:`~montepy.exceptions.IllegalState`.
      The values can be accessed with :attr:`surface_constants`.

    MCNP Manual references
    ----------------------

    .. mcnp-manuals::

       :631sub: 5.3.4.8
       :63sub: 5.3.4.8

    .. versionadded:: 1.4.0

    .. versionchanged:: 1.6.0

        Added ``jit_parse`` parameter.
        The properties can no longer be accessed for an ellipsoid with a negative radius.

    Parameters
    ----------
    input : InitInput
        The Input object representing the input
    number : PositiveInt
        The number to set for this object.
    jit_parse : bool
        Parse the object just-in-time, when the information is actually needed, if True.
    """

    def _param_not_in_form_message(self, name: str) -> str:
        return (
            f"{name} is not available for surface {self.number}, because its radius is negative, "
            "so it is defined by its center, major axis vector, and minor radius. "
            "Use surface_constants to access these values."
        )

    def _get_param_not_in_form(self, name: str):
        # the entries exist, but mean something else, so don't return None
        raise IllegalState(self._param_not_in_form_message(name))


# ---------------------------------------------------------------------------
# Wedge  (WED)
# ---------------------------------------------------------------------------

_wedge_spec = _SurfaceTypeSpec(
    surface_types={SurfaceType.WED},
    params=[
        _Param(
            "corner",
            slice(0, 3),
            "Corner vertex :math:`(v_x, v_y, v_z)` of the wedge base",
        ),
        _Param(
            "edge_1",
            slice(3, 6),
            "First base edge vector :math:`\\mathbf{r}_1`",
        ),
        _Param(
            "edge_2",
            slice(6, 9),
            "Second base edge vector :math:`\\mathbf{r}_2`",
        ),
        _Param(
            "height_vector",
            slice(9, 12),
            "Height vector :math:`\\mathbf{h}` extruding the triangular base",
        ),
    ],
)


class Wedge(Surface, metaclass=_SurfaceClassFactory, spec=_wedge_spec):
    """Represents macrobody WED: a wedge defined by a corner vertex, two base
    edge vectors, and a height vector.

    .. versionadded:: 1.4.0

    .. versionchanged:: 1.6.0

        Added ``jit_parse`` parameter

    Parameters
    ----------
    input : InitInput
        The Input object representing the input
    number : PositiveInt
        The number to set for this object.
    jit_parse : bool
        Parse the object just-in-time, when the information is actually needed, if True.
    """

    pass


# ---------------------------------------------------------------------------
# ArbitraryPolyhedron  (ARB)
# ---------------------------------------------------------------------------


def _validate_arb_facet(func_name, name, value):
    def fail(reason):
        raise ValueError(
            f'Unable to set "{name}" for "{func_name}" to "{value}" since {reason}'
        )

    if value == 0:  # an unused face
        return
    if not 1000 <= value <= 9999:
        fail("it must be 0, or four digits of corner numbers")
    corners = [int(digit) for digit in str(value)]
    if any(corner > 8 for corner in corners):
        fail("corners are numbered from 1 to 8")
    # a triangular face has 0 for its fourth corner
    if corners[-1] == 0:
        corners.pop()
    if 0 in corners:
        fail("only the last corner can be 0, for a triangular face")
    if len(set(corners)) != len(corners):
        fail("a corner is repeated")


_ArbFacet = Annotated[ty.Integral, _validate_arb_facet]

_arb_spec = _SurfaceTypeSpec(
    surface_types={SurfaceType.ARB},
    params=[
        _Param(
            "vertex_1",
            slice(0, 3),
            "Vertex 1 coordinates :math:`(x_1, y_1, z_1)`",
        ),
        _Param(
            "vertex_2",
            slice(3, 6),
            "Vertex 2 coordinates :math:`(x_2, y_2, z_2)`",
        ),
        _Param(
            "vertex_3",
            slice(6, 9),
            "Vertex 3 coordinates :math:`(x_3, y_3, z_3)`",
        ),
        _Param(
            "vertex_4",
            slice(9, 12),
            "Vertex 4 coordinates :math:`(x_4, y_4, z_4)`",
        ),
        _Param(
            "vertex_5",
            slice(12, 15),
            "Vertex 5 coordinates :math:`(x_5, y_5, z_5)`",
        ),
        _Param(
            "vertex_6",
            slice(15, 18),
            "Vertex 6 coordinates :math:`(x_6, y_6, z_6)`",
        ),
        _Param(
            "vertex_7",
            slice(18, 21),
            "Vertex 7 coordinates :math:`(x_7, y_7, z_7)`",
        ),
        _Param(
            "vertex_8",
            slice(21, 24),
            "Vertex 8 coordinates :math:`(x_8, y_8, z_8)`",
        ),
        *(
            _Param(
                f"facet_{n}",
                23 + n,
                f"The descriptor of face {n}, a four-digit integer of the corners that define the face, or 0 if unused",
                type=_ArbFacet,
                cast=int,
            )
            for n in range(1, 7)
        ),
    ],
)


class ArbitraryPolyhedron(Surface, metaclass=_SurfaceClassFactory, spec=_arb_spec):
    """Represents macrobody ARB: an arbitrary convex polyhedron defined by up
    to 8 vertices and 6 face descriptors.

    Vertices are given as :math:`(x, y, z)` triples (24 values total).
    Each face descriptor is a 4-digit integer whose digits are the 1-based
    vertex indices forming that face (0 if the face has fewer than 4 vertices).

    .. versionadded:: 1.4.0

    .. versionchanged:: 1.6.0

        Added ``jit_parse`` parameter

    Parameters
    ----------
    input : InitInput
        The Input object representing the input
    number : PositiveInt
        The number to set for this object.
    jit_parse : bool
        Parse the object just-in-time, when the information is actually needed, if True.
    """

    pass
