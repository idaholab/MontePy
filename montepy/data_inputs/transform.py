# Copyright 2024-2026, Battelle Energy Alliance, LLC All Rights Reserved.
from __future__ import annotations
import copy
import numpy as np
import numpy.typing as npt
import re

import montepy
from montepy.input_parser import syntax_node
from montepy.utilities import *
from montepy import mcnp_object
from montepy.data_inputs import data_input
from montepy.exceptions import *
from montepy.numbered_mcnp_object import Numbered_MCNP_Object, InitInput
import montepy.types as ty
from montepy.utilities import *


class Transform(data_input.DataInputAbstract, Numbered_MCNP_Object):
    """Input to represent a transform input (TR).

    MCNP Manual references
    ----------------------

    .. mcnp-manuals::

       :632: 5.5.3
       :631: 5.5.3
       :63: 5.5.3
       :62: 77
       :4c: 284
       :4b: 254
       :3a: 205

    .. versionchanged:: 1.0.0

        Added number parameter

    Parameters
    ----------
    input : Input | str
        The Input object representing the input
    number : int
        The number to set for this object.
    jit_parse : bool
        Parse the object just-in-time, when the information is actually needed, if True.
    """

    _POINTER_ATTRS = set()

    @staticmethod
    def _parent_collections():
        return (
            ("surfaces", "transform", False),
            ("cells", ("fill", "transform"), False),
        )

    @beartype
    def __init__(
        self,
        input: InitInput | None = None,
        pass_through: bool = False,
        number: ty.PositiveInt | None = None,
        *,
        jit_parse: bool = True,
    ):
        self._pass_through = pass_through
        self._old_number = self._generate_default_node(int, -1)
        data_input.DataInputAbstract.__init__(self, input, jit_parse=jit_parse)
        self._load_init_num(number)

    def _init_blank(self):
        self._displacement_vector = np.array([])
        self._rotation_matrix = np.array([])
        self._is_in_degrees = False
        self._is_main_to_aux = True

    def _generate_default_tree(self):
        super()._generate_default_tree()
        list_node = syntax_node.ListNode("transform list")
        for _ in range(3):
            list_node.append(self._generate_default_node(float, "0"))
        self._tree.nodes["data"] = list_node

    def _parse_tree(self):
        super()._parse_tree()
        self._number = self._input_number
        self._old_number = copy.deepcopy(self._number)
        words = self._tree["data"]
        i = 0
        if len(words) < 3:
            raise MalformedInputError(input, f"Not enough entries were provided")
        modifier = self._modifier
        if modifier and "*" in modifier.value:
            self._is_in_degrees = True
        else:
            self._is_in_degrees = False

        # parse displacement
        values = []
        for j, word in enumerate(words):
            values.append(word.value)
            i += 1
            if j >= 2:
                break
        self._displacement_vector = np.array(values)

        # parse rotation
        values = []
        for j, word in enumerate(words.nodes[i:]):
            values.append(word.value)
            i += 1
            if j >= 8:
                break
        self._rotation_matrix = np.array(values)

        self._is_main_to_aux = True
        if len(values) == 9:
            try:
                word = words[i]
                word.is_negatable_identifier = True
                if word.value != 1:
                    raise MalformedInputError(
                        input, f"{word} can't be parsed as 1 or -1"
                    )
                # negative means not main_to_aux
                self._is_main_to_aux = not word.is_negative
            # if no more words remain don't worry
            except IndexError:
                pass

    @staticmethod
    def _class_prefix():
        return "tr"

    @staticmethod
    def _has_number():
        return True

    @staticmethod
    def _has_classifier():
        return 0

    @property
    @needs_full_ast
    def hidden_transform(self) -> bool:
        """Whether or not this transform is "hidden" i.e., has no number.

        If True this transform was created from a fill card, and has no number.

        Returns
        -------
        bool
        """
        return self._pass_through

    @make_prop_pointer("_is_in_degrees", bool)
    @needs_full_ast
    def is_in_degrees(self) -> bool:
        """The rotation matrix is in degrees and not in cosines

        Returns
        -------
        bool
        """
        pass

    @make_prop_val_node("_old_number")
    @needs_full_ast
    def old_number(self) -> int:
        """The transform number used in the original file

        Returns
        -------
        int
        """
        pass

    @property
    @needs_full_ast
    def displacement_vector(self) -> npt.NDArray[np.floating]:
        """The transform displacement vector

        Returns
        -------
        numpy.ndarray[float]
        """
        return self._displacement_vector

    @displacement_vector.setter
    @needs_full_cst
    @beartype
    def displacement_vector(
        self, vector: npt.NDArray[np.integer] | npt.NDArray[np.floating]
    ):
        if len(vector) != 3:
            raise ValueError("displacement_vector must have three components")
        self._displacement_vector = vector

    @property
    @needs_full_ast
    def rotation_matrix(self) -> npt.NDArray[np.floating]:
        """The rotation matrix

        Returns
        -------
        np.ndarray[float]
        """
        return self._rotation_matrix

    @rotation_matrix.setter
    @needs_full_cst
    @beartype
    def rotation_matrix(
        self, matrix: npt.NDArray[np.integer] | npt.NDArray[np.floating]
    ):
        if len(matrix) < 5 or len(matrix) > 9:
            raise ValueError("rotation_matrix must have between 5 and 9 components.")
        self._rotation_matrix = matrix

    @make_prop_pointer("_is_main_to_aux", bool)
    @needs_full_ast
    def is_main_to_aux(self) -> bool:
        """Whether or not the displacement vector points from the main origin to auxilary
        origin, or vice versa.

        Returns
        -------
        bool
        """
        pass

    def _update_values(self):
        # update in degrees
        if self._classifier.modifier is None:
            self._classifier.modifier = self._generate_default_node(
                str, "", padding=None
            )
        # avoid parsing mid-update
        if self._is_in_degrees:
            self._classifier.modifier.value = "*"
        else:
            self._classifier.modifier.value = ""
        # update displacement vector
        new_values = []
        list_iter = iter(self.data)
        length = len(self.data)
        for value, node in zip(self.displacement_vector, list_iter):
            node.value = value
            new_values.append(node)
        # update the rotation matrix
        # test if the rotation matrix has info, or was specified or main_to_aux is needed
        needs_rotation = (
            np.any(self.rotation_matrix)
            or len(self.data) >= 8
            or not self.is_main_to_aux
        )
        if needs_rotation:
            flat_pack = self.rotation_matrix
            i = -1
            for i, (value, node) in enumerate(zip(flat_pack, list_iter)):
                node.value = value
                new_values.append(node)
            if i < len(flat_pack) - 1:
                for value in flat_pack[i + 1 :]:
                    node = self._generate_default_node(float, value)
                    self.data.append(node)
                    new_values.append(node)
            # if main to aux specified or is needed
            if len(self.data) == 13 or not self.is_main_to_aux:
                if len(self.data) == 13:
                    node = self.data[-1]
                else:
                    node = self._generate_default_node(int, 1)
                    node.is_negatable_identifier = True
                    self.data.append(node)
                node.is_negative = not self.is_main_to_aux
                new_values.append(node)
        # Trigger shortcut recompression
        self.data.update_with_new_values(new_values)

    def validate(self):
        if self.number <= 0:
            raise IllegalState(f"Transform: {self.number} does not have a valid number")

        if self.displacement_vector is None or len(self.displacement_vector) != 3:
            raise IllegalState(
                f"Transform: {self.number} does not have a valid displacement Vector"
            )

    @needs_full_ast
    @beartype
    def equivalent(self, other: Transform, tolerance: ty.PositiveReal):
        """Determines if this is effectively equivalent to another transformation

        Parameters
        ----------
        other : Transform
            The transform to compare self again.
        tolerance : float
            the allowable difference in any attribute to still be
            considered equivalent.

        Returns
        -------
        bool
            True iff all transform elements in both are within the
            tolerance of each other.
        """

        if self.is_in_degrees != other.is_in_degrees:
            return False

        if self.is_main_to_aux != other.is_main_to_aux:
            return False

        for i, component in enumerate(self.displacement_vector):
            if abs(component - other.displacement_vector[i]) >= tolerance:
                return False

        if len(self.rotation_matrix) > 0:
            if len(other.rotation_matrix) == 0:
                return False
            for i, component in enumerate(self.rotation_matrix):
                if abs(component - other.rotation_matrix[i]) >= tolerance:
                    return False
        return True
