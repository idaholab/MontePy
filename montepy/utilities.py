# Copyright 2024-2025, Battelle Energy Alliance, LLC All Rights Reserved.

from montepy.constants import BLANK_SPACE_CONTINUE
from collections.abc import Callable
from montepy._check_value import args_checked, check_type_and_value
from montepy.exceptions import *
import montepy.types as ty

import functools
import operator
import re

"""
A package for helper universal utility functions
"""


@args_checked
def fortran_float(number_string: str | ty.Real):
    """Attempts to convert a FORTRAN formatted float string to a float.

    FORTRAN allows silly things for scientific notation like ``6.02+23``
    to represent Avogadro's Number.

    Parameters
    ----------
    number_string : str
        the string that will be converted to a float

    Raises
    ------
    ValueError
        If the string can not be parsed as a float.

    Returns
    -------
    float
        the parsed float of the this string
    """
    try:
        return float(number_string)

    except ValueError as e:
        update_number = re.sub(r"([\d.])([-+])", r"\1E\2", number_string)
        try:
            return float(update_number)
        except ValueError:
            raise ValueError(f"Value Not parsable as float: {number_string}") from e


@args_checked
def is_comment(line: str):
    """Determines if the line is a ``C comment`` style comment.

    Parameters
    ----------
    line : str
        the line to analyze

    Returns
    -------
    bool
        True if the line is a comment
    """
    upper_start = line[0 : BLANK_SPACE_CONTINUE + 1].upper()
    non_blank_comment = upper_start and line.lstrip().upper().startswith("C ")
    if non_blank_comment:
        return True
    blank_comment = ("C" == upper_start.strip() and "\n" in line) or (
        "C" == upper_start and "\n" not in line
    )
    return blank_comment


def _check_prop_type(obj, prop_name, value, types):
    """Checks a value being set on a property with the same machinery as :func:`args_checked`.

    Parameters
    ----------
    obj : object
        The object whose property is being set.
    prop_name : str
        The name of the property.
    value : object
        The value being set.
    types : type, tuple, typing.Annotated
        The allowed types. A tuple is treated as a union of its members (``None`` meaning
        ``NoneType``), and an empty tuple means the type of ``obj``.
        Otherwise this is any annotation that ``args_checked`` accepts, including ``typing.Annotated``
        with value restrictions.

    Raises
    ------
    TypeError
        If the value is not of an allowed type.
    ValueError
        If the value violates a restriction in an ``Annotated`` type.
    """
    if isinstance(types, tuple):
        if len(types) == 0:
            types = type(obj)
        else:
            types = functools.reduce(
                operator.or_, (type(None) if t is None else t for t in types)
            )
    check_type_and_value(f"{type(obj).__name__}.{prop_name}", prop_name, value, types)


def _coerce_prop_value(value, base_type):
    """Converts a value being set on a property to ``base_type``.

    This uses an exact type match, not ``isinstance``,
    so subclasses (e.g., ``numpy.float64``) are stored as ``base_type``.
    ``None`` is never converted.
    """
    if base_type is not None and value is not None and type(value) is not base_type:
        return base_type(value)
    return value


def make_prop_val_node(
    hidden_param, types=None, base_type=None, validator=None, deletable=False
):
    """A decorator function for making a property from a ValueNode.

    This decorator is meant to handle all boiler plate. It will get and
    set the value property of the underlying ValueNode.
    By default the property is not settable unless types is set.

    .. versionchanged:: 1.6.0
        ``types`` is now checked like the annotations for :func:`~montepy.utilities.args_checked`.
        It can use ``typing.Annotated`` with value restrictions,
        and a bad value raises the same errors as ``args_checked``.
        Values that are a subclass of ``base_type`` (e.g., ``numpy.float64``) are now converted to ``base_type``.

    Parameters
    ----------
    hidden_param : str
        The string representing the parameter name of the internally
        stored ValueNode.
    types : type, tuple, typing.Annotated
        the acceptable types for the settable. This is checked in the same way as
        the annotations for :func:`~montepy.utilities.args_checked`,
        so ``typing.Annotated`` with value restrictions is allowed.
        A tuple is treated as a union of its members (use ``None`` for ``NoneType``).
        If an empty tuple will be type(self).
    validator : collections.abc.Callable
        A validator function to run on values before setting. Must
        accept func(self, value).
    deletable : bool
        If true make this property deletable. When deleted the value
        will be set to None.
    """

    def decorator(func):
        @property
        @needs_full_ast
        @functools.wraps(func)
        def getter(self):
            result = func(self)
            if result is not None:
                return result
            else:
                val = getattr(self, hidden_param)
                if val is None:
                    return None
                return val.value

        if types is not None:

            @needs_full_cst
            def setter(self, value):
                _check_prop_type(self, func.__name__, value, types)
                value = _coerce_prop_value(value, base_type)
                if validator:
                    validator(self, value)
                node = getattr(self, hidden_param)
                node.value = value

            getter = getter.setter(setter)

        if deletable:

            @needs_full_cst
            def deleter(self):
                node = getattr(self, hidden_param, None)
                if node is not None:
                    node.value = None

            getter = getter.deleter(deleter)
        return getter

    return decorator


def make_prop_pointer(
    hidden_param, types=None, base_type=None, validator=None, deletable=False
):
    """A decorator function that makes a property based off of a pointer to another object.

    Note this can also be used for almost any circumstance as everything in python is a pointer.

    .. versionchanged:: 1.6.0
        ``types`` is now checked like the annotations for :func:`~montepy.utilities.args_checked`.
        It can use ``typing.Annotated`` with value restrictions,
        and a bad value raises the same errors as ``args_checked``.
        Values that are a subclass of ``base_type`` (e.g., ``numpy.float64``) are now converted to ``base_type``.

    Parameters
    ----------
    hidden_param : str
        The string representing the parameter name of the internally
        stored ValueNode.
    types : type, tuple, typing.Annotated
        the acceptable types for the settable. This is checked in the same way as
        the annotations for :func:`~montepy.utilities.args_checked`,
        so ``typing.Annotated`` with value restrictions is allowed.
        A tuple is treated as a union of its members (use ``None`` for ``NoneType``).
        If an empty tuple is provided the type will be self.
    validator : collections.abc.Callable
        A validator function to run on values before setting. Must
        accept func(self, value).
    deletable : bool
        If true make this property deletable. When deleted the value
        will be set to None.
    """

    def decorator(func):
        @property
        @functools.wraps(func)
        def getter(self):
            if not hasattr(self, hidden_param) and hasattr(self, "_not_parsed"):
                self.full_parse()
            result = func(self)
            if result:
                return result
            return getattr(self, hidden_param)

        if types is not None:

            def setter(self, value):
                if hasattr(self, "_not_parsed"):
                    self.full_parse()
                _check_prop_type(self, func.__name__, value, types)
                value = _coerce_prop_value(value, base_type)
                if validator:
                    validator(self, value)
                setattr(self, hidden_param, value)

            getter = getter.setter(setter)
        if deletable:

            def deleter(self):
                setattr(self, hidden_param, None)

            getter = getter.deleter(deleter)
        return getter

    return decorator


def needs_full_ast(func):
    """
    Marks a function as needed having the abstract syntax tree.

    Calling a marked function will lead to a full (abstract) parse.
    """

    @functools.wraps(func)
    def decorator(self, *args, **kwargs):
        if hasattr(self, "_not_parsed"):
            self.full_parse()
        return func(self, *args, **kwargs)

    return decorator


needs_full_cst = needs_full_ast
"""
Marks a function as needed having the concrete syntax tree.

Calling a marked function will lead to a full parse.
"""


def prop_pointer_from_problem(
    hidden_param: str,
    id_param: str,
    prob_collection_param: str,
    types: tuple[type] = None,
    base_type: type = None,
    validator: Callable = None,
    deletable: bool = False,
):
    """
    Marks a function, and turns it into a property that is an object pointer (:func:`make_prop_pointer`), which can be pulled from the problem
    automatically.

    When this property is not populated, and a problem is linked, the object is fetched from the problem.

    parameters
    ----------
    hidden_param: str
       the _private attribute where the object is stored.
    id_param: str
       the parameter of the ID number for the object to pull.
    prob_collection_param: str
       the parameter of the problem of the collection, from which to grab this object from.
    types: type[type]
       the allowed types for making this property settable.
    base_type: type
       the type to coerce all other types to.
    validator: Callable
       A function to call on setting for additional validation
    deletable:
        Whether deletion should be allowed.
    raises
    ------
    BrokenObjectLinkError
        When the object can not be found.
    """

    def decorator(func):
        @make_prop_pointer(hidden_param, types, base_type, validator, deletable)
        @functools.wraps(func)
        def pull_from_problem(self):
            if hasattr(self, hidden_param) and getattr(self, hidden_param) is not None:
                return func(self)
            id_num = getattr(self, id_param)
            prob = getattr(self, "_problem")
            obj = None
            if id_num == 0 and hidden_param != "_universe":
                return None
            try:
                if prob is not None and id_num is not None:
                    obj = getattr(prob, prob_collection_param)[id_num]
            except KeyError as e:
                raise BrokenObjectLinkError(
                    type(self).__name__,
                    getattr(self, "number", None),
                    prob_collection_param.rstrip("s"),  # plural to singular,
                    id_num,
                )
            setattr(self, hidden_param, obj)
            return func(self)

        return pull_from_problem

    return decorator


def prop_pointer_collect_from_problem(
    hidden_param: str,
    ids_param: str,
    prob_collection_param: str,
    collect_type: type,
    types: tuple[type] = None,
    base_type: type = None,
    validator: Callable = None,
    deletable: bool = False,
):
    """
    Marks a function, and turns it into a property that is an object pointer to a collection (:func:`make_prop_pointer`), which can be pulled from the problem
    automatically.

    When this property is not populated, and a problem is linked, the object is fetched from the problem.
    This differs from :func:`prop_pointer_from_problem` because this stores multiple objects.

    parameters
    ----------
    hidden_param: str
       the _private attribute where the object is stored.
    id_param: str
       the parameter of the ID number for the object to pull.
    prob_collection_param: str
       the parameter of the problem of the collection, from which to grab this object from.
    types: type[type]
       the allowed types for making this property settable.
    base_type: type
       the type to coerce all other types to.
    validator: Callable
       A function to call on setting for additional validation
    deletable:
        Whether deletion should be allowed.
    raises
    ------
    BrokenObjectLinkError
        When the object can not be found.
    """

    def decorator(func):
        @make_prop_pointer(hidden_param, types, base_type, validator, deletable)
        @functools.wraps(func)
        def pull_from_problem(self):
            if hasattr(self, hidden_param) and getattr(self, hidden_param) is not None:
                return func(self)
            id_nums = getattr(self, ids_param)
            prob = getattr(self, "_problem")
            new_collection = collect_type()
            if prob is not None and id_nums is not None:
                objs = getattr(prob, prob_collection_param)
                for id_num in id_nums:
                    obj = objs[id_num]
                    new_collection.append(obj)
            setattr(self, hidden_param, new_collection)
            return func(self)

        return pull_from_problem

    return decorator
