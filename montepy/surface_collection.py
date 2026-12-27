# Copyright 2024-2026, Battelle Energy Alliance, LLC All Rights Reserved.
from __future__ import annotations
import montepy
from montepy.utilities import *
from montepy.numbered_object_collection import NumberedObjectCollection
from montepy.surfaces.surface import Surface
from montepy.surfaces.surface_type import SurfaceType
import montepy.types as ty
from typing import TYPE_CHECKING

# circular imports: montepy/__init__.py binds these names at runtime for beartype
if TYPE_CHECKING:
    from montepy.mcnp_problem import MCNP_Problem


def __create_surface_generator(surf_type):
    """A function for a Descriptor for the Surfaces collection.

    This is meant to make it possible to get a generator at
    surfaces.pz

    This works by creating a closure that is a generator.
    This closure is then passed to ``property()`` to create a property
    """

    def closure(obj):
        for surf in obj.objects:
            if surf.surface_type == surf_type:
                yield surf

    return closure


class Surfaces(NumberedObjectCollection):
    """A collection of multiple :class:`montepy.surfaces.surface.Surface` instances.

    This collection can be sliced to get a subset of the surfaces.
    Slicing is done based on the surface numbers, not their order in the input.
    For example, ``problem.surfaces[1:3]`` will return a new `Surfaces` collection
    containing surfaces with numbers from 1 to 3, inclusive.

    See also
    --------
    :class:`~montepy.numbered_object_collection.NumberedObjectCollection`


    This collection has a generator for every supported type of MCNP surface.
    These are accessed by the for lower case version of the MCNP mnemonic.
    For example you can access all planes normal to the z-axis through .pz

    This example will shift all PZ surfaces up by 10 cm.

    .. testcode:: python

        import montepy
        problem = montepy.read_input("tests/inputs/test.imcnp")
        for surface in problem.surfaces.pz:
            surface.location += 10

    Notes
    -----

    For examples see the ``NumberedObjectCollection`` :ref:`collect ex`.

    Parameters
    ----------
    surfaces : list
        the list of surfaces to start with if needed
    """

    @beartype
    def __init__(
        self,
        surfaces: ty.Annotated[ty.Iterable[Surface], ty.every(Surface)] | None = None,
        problem: MCNP_Problem | None = None,
    ):
        super().__init__(Surface, surfaces, problem)


def __setup_surfaces_generators():
    for surf_type in SurfaceType:
        doc = f"Generator for getting all surfaces of type *{surf_type.description}* or ``{surf_type.value}``"
        getter = property(__create_surface_generator(surf_type), doc=doc)
        setattr(Surfaces, surf_type.name.lower(), getter)


__setup_surfaces_generators()
