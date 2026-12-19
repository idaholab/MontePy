# Copyright 2024-2025, Battelle Energy Alliance, LLC All Rights Reserved.
from __future__ import annotations

import re

import montepy.types as ty
from typing import Generator
import numpy as np


import montepy
from montepy.utilities import *
from montepy.cells import Cells
from montepy.input_parser.mcnp_input import Input
from montepy.input_parser.block_type import BlockType
from montepy.input_parser import syntax_node
from montepy.numbered_mcnp_object import Numbered_MCNP_Object
import montepy.types as ty


def _cell_text_may_set_universe(cell: montepy.Cell, number: ty.Integral) -> bool:
    """Whether an unparsed cell's text may put it in universe ``number``.

    A cell is put in a universe by its ``U=n`` parameter, with ``U=-n`` for a
    cell that isn't truncated by a higher-level cell (:manual631sub:`5.5.5.1`).
    This matches ``U``, then an optional ``=``, then the number, as whole
    words, ignoring case. Only the ``U`` parameter is matched, so ``IMP:N=1``
    doesn't make every cell a candidate for universe 1. Spaces, line breaks
    and ``&`` continuations are allowed around the ``=``.

    This can only rule out a cell. A cell in a universe from a data-block
    ``U`` input doesn't name it in its own text, so callers check that first.

    Parameters
    ----------
    cell : Cell
        The unparsed cell to check.
    number : ty.Integral
        The universe number.

    Returns
    -------
    bool
        ``False`` if the cell's text can't put it in this universe.
    """
    if cell._input is None:
        return False
    pattern = re.compile(
        rf"(?<![\w:,])u[\s&]*=?[\s&]*[+-]?0*{abs(number)}(?!\w)",
        re.IGNORECASE,
    )
    return pattern.search("\n".join(cell._input.input_lines)) is not None


class Universe(Numbered_MCNP_Object):
    """Class to represent an MCNP universe, but not handle the input
    directly.

    .. versionchanged:: 1.6.0

        Added ``jit_parse`` parameter

    MCNP Manual references
    ----------------------

    .. mcnp-manuals::

       :632sub: 5.5.5.1
       :631sub: 5.5.5.1
       :63sub: 5.5.5.1
       :62: 82
       :4c: 280
       :4b: 250

    Parameters
    ----------
    number : ty.NonNegativeInt
        The number for the universe, must be ≥ 0
    jit_parse : bool
        Parse the object just-in-time, when the information is actually needed, if True.
    """

    _POINTER_ATTRS = set()

    @staticmethod
    def _parent_collections():
        return (("cells", "universe", False), ("tallies", "groups", True))

    @args_checked
    def __init__(self, number: ty.NonNegativeInt, *, jit_parse: bool = False):
        super().__init__(Input(["U"], BlockType.DATA), number)
        self._number = self._generate_default_node(int, number)

    def full_parse(self):
        pass

    # dummy abstract methods
    @staticmethod
    def _parser():
        class Parser:
            @staticmethod
            def parse(token_gen, input):
                return syntax_node.SyntaxNode("fake universe", {})

        return Parser

    def _init_blank(self):
        self._number = self._generate_default_node(int, -1)

    def _parse_tree(self):
        pass

    def _generate_default_tree(self, **kwargs):
        pass

    @property
    def cells(self) -> Generator[montepy.Cell, None, None]:
        """A generator of the cell objects in this universe.

        .. versionchanged:: 1.6.0
            Finds unparsed cells put in this universe by a data-block ``U``
            input, and parses only the unparsed cells whose ``U`` parameter
            may name this universe.

        Returns
        -------
        Generator[montepy.Cell, None, None]
            a generator returning every cell in this universe.
        """
        if not self._problem:
            return
        for cell in self._problem.cells:
            if hasattr(cell, "_not_parsed"):
                # Set from a data-block U input without parsing the cell.
                universe = getattr(cell._universe, "_universe", None)
                if universe is not None:
                    if universe == self:
                        yield cell
                    continue
                # A cell without a U parameter is in universe 0.
                if self.number != 0 and not _cell_text_may_set_universe(
                    cell, self.number
                ):
                    continue
            if cell.universe == self:
                yield cell

    @property
    def filled_cells(self) -> Generator[montepy.Cell, None, None]:
        """A generator of the cells that use this universe.

        Returns
        -------
        Generator[Cell, None, None]
            an iterator of the Cell objects which use this universe as their fill.
        """
        if not self._problem:
            yield from []
            return

        for cell in self._possible_referrers(self._problem.cells):
            if cell.fill:
                if cell.fill.universes is not None:
                    if np.any(cell.fill.universes.flatten() == self):
                        yield cell
                elif cell.fill.universe == self:
                    yield cell

    @args_checked
    def claim(self, cells: montepy.Cell | ty.Iterable[montepy.Cell]):
        """Take the given cells and move them into this universe, and out of their original universe.

        Can be given a single Cell, a list of cells, or a Cells object.

        Parameters
        ----------
        cells : Cell, list, or Cells
            the cell(s) to be claimed

        Raises
        ------
        TypeError
            if bad parameter is given.
        """
        if isinstance(cells, montepy.Cell):
            cells = Cells([cells])

        for cell in cells:
            cell.universe = self

    @args_checked
    def soft_claim(self, cells: montepy.Cell | ty.Iterable[montepy.Cell]):
        if isinstance(cells, montepy.Cell):
            cells = Cells([cells])

        for cell in cells:
            # only claim if user hasn't given it a more interesting universe
            # avoids recursion from creating JIT universes
            if cell._universe._universe is None or cell._universe._universe.number == 0:
                cell.universe = self

    def grab_cells_from_jit_parse(self):
        if not self._problem:
            return
        cells_to_claim = []
        for cell in self._problem.cells:
            if not hasattr(cell, "_not_parsed"):
                if cell._universe.old_number == self.number:
                    cells_to_claim.append(cell)
            else:
                uni_inp = cell._universe
                if (
                    hasattr(uni_inp, "_parked_value")
                    and uni_inp._parked_value.value == self.number
                ):
                    cells_to_claim.append(cell)
                elif _cell_text_may_set_universe(cell, self.number):
                    cell.full_parse()
                    # Use cell._universe after full_parse (not uni_inp, which is the
                    # old blank JIT proxy with no key/value info and old_number=0).
                    if cell._universe.old_number == self.number:
                        cells_to_claim.append(cell)
        self.soft_claim(cells_to_claim)

    @property
    def old_number(self) -> int:
        """Original universe number from the input file.

        .. versionchanged:: 1.6.0
            Returns the number, as documented, instead of its ``ValueNode``.

        Returns
        -------
        int
        """
        return self._number.value

    def _update_values(self):
        pass

    def __eq__(self, other):
        if not isinstance(other, type(self)):
            return False
        return self.number == other.number
