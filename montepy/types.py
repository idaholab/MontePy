# Copyright 2025-2026, Battelle Energy Alliance, LLC All Rights Reserved.
from collections.abc import Iterable, Callable, Sequence, Collection
from numbers import Real, Integral
from typing import Annotated, Self

from beartype import BeartypeConf
from beartype.door import die_if_unbearable
from beartype.vale import Is


def _require(ok, x, description):
    """Raise ``ValueError`` if ``ok`` is false, otherwise pass."""
    if not ok:
        raise ValueError(f"{x!r} must be {description}")
    return True


def positive(x):
    r"""
    A higher-order function to be used with ``beartype`` to ensure a value is positive,
    i.e., :math:`x\gt 0`.

    .. versionadded:: 1.6.0

    Example
    ^^^^^^^

    .. code-block:: python

        from numbers import Real
        from typing import Annotated
        from beartype.vale import Is
        from montepy.utilities import *

        @beartype
        def foo(a: Annotated[Real, Is[positive]]):
            pass

    """
    return _require(x > 0, x, "positive")


def negative(x):
    r"""
    A higher-order function to be used with ``beartype`` to ensure a value is negative,
    i.e., :math:`x\lt 0`.

    .. versionadded:: 1.6.0

    Example
    ^^^^^^^

    .. code-block:: python

        from numbers import Real
        from typing import Annotated
        from beartype.vale import Is
        from montepy.utilities import *

        @beartype
        def foo(a: Annotated[Real, Is[negative]]):
            pass

    """
    return _require(x < 0, x, "negative")


def non_positive(x):
    r"""
    A higher-order function to be used with ``beartype`` to ensure a value is non-positive,
    i.e., :math:`x\leq 0`.

    .. versionadded:: 1.6.0

    Example
    ^^^^^^^

    .. code-block:: python

        from numbers import Real
        from typing import Annotated
        from beartype.vale import Is
        from montepy.utilities import *

        @beartype
        def foo(a: Annotated[Real, Is[non_positive]]):
            pass

    """
    return _require(x <= 0, x, "non-positive")


def non_negative(x):
    r"""
    A higher-order function to be used with ``beartype`` to ensure a value is non-negative,
    i.e., :math:`x\geq 0`.

    .. versionadded:: 1.6.0

    Example
    ^^^^^^^

    .. code-block:: python

        from numbers import Real
        from typing import Annotated
        from beartype.vale import Is
        from montepy.utilities import *

        @beartype
        def foo(a: Annotated[Real, Is[non_negative]]):
            pass

    """
    return _require(x >= 0, x, "non-negative")


def less_than(maximum: Real, equality=False):
    r"""
    A higher-order function for use with ``beartype`` to enforce a value being less than a value.

    .. versionadded:: 1.6.0


    Examples
    ^^^^^^^^
    This can be used to annotate a value

    .. code-block:: python

        import numbers
        import typing
        from beartype.vale import Is
        from montepy.utilities import *

        @beartype
        def foo(a: typing.Annotated[numbers.Real, Is[less_than(5)]]):
            pass

    Parameters
    ----------
    maximum: Real
        The maximum value to be tested against.
    equality: bool
        if true test for :math:`x\leq m` rather than :math:`x\lt m`
    """

    def wrapper(x):
        if equality:
            return _require(x <= maximum, x, f"less than or equal to {maximum}")
        return _require(x < maximum, x, f"less than {maximum}")

    return wrapper


def greater_than(minimum: Real, equality: bool = False):
    r"""
    A higher-order function for use with ``beartype`` to enforce a value being greater than a value.

    .. versionadded:: 1.6.0


    Examples
    ^^^^^^^^
    This can be used to annotate a value

    .. code-block:: python

        import numbers
        import typing
        from beartype.vale import Is
        from montepy.utilities import *

        @beartype
        def foo(a: typing.Annotated[numbers.Real, Is[greater_than(5)]]):
            pass

    Parameters
    ----------
    minimum: Real
        The minimum value to be tested against.
    equality: bool
        if true test for :math:`x\geq m` rather than :math:`x\gt m`
    """

    def wrapper(x):
        if equality:
            return _require(x >= minimum, x, f"greater than or equal to {minimum}")
        return _require(x > minimum, x, f"greater than {minimum}")

    return wrapper


_ITEM_CONF = BeartypeConf(violation_door_type=TypeError)


def every(item_hint):
    r"""
    A validator for use with ``Annotated`` that checks every item of a collection.

    beartype only checks one randomly chosen item of a container.
    This checks all of them, and reports which item is invalid.

    One-shot iterators, such as generators, are not checked, as doing so would use them up.

    .. versionadded:: 1.6.0

    Example
    ^^^^^^^

    .. code-block:: python

        @beartype
        def foo(a: Annotated[list, every(PositiveInt)]):
            pass

    Parameters
    ----------
    item_hint: type
        The type hint every item must satisfy.
    """

    def check(items):
        if not isinstance(items, Collection):
            return True
        for index, item in enumerate(items):
            try:
                die_if_unbearable(item, item_hint, conf=_ITEM_CONF)
            except (TypeError, ValueError) as e:
                raise type(e)(f"item {index} is invalid: {item!r}. {e}") from e
        return True

    return Is[check]


type PositiveInt = Annotated[Integral, Is[positive]]
r"""
An integer that is positive, i.e., a member of the set :math:`\mathbb{Z}_{\gt0}`.

.. versionadded:: 1.6.0
"""

type NegativeInt = Annotated[Integral, Is[negative]]
r"""
An integer that is negative, i.e., a member of the set :math:`\mathbb{Z}_{\lt0}`.

.. versionadded:: 1.6.0
"""

type NonNegativeInt = Annotated[Integral, Is[non_negative]]
r"""
An integer that is non-negative, i.e., a member of the set :math:`\mathbb{Z}_{\geq0}`.

.. versionadded:: 1.6.0
"""

type PositiveReal = Annotated[Real, Is[positive]]
r"""
A real number that is positive, i.e., a member of the set :math:`\mathbb{R}_{\gt0}`.

.. versionadded:: 1.6.0
"""

type NegativeReal = Annotated[Real, Is[negative]]
r"""
A real number that is negative, i.e., a member of the set :math:`\mathbb{R}_{\lt0}`.

.. versionadded:: 1.6.0
"""

type NonNegativeReal = Annotated[Real, Is[non_negative]]
r"""
A real number that is not negative, i.e., a member of the set :math:`\mathbb{R}_{\geq0}`.

.. versionadded:: 1.6.0
"""

type VersionType = tuple[PositiveInt, NonNegativeInt, NonNegativeInt]
r"""
A 3-tuple of ``(major, minor, patch)`` version integers.

.. versionadded:: 1.6.0
"""

type ListOfInts = Annotated[list[Integral], every(Integral)]
r"""
A list of integers, with every item checked.

.. versionadded:: 1.6.0
"""

type ListOfPositiveInts = Annotated[list[Integral], every(PositiveInt)]
r"""
A list of positive integers, with every item checked.

.. versionadded:: 1.6.0
"""

type ListOfNegativeInts = Annotated[list[Integral], every(NegativeInt)]
r"""
A list of negative integers, with every item checked.

.. versionadded:: 1.6.0
"""

type ListOfNonNegativeInts = Annotated[list[Integral], every(NonNegativeInt)]
r"""
A list of non-negative integers, with every item checked.

.. versionadded:: 1.6.0
"""

type ListOfReals = Annotated[list[Real], every(Real)]
r"""
A list of real numbers, with every item checked.

.. versionadded:: 1.6.0
"""

type ListOfPositiveReals = Annotated[list[Real], every(PositiveReal)]
r"""
A list of positive real numbers, with every item checked.

.. versionadded:: 1.6.0
"""

type ListOfNegativeReals = Annotated[list[Real], every(NegativeReal)]
r"""
A list of negative real numbers, with every item checked.

.. versionadded:: 1.6.0
"""

type ListOfNonNegativeReals = Annotated[list[Real], every(NonNegativeReal)]
r"""
A list of non-negative real numbers, with every item checked.

.. versionadded:: 1.6.0
"""
