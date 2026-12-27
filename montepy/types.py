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
    Check that a value is positive, i.e., :math:`x\gt 0`.

    This is used in a type hint through beartype's ``Is``.

    .. versionadded:: 1.6.0

    Example
    ^^^^^^^

    .. testcode::

        from numbers import Real
        from typing import Annotated
        from beartype.vale import Is
        from montepy.utilities import beartype
        import montepy.types as ty

        @beartype
        def foo(a: Annotated[Real, Is[ty.positive]]):
            pass

    Parameters
    ----------
    x : numbers.Real
        The value to check.

    Returns
    -------
    bool
        ``True`` if the value is positive.

    Raises
    ------
    ValueError
        If the value is not positive.
    """
    return _require(x > 0, x, "positive")


def negative(x):
    r"""
    Check that a value is negative, i.e., :math:`x\lt 0`.

    This is used in a type hint through beartype's ``Is``.

    .. versionadded:: 1.6.0

    Example
    ^^^^^^^

    .. testcode::

        from numbers import Real
        from typing import Annotated
        from beartype.vale import Is
        from montepy.utilities import beartype
        import montepy.types as ty

        @beartype
        def foo(a: Annotated[Real, Is[ty.negative]]):
            pass

    Parameters
    ----------
    x : numbers.Real
        The value to check.

    Returns
    -------
    bool
        ``True`` if the value is negative.

    Raises
    ------
    ValueError
        If the value is not negative.
    """
    return _require(x < 0, x, "negative")


def non_positive(x):
    r"""
    Check that a value is non-positive, i.e., :math:`x\leq 0`.

    This is used in a type hint through beartype's ``Is``.

    .. versionadded:: 1.6.0

    Example
    ^^^^^^^

    .. testcode::

        from numbers import Real
        from typing import Annotated
        from beartype.vale import Is
        from montepy.utilities import beartype
        import montepy.types as ty

        @beartype
        def foo(a: Annotated[Real, Is[ty.non_positive]]):
            pass

    Parameters
    ----------
    x : numbers.Real
        The value to check.

    Returns
    -------
    bool
        ``True`` if the value is non-positive.

    Raises
    ------
    ValueError
        If the value is not non-positive.
    """
    return _require(x <= 0, x, "non-positive")


def non_negative(x):
    r"""
    Check that a value is non-negative, i.e., :math:`x\geq 0`.

    This is used in a type hint through beartype's ``Is``.

    .. versionadded:: 1.6.0

    Example
    ^^^^^^^

    .. testcode::

        from numbers import Real
        from typing import Annotated
        from beartype.vale import Is
        from montepy.utilities import beartype
        import montepy.types as ty

        @beartype
        def foo(a: Annotated[Real, Is[ty.non_negative]]):
            pass

    Parameters
    ----------
    x : numbers.Real
        The value to check.

    Returns
    -------
    bool
        ``True`` if the value is non-negative.

    Raises
    ------
    ValueError
        If the value is not non-negative.
    """
    return _require(x >= 0, x, "non-negative")


def less_than(maximum: Real, equality=False):
    r"""
    Make a check that a value is less than a maximum.

    This is a higher-order function: it takes the maximum, and returns the function that checks a value.
    That function is used in a type hint through beartype's ``Is``.

    .. versionadded:: 1.6.0

    Example
    ^^^^^^^

    .. testcode::

        from numbers import Real
        from typing import Annotated
        from beartype.vale import Is
        from montepy.utilities import beartype
        import montepy.types as ty

        @beartype
        def foo(a: Annotated[Real, Is[ty.less_than(5)]]):
            pass

    Parameters
    ----------
    maximum : Real
        The maximum value to compare against.
    equality : bool
        If true test for :math:`x\leq m` rather than :math:`x\lt m`.

    Returns
    -------
    Callable
        A function that takes a value, returns ``True`` if it passes, and raises ``ValueError`` otherwise.
    """

    def wrapper(x):
        if equality:
            return _require(x <= maximum, x, f"less than or equal to {maximum}")
        return _require(x < maximum, x, f"less than {maximum}")

    return wrapper


def greater_than(minimum: Real, equality: bool = False):
    r"""
    Make a check that a value is greater than a minimum.

    This is a higher-order function: it takes the minimum, and returns the function that checks a value.
    That function is used in a type hint through beartype's ``Is``.

    .. versionadded:: 1.6.0

    Example
    ^^^^^^^

    .. testcode::

        from numbers import Real
        from typing import Annotated
        from beartype.vale import Is
        from montepy.utilities import beartype
        import montepy.types as ty

        @beartype
        def foo(a: Annotated[Real, Is[ty.greater_than(5)]]):
            pass

    Parameters
    ----------
    minimum : Real
        The minimum value to compare against.
    equality : bool
        If true test for :math:`x\geq m` rather than :math:`x\gt m`.

    Returns
    -------
    Callable
        A function that takes a value, returns ``True`` if it passes, and raises ``ValueError`` otherwise.
    """

    def wrapper(x):
        if equality:
            return _require(x >= minimum, x, f"greater than or equal to {minimum}")
        return _require(x > minimum, x, f"greater than {minimum}")

    return wrapper


_ITEM_CONF = BeartypeConf(violation_door_type=TypeError)


def every(item_hint):
    r"""
    Make a check that every item of a collection matches a type hint.

    beartype only checks one randomly chosen item of a container.
    This checks all of them, and reports which item is invalid.

    This is a higher-order function: it takes the type hint of the items,
    and returns a validator that is used directly in ``Annotated``, without ``Is``.

    One-shot iterators, such as generators, are not checked, as doing so would use them up.

    .. versionadded:: 1.6.0

    Example
    ^^^^^^^

    .. testcode::

        from typing import Annotated
        from montepy.utilities import beartype
        import montepy.types as ty

        @beartype
        def foo(a: Annotated[list, ty.every(ty.PositiveInt)]):
            pass

    Parameters
    ----------
    item_hint : type
        The type hint every item must satisfy.

    Returns
    -------
    beartype.vale.Is
        The validator.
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
