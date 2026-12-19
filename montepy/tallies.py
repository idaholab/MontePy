# Copyright 2024-2026, Battelle Energy Alliance, LLC All Rights Reserved.
import warnings

import montepy
import montepy.data_inputs.tally_modifier
from montepy.exceptions import MalformedInputWarning
from montepy.numbered_object_collection import NumberedDataWithLinksObjectCollection
import montepy.types as ty
from montepy.utilities import *


def _check_step(_, value):
    ty.positive("step", "step", value)
    if value % 10 != 0:
        raise ValueError(
            f"Tallies.step must be a multiple of 10 to preserve a "
            f"tally's trailing type digit; got {value}."
        )


class Tallies(NumberedDataWithLinksObjectCollection):
    """
    A container of multiple :class:`~montepy.data_inputs.tally.Tally` instances.

    The :class:`~montepy.data_inputs.tally_modifier.TallyModifier` inputs of
    these tallies, such as ``FM`` inputs, are appended to this collection too,
    and linked to the tally with their number.

    :param objects: the list of tallies to start with if needed
    :type objects: list

    .. versionadded:: 1.6.0
    """

    def __init__(self, objects=None, problem=None):
        self._modifiers = []
        super().__init__(montepy.data_inputs.tally.Tally, objects, problem)
        self._step = 10

    @staticmethod
    def _linked_classes():
        return {montepy.data_inputs.tally_multiplier.TallyMultiplier: "_multiplier"}

    @make_prop_pointer("_step", ty.Integral, validator=_check_step)
    def step(self):
        """The step size to use to find a valid number during cloning.

        This defaults to 10, and must be a positive multiple of 10, so that a
        cloned or renumbered tally keeps the trailing digit of its number,
        which is its tally type.

        Returns
        -------
        int
            the step size
        """
        pass

    @property
    def multipliers(self):
        """The :class:`~montepy.data_inputs.tally_multiplier.TallyMultiplier` instances
        held by this collection.

        Unlike the :class:`~montepy.data_inputs.tally.Tally` instances in this
        collection, these are not stored in a
        :class:`~montepy.numbered_object_collection.NumberedObjectCollection`,
        as a ``TallyMultiplier``'s number is not an independent identity: it
        always matches its parent tally's number, and two ``FM`` inputs can
        transiently share a number before one is linked.

        Returns
        -------
        list
            the tally multipliers ("FM" inputs) in this problem.
        """
        return [
            modifier
            for modifier in self._modifiers
            if isinstance(
                modifier, montepy.data_inputs.tally_multiplier.TallyMultiplier
            )
        ]

    @args_checked
    def append(
        self,
        obj: "montepy.data_inputs.tally.Tally | montepy.data_inputs.tally_modifier.TallyModifier",
        insert_in_data: bool = True,
        **kwargs,
    ):
        super().append(obj, insert_in_data=insert_in_data, **kwargs)

    def _append_linked_hook(self, modifier, insert_in_data=True, **kwargs):
        if modifier not in self._modifiers:
            self._modifiers.append(modifier)
        if self._problem is not None:
            modifier.link_to_problem(self._problem)
            if insert_in_data and modifier not in self._problem.data_inputs:
                self._problem.data_inputs.append(modifier)

    def _delete_hook(self, obj, **kwargs):
        for attr in self._linked_classes().values():
            modifier = getattr(obj, attr, None)
            if modifier is None:
                continue
            if modifier in self._modifiers:
                self._modifiers.remove(modifier)
            if self._problem is not None and modifier in self._problem.data_inputs:
                self._problem.data_inputs.remove(modifier)
            modifier._parent_tally = None
            warnings.warn(
                f'{type(modifier).__name__} "{modifier._class_prefix().upper()}" '
                f"input for tally {obj.number} was removed because its parent "
                "tally was deleted.",
                MalformedInputWarning,
            )
        super()._delete_hook(obj, **kwargs)
