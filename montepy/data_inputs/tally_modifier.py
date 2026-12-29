# Copyright 2026, Battelle Energy Alliance, LLC All Rights Reserved.
from __future__ import annotations

from abc import abstractmethod

import montepy
from montepy.data_inputs.data_input import DataInputAbstract


class TallyModifier(DataInputAbstract):
    """Abstract parent class for data inputs that modify the tally with the same number.

    Examples: ``FM``.

    When a problem is read, these inputs are given to
    :class:`~montepy.tallies.Tallies`, which links each to the
    :class:`~montepy.data_inputs.tally.Tally` with its number.

    .. versionadded:: 1.6.0
    """

    @property
    @abstractmethod
    def parent_tally(self) -> montepy.data_inputs.tally.Tally | None:
        """The tally this input modifies.

        Returns
        -------
        Tally | None
            The tally this input is linked to, or ``None`` if it isn't linked.
        """
        pass

    @abstractmethod
    def _link_to_parent(self, tally: montepy.data_inputs.tally.Tally):
        """Link this input to the tally it modifies.

        Parameters
        ----------
        tally : Tally
            The tally with this input's number.
        """
        pass
