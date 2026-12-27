# Copyright 2024-2026, Battelle Energy Alliance, LLC All Rights Reserved.
from __future__ import annotations
import montepy
from montepy.utilities import *
from montepy.data_inputs.transform import Transform
from montepy.numbered_object_collection import NumberedDataObjectCollection
import montepy.types as ty
from typing import TYPE_CHECKING

# circular imports: montepy/__init__.py binds these names at runtime for beartype
if TYPE_CHECKING:
    from montepy.mcnp_problem import MCNP_Problem


class Transforms(NumberedDataObjectCollection):
    """A container of multiple :class:`~montepy.Transform` instances.

    This collection can be sliced to get a subset of the Transforms.
    Slicing is done based on the Transform numbers, not their order in the input.
    For example, ``problem.transforms[1:3]`` will return a new `Transforms` collection
    containing Transforms with numbers from 1 to 3, inclusive.

    See also
    --------
    :class:`~montepy.numbered_object_collection.NumberedObjectCollection`

    Notes
    -----

    For examples see the ``NumberedObjectCollection`` :ref:`collect ex`.
    """

    def __init__(
        self,
        objects: ty.Iterable[Transform] | None = None,
        problem: MCNP_Problem | None = None,
    ):
        super().__init__(Transform, objects, problem)
