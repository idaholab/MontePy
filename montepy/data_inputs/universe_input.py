# Copyright 2024, Battelle Energy Alliance, LLC All Rights Reserved.
import itertools

import montepy
from montepy.utilities import *
from montepy.data_inputs.cell_modifier import (
    CellModifierInput,
    InitInput,
    cell_mod_prop,
)
from montepy.exceptions import *
from montepy.constants import DEFAULT_VERSION
from montepy.input_parser.mcnp_input import Jump
from montepy.input_parser import syntax_node
from montepy.mcnp_object import MCNP_Object
from montepy.universe import Universe, _cell_text_may_set_universe
import montepy.types as ty
from montepy.utilities import *


class UniverseInput(CellModifierInput):
    """Object to actually handle the ``U`` input in cells
    and data blocks.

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
    input : Input | str
        the Input object representing this data input
    in_cell_block : bool
        if this card came from the cell block of an input file.
    key : str
        the key from the key-value pair in a cell
    value : SyntaxNode
        the value syntax tree from the key-value pair in a cell
    jit_parse : bool
        Parse the object just-in-time, when the information is actually needed, if True.
    """

    _KEYS_TO_PRESERVE = {"_universe", "_not_truncated"}

    def _init_blank(self):
        self._universe = None
        self._old_numbers = []
        self._old_number = self._generate_default_node(int, Jump())
        self._not_truncated = False

    def _parse_cell_tree(self):
        if self._in_key:
            val = self._tree["data"][0]
            val.is_negatable_identifier = True
            self._not_truncated = val.is_negative
            self._old_number = val

    def _parse_data_tree(self):
        self._universes = []
        for node in self.data:
            try:
                node.is_negatable_identifier = True
                self._old_numbers.append(node)
            except ValueError:
                raise MalformedInputError(
                    input,
                    f"Cell universes must be an integer ≥ 0. {node} was given",
                )

    def _generate_default_cell_tree(self):
        list_node = syntax_node.ListNode("number sequence")
        list_node.append(self._generate_default_node(int, Jump()))
        classifier = syntax_node.ClassifierNode()
        classifier.prefix = self._generate_default_node(
            str, self._class_prefix().upper(), None
        )
        self._tree = syntax_node.SyntaxNode(
            "universe",
            {
                "classifier": classifier,
                "param_seperator": self._generate_default_node(str, "=", None),
                "data": list_node,
            },
        )

    @needs_full_ast
    def _find_and_populate_universe(self, number) -> Universe:
        if self.in_cell_block:
            raise IllegalState(f"This should only be called for data block instances.")
        if not self._problem:
            return
        found = number == 0
        if found:
            pass
        elif len(self.data) > 1 or (
            len(self.data) == 1 and self.data[0].value is not None
        ):
            for datum in self.data:
                if datum.value == number:
                    found = True
                    break
        else:
            for cell in self._problem.cells:
                u_inp = cell._universe
                # fully parsed
                if not hasattr(u_inp, "_not_parsed"):
                    if u_inp.old_number == number:
                        found = True
                        break
                else:
                    if _cell_text_may_set_universe(cell, number):
                        cell.full_parse()
                        if cell._universe.old_number == number:
                            found = True
                            break
        # universe exists
        if found:
            # Accessing self.data above (via @needs_full_ast) may have triggered
            # full_parse() -> push_to_cells(), which already created and registered
            # this universe.  Return the existing object to avoid a NumberConflictError.
            existing = self._problem.universes.get(number)
            if existing is not None:
                return existing
            uni = montepy.Universe(number)
            uni.link_to_problem(self._problem)
            uni.grab_cells_from_jit_parse()
            return uni

    @staticmethod
    def _class_prefix():
        return "u"

    @staticmethod
    def _has_number():
        return False

    @staticmethod
    def _has_classifier():
        return 0

    @make_prop_val_node("_old_number")
    def old_number(self):
        if self._old_number.value is None:
            return 0

    @property
    @needs_full_ast
    def old_numbers(self):
        ret = []
        for value in self._old_numbers:
            if isinstance(value, syntax_node.ValueNode):
                ret.append(value.value)
            else:
                ret.append(value)
        return ret

    @property
    def has_information(self) -> bool:
        if self.in_cell_block:
            return self.universe is not None and self.universe.number != 0

    @cell_mod_prop("_universe")
    @prop_pointer_from_problem("_universe", "old_number", "universes", Universe)
    def universe(self) -> Universe:
        if self.in_cell_block:
            return self._universe

    @property
    @needs_full_ast
    def not_truncated(self) -> bool:
        """Indicates if this cell has been marked as not being truncated for optimization.

        See Note 1 from section 3.3.1.5.1 of the user manual (LA-UR-17-29981).

            Note 1. A problem will run faster by preceding the U card entry with a minus sign for any
            cell that is not truncated by the boundary of any higher-level cell. (The minus sign indicates
            that calculating distances to boundary in higher-level cells can be omitted.) Use this
            capability with EXTREME CAUTION; MCNP6 cannot detect errors in this feature because
            the logic that enables detection is omitted by the presence of the negative universe. Extremely
            wrong answers can be quietly calculated. Plot several views of the geometry or run with the
            VOID card to check for errors.

            -- LA-UR-17-29981.

        Returns
        -------
        bool
            True if this cell has been marked as not being truncated by
            the parent filled cell.
        """
        return self._not_truncated

    @not_truncated.setter
    @needs_full_cst
    @args_checked
    def not_truncated(self, value: bool):
        self._not_truncated = value

    @property
    @needs_full_ast
    def _tree_value(self):
        val = self._old_number
        val.is_negatable_identifier = True
        # Resolve the universe number before mutating val.value.
        # val.value = 0 would corrupt _old_number, making old_number return 0,
        # which causes @prop_pointer_from_problem to look up Universe(0) instead
        # of the correct universe.
        uni = self.universe
        val.value = uni.number if uni is not None else 0
        val.is_negative = self.not_truncated
        return val

    def _collect_new_values(self):
        ret = []
        for cell in self._problem.cells:
            # force value update here with _tree_value
            node = cell._universe._tree_value
            if node.value == 0 and node._og_value is None:
                # access ValueNode directly to avoid override with _tree_value
                cell._universe._old_number._value = None
            ret.append(cell._universe._old_number)
        return ret

    def _update_values(self):
        if self.in_cell_block:
            self._update_cell_values()
        else:
            new_vals = self._collect_new_values()
            # reason for override; trailing jumps can't be dropped
            self.data.update_with_new_values(new_vals, explicit_jumps=True)

    def merge(self, other):
        raise MalformedInputError(
            other._input, "Cannot have two universe inputs for the problem"
        )

    @needs_full_ast
    def push_to_cells(self):
        if not self._problem:
            return
        if not self.in_cell_block:
            cells = self._problem.cells
            has_data = len(self._old_numbers) > 1 or (
                len(self._old_numbers) == 1 and self._old_numbers[0].value is not None
            )
            if has_data:
                self._check_redundant_definitions()
            universes = self._problem.universes
            for cell, uni_number in itertools.zip_longest(
                cells, self._old_numbers, fillvalue=None
            ):
                is_jump = (
                    uni_number is None
                    or isinstance(uni_number, Jump)
                    or (
                        isinstance(uni_number, syntax_node.ValueNode)
                        and uni_number.value is None
                    )
                )
                if has_data and not is_jump:
                    cell._universe._accept_from_data(uni_number)
                    if uni_number.is_negative:
                        cell._universe._not_truncated = True
                    # Use the data-block number directly for universe lookup
                    uni_num = abs(uni_number.value)
                else:
                    # Jump or no data: skip JIT cells (identified by _not_parsed on the
                    # cell itself, not the blank modifier which always has _not_parsed).
                    if cell is None or hasattr(cell, "_not_parsed"):
                        continue
                    # Don't overwrite a universe the user has explicitly assigned
                    if cell._universe._universe is not None:
                        continue
                    uni_num = cell.old_universe_number
                if uni_num not in universes.numbers:
                    universe = Universe(uni_num)
                    universe.link_to_problem(self._problem)
                    universes.append(universe)
                else:
                    universe = universes[uni_num]
                cell._universe._universe = universe

    def _accept_and_update(self, value):
        self._old_number = value
        self._not_truncated = value.is_negative

    def _clear_data(self):
        del self._old_numbers

    def _update_cell_values(self):
        if self.universe is not None:
            self._tree["data"][0].is_negatable_identifier = True
            self._tree["data"][0].value = self.universe.number
            self._tree["data"][0].is_negative = self.not_truncated
