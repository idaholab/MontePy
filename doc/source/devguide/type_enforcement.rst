.. meta::
   :description lang=en:
        How to use beartype, typing.Annotated, and montepy.types for type and value enforcement in MontePy.

.. _args_type:

Type and Value Enforcement
==========================

A core principle of MontePy is that users will make mistakes and sometimes provide invalid values,
either the wrong data type, or a nonsensical value.
MontePy enforces this validity with type annotations checked at run time by
`beartype <https://beartype.readthedocs.io/>`_,
rather than relying on a series of boilerplate type and value checks.
The decorator is in :mod:`montepy.utilities`, and useful types are stored in :mod:`montepy.types`.

A wrong type raises a ``TypeError``, and a wrong value raises a ``ValueError``.

Enforcing a Function's Annotations
------------------------------------

The decorator :func:`~montepy.utilities.beartype` checks, at run time, that all values passed to a
function, and the value it returns, match its type annotations.
Import it from :mod:`montepy.utilities`, not from ``beartype``, so that the right errors are raised.

.. doctest::

        >>> from montepy.utilities import *
        >>> import montepy.types as ty
        >>>
        >>> @beartype
        ... def foo(a: int) -> int:
        ...    return a
        >>> print(foo(1))
        1
        >>> try:
        ...    foo("a")
        ... except TypeError:
        ...    print("TypeError")
        TypeError

``@beartype`` must be directly above ``def``, below all other decorators.

.. code-block:: python

   @property_name.setter
   @needs_full_ast
   @beartype
   def property_name(self, value: str):
       pass

.. warning::

   If ``@beartype`` is above a decorator that uses :func:`functools.wraps`, such as ``needs_full_ast``,
   it silently checks nothing.

An argument that may be ``None`` must say so in its annotation, even if ``None`` is its default:

.. testcode::

   @beartype
   def bar(a: ty.PositiveInt | None = None):
       pass

.. Note::

   When working with numbers avoid using the types ``float`` and ``int``.
   An ``int`` can substitute for a ``float`` in almost all cases, and
   sometimes libraries, like numpy, provide their own equivalent types.
   Rather you should use the `numbers <https://docs.python.org/3/library/numbers.html>`_ package instead.
   Specifically ``numbers.Real`` and ``numbers.Integral`` are the most commonly used types in
   MontePy.

For numpy arrays use :obj:`numpy.typing.NDArray`, which also checks the data type:

.. testcode::

   import numpy as np
   import numpy.typing as npt


   @beartype
   def baz(a: npt.NDArray[np.integer] | npt.NDArray[np.floating]):
       pass

Value Enforcement
------------------

Values are checked with `typing.Annotated <https://docs.python.org/3/library/typing.html#typing.Annotated>`_
and beartype's ``Is``. The most common types are in :mod:`montepy.types`, such as
:data:`~montepy.types.PositiveInt`:

.. doctest::

        >>> @beartype
        ... def foo(a: ty.PositiveInt):
        ...    pass
        >>> foo(-1)
        Traceback (most recent call last):
        ...
        ValueError: -1 must be positive

Other limits can be made with the functions in :mod:`montepy.types`, such as
:func:`~montepy.types.greater_than`:

.. testcode::

   from numbers import Integral
   from typing import Annotated
   from beartype.vale import Is


   @beartype
   def foo(a: Annotated[Integral, Is[ty.greater_than(0)], Is[ty.less_than(5)]]):
       pass

.. warning::

   The function must be wrapped in ``Is[]``. beartype silently ignores a bare function in ``Annotated``.

Writing a Custom Value Enforcer
^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^

A value enforcer takes the value, and either returns ``True``, or raises a ``ValueError``:

.. testcode::

   def even(x):
       if x % 2:
           raise ValueError(f"{x} must be even")
       return True


   @beartype
   def foo(a: Annotated[Integral, Is[even]]):
       pass

Containers
----------

To keep the cost constant, beartype only checks **one randomly chosen item** of a container.
So ``list[ty.PositiveInt]`` will often accept a list with a negative number in it.
MontePy checks every item with :func:`~montepy.types.every`, or with one of the ``ListOf``
types, such as :data:`~montepy.types.ListOfPositiveReals`:

.. doctest::

        >>> @beartype
        ... def foo(a: ty.ListOfNonNegativeInts, b: Annotated[ty.Iterable[str], ty.every(str)]):
        ...    pass
        >>> try:
        ...    foo([1, -1], ["a"])
        ... except ValueError as e:
        ...    print(str(e).split(".")[0])
        item 1 is invalid: -1

Use these for every list, sequence, or iterable argument.
Tuples of a fixed length, such as ``tuple[str, int]``, are fully checked without them.

.. warning::

   :func:`~montepy.types.every` does not check one-shot iterators, such as generators,
   because that would use them up.
   A function that loops over an argument twice must first convert it to a ``list``.

Circular Imports
----------------

beartype looks up the names in an annotation when it decorates the function, or, if a name does not exist yet,
when the function is called.
A dotted name such as ``montepy.MCNP_Problem`` fails while MontePy is being imported.
So for a class that cannot be imported because it would be circular:

#. Use ``from __future__ import annotations``.
#. Import it only for type checkers, and use the bare name in annotations:

   .. code-block:: python

      from typing import TYPE_CHECKING

      if TYPE_CHECKING:
          from montepy.mcnp_problem import MCNP_Problem

#. Add the name to ``_bind_forward_references`` in ``montepy/__init__.py``,
   which adds it to the module once everything has been imported.

If the last step is missed, calling the function raises an error about an unresolvable forward reference.

Example
--------

Note that the below example is the preferred method to import the types and ``beartype``.

.. testcode::

   from montepy.utilities import *
   import montepy.types as ty

   @beartype
   def foo(a: str, b: ty.PositiveInt):
       pass
