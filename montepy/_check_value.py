"""
Utilities for checking values

.. note::
    Some of this software was taken from OpenMC.
    See the :download:`LICENSE` file for the specific licenses.
"""

"""
Copyright (c) 2014-2025 Massachusetts Institute of Technology, UChicago Argonne
LLC, Battelle Energy Alliance, and OpenMC contributors

Permission is hereby granted, free of charge, to any person obtaining a copy of
this software and associated documentation files (the "Software"), to deal in
the Software without restriction, including without limitation the rights to
use, copy, modify, merge, publish, distribute, sublicense, and/or sell copies of
the Software, and to permit persons to whom the Software is furnished to do so,
subject to the following conditions:

The above copyright notice and this permission notice shall be included in all
copies or substantial portions of the Software.

THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY, FITNESS
FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE AUTHORS OR
COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER LIABILITY, WHETHER
IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM, OUT OF OR IN
CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE SOFTWARE.
"""

import copy
import os
from collections.abc import Callable, Iterable, Iterator
from enum import EnumType
import functools

from montepy import _wrapping
import inspect
import numpy as np
import sys
import types
import typing

# Type for arguments that accept file paths
PathLike = str | os.PathLike

_UNION_TYPES = (types.UnionType, typing._UnionGenericAlias)

# handle 3.14 deprecation of typing._UnionGenericAlias
if sys.version_info >= (3, 14):  # pragma: no cover
    _UNION_TYPES = _UNION_TYPES[:-1]


def _checks_iterable_items(arg_type) -> bool:
    """Whether ``arg_type`` is, or has a union member that is, ``Iterable[...]``.

    Checking an argument against ``Iterable[...]`` iterates over it, which
    would use up a one-shot iterator such as a generator.
    """
    if isinstance(arg_type, typing.TypeAliasType):
        arg_type = arg_type.__value__
    if isinstance(arg_type, typing._AnnotatedAlias):
        arg_type = typing.get_args(arg_type)[0]
    if isinstance(arg_type, _UNION_TYPES):
        return any(_checks_iterable_items(arg) for arg in typing.get_args(arg_type))
    return typing.get_origin(arg_type) is Iterable and bool(typing.get_args(arg_type))


def _prepare_type_checker(func, arg_spec, none_ok):
    arg_type = arg_spec.annotation
    if arg_type is inspect._empty:
        return
    if isinstance(arg_type, str):
        arg_type = None
        materialize = None
    else:
        arg_type = typing.get_type_hints(func, include_extras=True)[arg_spec.name]
        materialize = _checks_iterable_items(arg_type)

    def type_evaler(arg):
        nonlocal arg_type, materialize
        # if annotations are used; evaluate on first call
        if arg_type is None:
            arg_type = typing.get_type_hints(func, include_extras=True)[arg_spec.name]
            materialize = _checks_iterable_items(arg_type)
        # Checking the items would use up an iterator, so check, and pass on,
        # a list of them.
        if materialize and isinstance(arg, Iterator):
            arg = list(arg)
        check_type_and_value(
            func.__qualname__, arg_spec.name, arg, arg_type, none_ok=none_ok
        )
        return arg

    return type_evaler


def args_checked(func: Callable):
    """
    A function decorator that enforces type annotations for the function when ran.

    This will read the type annotations for all arguments and enforce that the argument is of
    that type at run-time.
    Value restrictions can also be applied as well with ``typing.Annotated``.

    Checking an argument annotated as ``Iterable[...]`` iterates over it. So a
    one-shot iterator, such as a generator, given for one is converted to a
    ``list``, and the function gets that list.

    Examples
    ^^^^^^^^

    This will ensure that all arguments have to be an integer,

    .. doctest::

        >>> from montepy.utilities import *
        >>> import montepy.types as ty
        >>>
        >>> @args_checked
        ... def foo(a: int) -> int:
        ...    return a
        >>> print(foo(1))
        1
        >>> print(foo("a"))
        Traceback (most recent call last):
        ...
        TypeError: Unable to set "a" for "foo" to "a" which is not of type "int"

    Values can be checked as by using ``typing.Annotated`` to add an annotation of the values that are allowed
    (via a special value checking function),

    .. doctest::

        >>> import typing
        >>> import montepy.types as ty
        >>>
        >>> @args_checked
        ... def bar(a: typing.Annotated[int, ty.positive]) -> int:
        ...     return a
        >>> print(bar(1))
        1
        >>> print(bar(0))
        Traceback (most recent call last):
        ...
        ValueError: Unable to set "a" for "bar" to "0" since it is less than or equal to "0"



    Parameters
    ----------
    func: collections.abc.Callable
        The function to decorate

    Returns
    -------
    Callable
        A decorated function that will do type and value checking at run time based on the annotation.

    Raises
    ------
    TypeError
        If an argument of the wrong type is provided
    ValueError
        If an argument of the right type, but wrong value is given.
    """

    args_spec = inspect.signature(func)
    arg_checkers = {}
    positional_names = []
    var_positional_name = None
    var_keyword_name = None
    for arg_name, arg_spec in args_spec.parameters.items():
        checkers = []
        none_ok = arg_spec.default is None
        type_checker = _prepare_type_checker(func, arg_spec, none_ok)
        if type_checker:
            checkers.append(type_checker)
        arg_checkers[arg_name] = checkers
        kind = arg_spec.kind
        if kind in (
            inspect._ParameterKind.POSITIONAL_ONLY,
            inspect._ParameterKind.POSITIONAL_OR_KEYWORD,
        ):
            positional_names.append(arg_name)
        elif kind == inspect._ParameterKind.VAR_POSITIONAL:
            var_positional_name = arg_name
        elif kind == inspect._ParameterKind.VAR_KEYWORD:
            var_keyword_name = arg_name
    num_positional = len(positional_names)
    var_positional_checkers = (
        arg_checkers[var_positional_name] if var_positional_name else []
    )
    var_keyword_checkers = arg_checkers[var_keyword_name] if var_keyword_name else []

    @_wrapping.wraps(func)
    def wrapper(*args, **kwargs):
        # Map call arguments straight to their checkers by position/name,
        # using the signature shape precomputed above, instead of
        # re-deriving that mapping on every call via inspect.Signature.bind().
        # A malformed call (wrong arity, unknown kwarg, etc.) simply skips
        # checking here and is left to raise its own TypeError from the
        # real call below, same as bind() would have raised, just without
        # duplicating that validation up front.
        # A checker returns the value to pass on: a one-shot iterator is
        # replaced with a list, since checking its items uses it up.
        new_args = None
        for i, val in enumerate(args):
            if i < num_positional:
                checkers = arg_checkers[positional_names[i]]
            elif var_positional_name is not None:
                checkers = var_positional_checkers
            else:
                continue
            for checker in checkers:
                checked = checker(val)
                if checked is not val:
                    if new_args is None:
                        new_args = list(args)
                    new_args[i] = val = checked
        if new_args is not None:
            args = new_args
        for name, val in kwargs.items():
            checkers = arg_checkers.get(name)
            if checkers is None:
                if var_keyword_name is None:
                    continue
                checkers = var_keyword_checkers
            for checker in checkers:
                checked = checker(val)
                if checked is not val:
                    kwargs[name] = val = checked
        try:
            return func(*args, **kwargs)
        except Exception as e:
            raise e.with_traceback(e.__traceback__.tb_next)

    return wrapper


def check_type_and_value(
    func_name: str,
    name: str,
    value: typing.Any,
    expected_type: typing.GenericAlias,
    expected_iter_type: typing.GenericAlias = None,
    *,
    none_ok: bool = False,
):
    """Check one argument's type and any ``Annotated`` value constraints.

    Called by ``args_checked`` for each bound argument. Strips ``Annotated``
    metadata (value-constraint callables from ``montepy.types``, e.g.
    ``positive``) from ``expected_type``, delegates the bare type check to
    :func:`check_type`, then invokes each constraint callable in turn.

    Parameters
    ----------
    func_name : str
        Name of the decorated function, used in error messages.
    name : str
        Argument name, used in error messages.
    value : object
        The argument value to validate.
    expected_type : type
        The annotation from the function signature. May be a plain type, a
        parameterised generic (e.g. ``list[int]``), or an ``Annotated`` type whose
        extra args are constraint callables.
    expected_iter_type : type | None, optional
        Expected element type when ``value`` is iterable.
    none_ok : bool, optional
        Whether ``None`` passes validation without further checks.
    """
    annotations = []
    if isinstance(expected_type, typing.TypeAliasType):
        expected_type = expected_type.__value__
    if isinstance(expected_type, typing._AnnotatedAlias):
        args = typing.get_args(expected_type)
        annotations = args[1:]
        expected_type = args[0]
    check_type(
        func_name, name, value, expected_type, expected_iter_type, none_ok=none_ok
    )
    if value is None:
        return
    for annotation in annotations:
        annotation(func_name, name, value)


def _union_shape_matches(value: typing.Any, arg: typing.Any) -> bool:
    """Cheaply check if ``value`` could plausibly satisfy a Union member.

    For a plain type this is just ``isinstance(value, arg)``. For a
    parameterised generic (e.g. ``list[int]``) this checks ``value`` against
    the generic's origin (e.g. ``list``), without walking any elements.
    ``Annotated`` members are unwrapped to their underlying type first,
    since ``typing.get_origin`` returns ``typing.Annotated`` itself, not the
    wrapped type.
    """
    if isinstance(arg, typing._AnnotatedAlias):
        arg = typing.get_args(arg)[0]
    origin = typing.get_origin(arg)
    if origin is None:
        origin = arg
    return isinstance(origin, type) and isinstance(value, origin)


def check_type(
    func_name: str,
    name: str,
    value: typing.Any,
    expected_type: typing.GenericAlias,
    expected_iter_type: typing.GenericAlias = None,
    *,
    none_ok: bool = False,
):
    """Ensure that an object is of an expected type. Optionally, if the object is
    iterable, check that each element is of a particular type.

    Parameters
    ----------
    func_name : str
        The name of the function this was called from
    name : str
        Description of value being checked
    value : object
        Object to check type of
    expected_type : type | Iterable[type]
        type to check object against
    expected_iter_type : type | Iterable[type] | None, optional
        Expected type of each element in value, assuming it is iterable. If
        None, no check will be performed.
    none_ok : bool, optional
        Whether None is allowed as a value

    """
    if none_ok and value is None:
        return

    def raise_error():
        if isinstance(expected_type, Iterable) and not isinstance(
            expected_type, EnumType
        ):
            msg = (
                'Unable to set "{}" for "{}" to "{}" which is not one of the '
                'following types: "{}"'.format(
                    name,
                    func_name,
                    value,
                    ", ".join([t.__name__ for t in expected_type]),
                )
            )
        elif isinstance(expected_type, type):
            msg = (
                f'Unable to set "{name}" for "{func_name}" to "{value}" which is not of type "'
                f'{expected_type.__name__}"'
            )
        else:
            msg = (
                f'Unable to set "{name}" for "{func_name}" to "{value}" which is not of type "'
                f'{expected_type}"'
            )
        raise TypeError(msg)

    # detect complicated recursion of types
    if isinstance(expected_type, _UNION_TYPES):
        # handle cases isisntance can't (not all types are classes)
        args = typing.get_args(expected_type)
        if any(not isinstance(t, type) for t in args):
            # Cheaply narrow down to the union members whose *container* type
            # actually matches before doing the expensive (and possibly
            # recursive, per-element) full validation. This avoids using a
            # raised-and-caught TypeError as the mechanism for rejecting
            # mismatched branches, e.g. `list[Particle] | set[Particle]`
            # given a set no longer has to fully walk+reject the list branch.
            candidates = [arg for arg in args if _union_shape_matches(value, arg)]
            if not candidates:
                raise_error()
            if len(candidates) == 1:
                check_type_and_value(
                    func_name, name, value, candidates[0], none_ok=none_ok
                )
                return
            # rare: multiple branches share the same container type (e.g.
            # list[int] | list[str]); only now do we need to actually try
            # each candidate to disambiguate.
            errors = []
            for arg in candidates:
                try:
                    check_type_and_value(func_name, name, value, arg, none_ok=none_ok)
                except TypeError as e:
                    errors.append(e)
            if len(errors) == len(candidates):
                raise_error()
            return

    if isinstance(expected_type, typing.GenericAlias):
        return check_type_iterable(
            func_name, name, value, expected_type, none_ok=none_ok
        )

    if not isinstance(value, expected_type):
        raise_error()
    if expected_iter_type:

        def raise_iter_err(e=None):
            if isinstance(expected_iter_type, Iterable):
                msg = (
                    'Unable to set "{}" for "{}" to "{}" since each item must be '
                    'one of the following types: "{}"'.format(
                        name,
                        func_name,
                        value,
                        ", ".join([str(t) for t in expected_iter_type]),
                    )
                )
            else:
                type_str = str(expected_iter_type)
                msg = (
                    f'Unable to set "{name}" for "{func_name}" to "{value}" since each '
                    f'item must be of type "{type_str}"'
                )
            if e is not None:
                raise TypeError(msg) from e
            raise TypeError(msg)  # pragma: no cover

        def check_np_type(e_type):
            for element in value.flat:
                try:
                    check_type_and_value(func_name, f"{name}-elements", element, e_type)
                except TypeError as e:
                    raise_iter_err(e)

        if isinstance(value, np.ndarray):
            if value.dtype.type != np.object_ and isinstance(
                expected_iter_type, _UNION_TYPES
            ):
                errors = []
                check_np_type(expected_iter_type)
            else:
                check_np_type(expected_iter_type)
            return

        for item in value:
            try:
                check_type_and_value(
                    func_name, f"{name}-item", item, expected_iter_type
                )
            except TypeError as e:
                raise_iter_err(e)


def check_type_iterable(
    func_name: str,
    name: str,
    value: typing.Any,
    expected_type: typing.GenericAlias,
    *,
    none_ok: bool = False,
):
    """Check a ``GenericAlias`` annotation (e.g. ``list[int]``, ``dict[str, int]``).

    Called internally by :func:`check_type` when it detects the annotation is a
    ``GenericAlias``. Extracts the origin type and element-type arguments, then
    recurses into :func:`check_type_and_value` for each element.

    Parameters
    ----------
    func_name : str
        Name of the decorated function, used in error messages.
    name : str
        Argument name, used in error messages.
    value : object
        The argument value to validate.
    expected_type : type
        A parameterised generic such as ``list[int]`` or ``dict[str, float]``.
    none_ok : bool, optional
        Whether ``None`` passes validation without further checks.
    """
    base_cls = typing.get_origin(expected_type)
    args = typing.get_args(expected_type)
    check_type_and_value(func_name, name, value, base_cls, none_ok=none_ok)
    if base_cls == dict:
        assert len(args) == 2, "Dict type requires two typing annotations"
        check_type_and_value(
            func_name,
            f"{name}-keys",
            list(value.keys()),
            list,
            args[0],
            none_ok=none_ok,
        )
        check_type_and_value(
            func_name,
            f"{name}-values",
            list(value.values()),
            list,
            args[1],
            none_ok=none_ok,
        )
    elif base_cls == tuple:
        assert len(args) == len(
            value
        ), "Tuple type must have the exact number of arguments specified."
        for idx, (arg, val) in enumerate(zip(args, value)):
            check_type_and_value(func_name, f"{name}-item[{idx}]", val, arg)
    elif issubclass(base_cls, Iterable):
        check_type_and_value(
            func_name, f"{name}-items", value, base_cls, args[0], none_ok=none_ok
        )


def check_length(func_name, name, value, length_min, length_max=None):
    """Ensure that a sized object has length within a given range.

    Parameters
    ----------
    func_name : str
        The name of the function this was called from
    name : str
        Description of value being checked
    value : collections.abc.Sized
        Object to check length of
    length_min : ty.NonNegativeInt
        Minimum length of object
    length_max : ty.NonNegativeInt | None, optional
        Maximum length of object. If None, it is assumed object must be of
        length length_min.

    """

    if length_max is None:
        if len(value) < length_min:
            msg = (
                f'Unable to set "{name}" for "{func_name}" to "{value}" since it must be at '
                f'least of length "{length_min}"'
            )
            raise ValueError(msg)
    elif not length_min <= len(value) <= length_max:
        if length_min == length_max:
            msg = (
                f'Unable to set "{name}" for "{func_name}" to "{value}" since it must be of '
                f'length "{length_min}"'
            )
        else:
            msg = (
                f'Unable to set "{name}" for "{func_name}" to "{value}" since it must have '
                f'length between "{length_min}" and "{length_max}"'
            )
        raise ValueError(msg)


def check_increasing(func_name: str, name: str, value, equality: bool = False):
    """Ensure that a list's elements are strictly or loosely increasing.

    Parameters
    ----------
    func_name : str
        The name of the function this was called from
    name : str
        Description of value being checked
    value : Iterable
        Object to check if increasing
    equality : bool, optional
        Whether equality is allowed. Defaults to False.

    """
    if equality:
        if not np.all(np.diff(value) >= 0.0):
            raise ValueError(
                f'Unable to set "{name}"  for "{func_name}" to "{value}" since its '
                "elements must be increasing."
            )
    elif not equality:
        if not np.all(np.diff(value) > 0.0):
            raise ValueError(
                f'Unable to set "{name}" for "{func_name}" to "{value}" since its '
                "elements must be strictly increasing."
            )


def check_value(
    func_name: str, name: str, value: typing.GenericAlias, accepted_values: typing.Any
):
    """Ensure that an object's value is contained in a set of acceptable values.

    Parameters
    ----------
    func_name : str
        The name of the function this was called from
    name : str
        Description of value being checked
    value : collections.abc.Iterable
        Object to check
    accepted_values : collections.abc.Container
        Container of acceptable values

    """

    if value not in accepted_values:
        msg = (
            f'Unable to set "{name}" for "{func_name}" to "{value}" since it is not in '
            f'"{accepted_values}"'
        )
        raise ValueError(msg)


def check_less_than(func_name: str, name: str, value, maximum, equality=False):
    """Ensure that an object's value is less than a given value.

    Parameters
    ----------
    func_name : str
        The name of the function this was called from
    name : str
        Description of the value being checked
    value : object
        Object to check
    maximum : object
        Maximum value to check against
    equality : bool, optional
        Whether equality is allowed. Defaults to False.

    """

    if equality:
        if value > maximum:
            msg = (
                f'Unable to set "{name}" for "{func_name}" to "{value}" since it is greater '
                f'than "{maximum}"'
            )
            raise ValueError(msg)
    else:
        if value >= maximum:
            msg = (
                f'Unable to set "{name}" for "{func_name}" to "{value}" since it is greater '
                f'than or equal to "{maximum}"'
            )
            raise ValueError(msg)


def check_greater_than(func_name, name, value, minimum, equality=False):
    """Ensure that an object's value is greater than a given value.

    Parameters
    ----------
    func_name : str
        The name of the function this was called from
    name : str
        Description of the value being checked
    value : object
        Object to check
    minimum : object
        Minimum value to check against
    equality : bool, optional
        Whether equality is allowed. Defaults to False.

    """

    if equality:
        if value < minimum:
            msg = (
                f'Unable to set "{name}" for "{func_name}" to "{value}" since it is less than '
                f'"{minimum}"'
            )
            raise ValueError(msg)
    else:
        if value <= minimum:
            msg = (
                f'Unable to set "{name}" for "{func_name}" to "{value}" since it is less than '
                f'or equal to "{minimum}"'
            )
            raise ValueError(msg)


class CheckedList(list):
    """A list for which each element is type-checked as it's added

    Parameters
    ----------
    expected_type : type | Iterable[type]
        Type(s) which each element should be
    name : str
        Name of data being checked
    items : Iterable, optional
        Items to initialize the list with

    """

    def __init__(self, expected_type, name, items=None):
        super().__init__()
        self.expected_type = expected_type
        self.name = name
        if items is not None:
            for item in items:
                self.append(item)

    def __add__(self, other):
        new_instance = copy.copy(self)
        new_instance += other
        return new_instance

    def __radd__(self, other):
        return self + other

    def __iadd__(self, other):
        check_type(
            "CheckedList add operand", self.name, other, Iterable, self.expected_type
        )
        for item in other:
            self.append(item)
        return self

    def append(self, item):
        """Append item to list

        Parameters
        ----------
        item : object
            Item to append

        """
        check_type("CheckedList.append", self.name, item, self.expected_type)
        super().append(item)

    def insert(self, index, item):
        """Insert item before index

        Parameters
        ----------
        index : ty.Integral
            Index in list
        item : object
            Item to insert

        """
        check_type("CheckedList.insert", self.name, item, self.expected_type)
        super().insert(index, item)
