# Copyright 2024-2025, Battelle Energy Alliance, LLC All Rights Reserved.
from __future__ import annotations
import numbers
import warnings

import montepy
from montepy.exceptions import *
from montepy.numbered_object_collection import NumberedObjectCollection
from montepy.utilities import *
import montepy.types as ty
from typing import TYPE_CHECKING

# circular imports: montepy/__init__.py binds these names at runtime for beartype
if TYPE_CHECKING:
    from montepy.cell import Cell
    from montepy.mcnp_problem import MCNP_Problem


class Cells(NumberedObjectCollection):
    """A collections of multiple :class:`montepy.Cell` objects.

    This collection can be sliced to get a subset of the cells.
    Slicing is done based on the cell numbers, not their order in the input.
    For example, ``problem.cells[1:3]`` will return a new `Cells` collection
    containing cells with numbers from 1 to 3, inclusive.

    See also
    --------
    :class:`~montepy.numbered_object_collection.NumberedObjectCollection`


    Notes
    -----

    For examples see the ``NumberedObjectCollection`` :ref:`collect ex`.

    Parameters
    ----------
    cells : list
        the list of cells to start with if needed
    problem : MCNP_Problem
        the problem to link this collection to.
    """

    @beartype
    def __init__(
        self,
        cells: ty.Annotated[ty.Iterable[Cell], ty.every(Cell)] | None = None,
        problem: MCNP_Problem | None = None,
        jit_parse: bool = True,
    ):
        self.__blank_modifiers = set()
        self.__loaded_inputs = set()
        super().__init__(montepy.Cell, cells, problem)
        self.__setup_blank_cell_modifiers(problem, jit_parse=jit_parse)

    def __setup_blank_cell_modifiers(
        self, problem=None, check_input=False, jit_parse: bool = True
    ):
        inputs_to_always_update = {"_universe", "_fill"}
        inputs_to_property = montepy.Cell._INPUTS_TO_PROPERTY
        for card_class, (attr, _) in inputs_to_property.items():
            try:
                if not hasattr(self, attr):
                    card = card_class()
                    self.__blank_modifiers.add(attr)
                    setattr(self, attr, card)
                else:
                    card = getattr(self, attr)
                if problem is not None:
                    card.link_to_problem(problem)
                    if not jit_parse and (
                        attr not in self.__blank_modifiers
                        or attr in inputs_to_always_update
                    ):
                        card.push_to_cells()
                        card._clear_data()
            except MalformedInputError as e:
                if check_input:
                    warnings.warn(f"{type(e).__name__}: {e.message}", stacklevel=3)
                    continue
                else:
                    raise e

    @beartype
    def set_equal_importance(
        self,
        importance: ty.PositiveReal,
        vacuum_cells: ty.Annotated[
            ty.Iterable[Cell | ty.PositiveInt], ty.every(Cell | ty.PositiveInt)
        ] = tuple(),
    ):
        """Sets all cells except the vacuum cells to the same importance using :func:`montepy.data_inputs.importance.Importance.all`.

        The "vacuum" cells are those on the outside of a vacuum boundary condition, i.e., the "graveyard".
        That is to say, their importance will be set to 0.0. You can specify cell numbers or cell objects.

        Parameters
        ----------
        importance : float
            the importance to apply to all cells
        vacuum_cells : list
            the list of cells or cell numbers with 0 importance
        """
        cells_buff = []
        for cell in vacuum_cells:
            if isinstance(cell, ty.Integral):
                cells_buff.append(self[cell])
            else:
                cells_buff.append(cell)
        vacuum_cells = cells_buff
        for cell in self:
            if cell not in vacuum_cells:
                cell.importance.all = importance
        for cell in vacuum_cells:
            cell.importance.all = 0.0

    @property
    def allow_mcnp_volume_calc(self):
        """Whether or not MCNP is allowed to automatically calculate cell volumes.

        Returns
        -------
        bool
            true if MCNP will attempt to calculate cell volumes
        """
        return self._volume.is_mcnp_calculated

    @allow_mcnp_volume_calc.setter
    @beartype
    def allow_mcnp_volume_calc(self, value: bool):
        self._volume.is_mcnp_calculated = value

    @beartype
    def link_to_problem(
        self, problem: MCNP_Problem | None = None, *, deepcopy: bool = False
    ):
        """Links the input to the parent problem for this input.

        This is done so that inputs can find links to other objects.

        Parameters
        ----------
        problem : MCNP_Problem
            The problem to link this input to.
        deepcopy : bool
            If this is occuring during a problem level deepcopy
        """
        super().link_to_problem(problem, deepcopy=deepcopy)
        inputs_to_property = montepy.Cell._INPUTS_TO_PROPERTY
        for attr, _ in inputs_to_property.values():
            getattr(self, attr).link_to_problem(problem, deepcopy=deepcopy)

    def grab_input(self, input: MCNP_Object, problem, check_input: bool = False):
        """
        Grab a data block CellModifier input and link it to this problem.
        """

        def handle_error(e):
            if check_input:
                warnings.warn(f"{type(e).__name__}: {e.message}", stacklevel=3)
            else:
                raise e

        inputs_to_property = montepy.Cell._INPUTS_TO_PROPERTY
        inputs_to_always_update = {"_universe", "_fill"}
        if type(input) in inputs_to_property:
            input_class = type(input)
            attr, cant_repeat = inputs_to_property[input_class]
            # start fresh for loading cell modifiers
            if getattr(self, attr)._input is None:
                delattr(self, attr)
            if cant_repeat and input_class in self.__loaded_inputs:
                try:
                    raise MalformedInputError(
                        input,
                        f"The input: {type(input)} is only allowed once in a problem",
                    )
                except MalformedInputError as e:
                    handle_error(e)
            if not hasattr(self, attr):
                setattr(self, attr, input)
                problem.print_in_data_block[input._class_prefix()] = True
            else:
                try:
                    getattr(self, attr).merge(input)
                    self._problem.data_inputs.remove(input)
                except MalformedInputError as e:
                    handle_error(e)
            self.__loaded_inputs.add(type(input))

    def finalize_init(self, jit_parse: bool = False):
        """
        Finish up grabbing CellModifier inputs and finalize all linked objects.
        """
        for input_class, (attr, _) in montepy.Cell._INPUTS_TO_PROPERTY.items():
            if input_class not in self.__loaded_inputs:
                self._problem.print_in_data_block[input_class._class_prefix()] = False
            else:
                modifier = getattr(self, attr, None)
                if (
                    modifier is not None
                    and not modifier.in_cell_block
                    and modifier._input is not None
                ):
                    if jit_parse:
                        modifier._check_redundant_definitions()
                    else:
                        modifier.push_to_cells()
        # Rebuild _print_data in stable order: inputs found in the data block first,
        # then cell-block inputs, both groups in _INPUTS_TO_PROPERTY order.
        ctrl = self._problem.print_in_data_block
        prefixes = [cls._class_prefix() for cls in montepy.Cell._INPUTS_TO_PROPERTY]
        in_data_block = [k for k in prefixes if ctrl._print_data.get(k, False)]
        in_cell_block = [k for k in prefixes if not ctrl._print_data.get(k, True)]
        ordered = {k: True for k in in_data_block}
        ordered.update({k: False for k in in_cell_block})
        ctrl._print_data.clear()
        ctrl._print_data.update(ordered)

    def _run_children_format_for_mcnp(self, data_inputs, mcnp_version):
        ret = []
        for attr, _ in montepy.Cell._INPUTS_TO_PROPERTY.values():
            if getattr(self, attr) not in data_inputs:
                if buf := getattr(self, attr).format_for_mcnp_input(mcnp_version):
                    ret += buf
        return ret

    @beartype
    def clone(
        self,
        clone_material: bool = False,
        clone_region: bool = False,
        starting_number: ty.PositiveInt | None = None,
        step: ty.PositiveInt | None = None,
    ):
        """Create a new instance of this collection, with all new independent
        objects with new numbers.

        This relies mostly on ``copy.deepcopy``.

        Notes
        -----
        If starting_number, or step are not specified :func:`starting_number`,
        and :func:`step` are used as default values.


        .. versionadded:: 0.5.0

        .. versionchanged:: 1.0.0

            Added ``clone_material`` and ``clone_region``.

        Parameters
        ----------
        clone_material : bool
            Whether to create a new clone of the materials for the
            cells.
        clone_region : bool
            Whether to clone the underlying objects (Surfaces, Cells) of
            these cells' region.
        starting_number : int
            The starting number to request for a new object numbers.
        step : int
            the step size to use to find a new valid number.

        Returns
        -------
        type(self)
            a cloned copy of this object.
        """
        if starting_number is None:
            starting_number = self.starting_number
        if step is None:
            step = self.step
        objs = []
        for obj in list(self):
            new_obj = obj.clone(
                clone_material, clone_region, starting_number, step, add_collect=False
            )
            starting_number = new_obj.number
            objs.append(new_obj)
            starting_number = new_obj.number + step
        return type(self)(objs)
