# Copyright 2024-2026, Battelle Energy Alliance, LLC All Rights Reserved.
from __future__ import annotations
import copy
import warnings
import weakref

import montepy
from montepy.data_inputs.data_input import DataInputAbstract
from montepy.data_inputs.material import Material

# Reactions have their own module; they are imported here so that they can
# still be imported from this one.
from montepy.data_inputs.reaction import (
    Reaction,
    ReactionExpression,
    ReactionOperation,
    SpecialReaction,
)
from montepy.data_inputs.tally_modifier import TallyModifier
from montepy.data_inputs.tally_multiplier_type import SpecialMultiplier
from montepy.exceptions import *
from montepy.data_inputs import _tally_tree
from montepy.input_parser import syntax_node, tally_parser
from montepy.input_parser.shortcuts import Shortcuts
from montepy.mcnp_object import MCNP_Object
from montepy.numbered_mcnp_object import Numbered_MCNP_Object
import montepy.types as ty
from montepy.utilities import *


class _MaterialPointer:
    """The material link shared by the FM sets that name a material.

    This is a base class of :class:`MultiplierSet` and
    :class:`AttenuatorLayer`, the two parts of an FM input that name a
    material, so that they share one implementation of the link. It is never
    made on its own.

    Like :attr:`montepy.Cell.material`, the material number read from the
    input is kept as :attr:`old_mat_number`, and :attr:`material` looks up
    the :class:`~montepy.Material` from the problem the first time it's
    needed. The MCNP text is written with the material's current number, so
    it follows a renumbering.

    The material is looked up in the problem of the :class:`TallyMultiplier`
    that holds the set, which it keeps a weakref to, like a cell's collection.
    """

    __slots__ = ("_material", "_old_mat_number", "_multiplier_ref")

    def _init_material(self, material: Material | None):
        """Set the material of a new object.

        An object read from an input has no material yet: only
        :attr:`old_mat_number` is set, by the parser.

        Parameters
        ----------
        material : Material | None
            The material, if any.
        """
        self._material = material
        self._old_mat_number = None if material is None else material.number
        self._multiplier_ref = None

    @property
    def old_mat_number(self) -> int | None:
        """The material number read from the input.

        .. versionadded:: 1.6.0

        Returns
        -------
        int | None
        """
        return self._old_mat_number

    @property
    def number(self) -> int | None:
        """The number of the :class:`TallyMultiplier` (``FM`` input) this is in.

        ``None`` if it isn't in one.

        .. versionadded:: 1.6.0

        Returns
        -------
        int | None
        """
        multiplier = self._multiplier
        return None if multiplier is None else multiplier.number

    @property
    def _multiplier(self) -> TallyMultiplier | None:
        """The :class:`TallyMultiplier` this is in, if any."""
        if self._multiplier_ref is not None:
            return self._multiplier_ref()
        return None

    def _link_to_multiplier(self, multiplier: TallyMultiplier | None):
        """Links this to the ``FM`` input that holds it via a weakref."""
        self._multiplier_ref = None if multiplier is None else weakref.ref(multiplier)

    @property
    def _problem(self) -> montepy.MCNP_Problem | None:
        multiplier = self._multiplier
        return None if multiplier is None else multiplier._problem

    def _set_material(self, material):
        """Validator for the ``material`` setter: keep the number in step."""
        self._old_mat_number = None if material is None else material.number

    def _material_number(self) -> int | None:
        """The material's current number, or the one read if it isn't linked.

        This doesn't look the material up, so it can't raise; for ``str``,
        ``repr``, and ``==``.
        """
        if self._material is not None:
            return self._material.number
        # m = 0 (FMESH tallies only) means no material, the same as None.
        return self._old_mat_number or None

    def _material_number_for_output(self) -> int | None:
        """The number to write: from the linked material, looking it up if needed.

        Raises
        ------
        BrokenObjectLinkError
            If the problem has no material with this number.
        """
        if self._problem is not None and self._old_mat_number:
            material = self.material
            if material is not None:
                return material.number
        return self._material_number()

    def __getstate__(self):
        # A weakref can't be pickled; the TallyMultiplier links it again.
        state = {}
        for cls in type(self).__mro__:
            for name in getattr(cls, "__slots__", ()):
                if name != "_multiplier_ref" and hasattr(self, name):
                    state[name] = getattr(self, name)
        return state

    def __setstate__(self, state):
        self._multiplier_ref = None
        for name, value in state.items():
            setattr(self, name, value)


class _MultiplierItem:
    """The syntax tree handling shared by the sets and bin sets of an FM input.

    Each one holds a :class:`~montepy.input_parser.syntax_node.ListNode` with
    its MCNP text. One read from an input holds the nodes from the input's
    syntax tree, so comments and spacing are kept. If it was written in
    parentheses, it holds the parser's ``"tally group"`` node, parentheses
    included. One made from scratch makes its nodes once, when it is made.
    """

    __slots__ = ()

    @property
    def node(self) -> syntax_node.ListNode:
        """The syntax node with the MCNP text of this.

        .. versionadded:: 1.6.0

        Returns
        -------
        ListNode
        """
        return self._node

    def _update_material_nodes(self):
        """Write the current material numbers into the syntax nodes."""
        pass

    def _link_to_multiplier(self, multiplier: TallyMultiplier | None):
        """Links the parts that name a material to the ``FM`` input that holds them."""
        pass

    @staticmethod
    def _is_group(node: syntax_node.SyntaxNodeBase) -> bool:
        """Whether ``node`` is a parenthesized group, from the parser or made here."""
        return isinstance(node, syntax_node.ListNode) and node.name == "tally group"

    @staticmethod
    def _items(node: syntax_node.ListNode) -> list[syntax_node.SyntaxNodeBase]:
        """The values and groups in ``node``, without padding or parentheses.

        Shortcuts, such as ``2r``, are expanded, as iterating a ``ListNode``
        does.
        """
        return [n for n in node if not isinstance(n, syntax_node.PaddingNode)]

    @classmethod
    def _last_value_node(cls, nodes) -> syntax_node.ValueNode | None:
        """The last :class:`ValueNode` written in ``nodes``, or ``None`` if they end in
        padding, such as a closing parenthesis."""
        for node in reversed(list(nodes)):
            if isinstance(node, syntax_node.ValueNode):
                return node
            if isinstance(node, syntax_node.PaddingNode):
                return None
            if isinstance(node, syntax_node.ListNode):
                children = node.nodes
            elif isinstance(node, syntax_node.SyntaxNode):
                children = node.nodes.values()
            else:
                return None
            if children:
                return cls._last_value_node(children)
        return None

    @classmethod
    def _make_group(cls, nodes: list) -> syntax_node.ListNode:
        """Put ``nodes`` in parentheses, as ``(a b)``.

        The space a new value is written with is dropped before ``)``, so it
        isn't written as ``(a b )``. Padding that holds anything else, such as
        a comment, is kept.
        """
        last = cls._last_value_node(nodes)
        if (
            last is not None
            and last.padding is not None
            and not last.padding.value.strip()
            and "\n" not in last.padding.value
        ):
            last.padding = None
        group = syntax_node.ListNode("tally group")
        group.append(syntax_node.PaddingNode("("))
        for node in nodes:
            group.append(node)
        group.append(syntax_node.PaddingNode(")"))
        return group

    @staticmethod
    def _space_groups(groups: list[syntax_node.ListNode]):
        """Put a space after each group but the last, so they aren't glued together.

        Only a closing parenthesis made here, ``)`` or ``) ``, is changed; one
        read from an input keeps its padding.
        """
        for i, group in enumerate(groups):
            close = group.nodes[-1]
            if isinstance(close, syntax_node.PaddingNode) and close.value in (
                ")",
                ") ",
            ):
                group.nodes[-1] = syntax_node.PaddingNode(
                    ")" if i == len(groups) - 1 else ") "
                )

    def _written_nodes(self, in_parentheses: bool) -> list[syntax_node.SyntaxNodeBase]:
        """The nodes to write this with, in or out of parentheses.

        Putting this in parentheses the first time makes a group node around
        its nodes, which it then keeps.

        Parameters
        ----------
        in_parentheses : bool
            Whether this is written in parentheses.

        Returns
        -------
        list[SyntaxNodeBase]
            The nodes, in order.
        """
        if in_parentheses:
            if not self._is_group(self._node):
                self._node = self._make_group(list(self._node.nodes))
            return [self._node]
        if self._is_group(self._node):
            return list(self._node.nodes[1:-1])
        return list(self._node.nodes)


class AttenuatorLayer(_MaterialPointer):
    """One layer of an FM attenuator set: ``m px``.

    The layer attenuates a tally by :math:`\\exp(-\\sigma_t p_x)`, where
    :math:`\\sigma_t` is the total cross section of the material, and
    :math:`p_x` is the density times the thickness of the layer.

    .. versionadded:: 1.6.0

    Examples
    --------

    .. doctest::

        >>> import montepy
        >>> from montepy import AttenuatorLayer
        >>> steel = montepy.Material(number=3)
        >>> layer = AttenuatorLayer(steel, 0.5, is_atom_density=False)
        >>> print(layer)
        σ(m3) * 0.5 (mass)

    MCNP Manual references
    ----------------------

    .. mcnp-manuals::

       :632: 5.9.7
       :631: 5.9.7
       :63: 5.9.7
       :62: 264

    Parameters
    ----------
    material : Material
        The material of the layer.
    area_density : ty.PositiveReal
        The density times the thickness of the layer: in atoms/barn if
        ``is_atom_density``, else in g/cm\\ :sup:`2`. MCNP writes a mass
        density as a negative ``px``; here the sign is in
        ``is_atom_density`` instead.
    is_atom_density : bool
        ``True`` if ``area_density`` is from an atom density, ``False`` if it
        is from a mass density.
    """

    __slots__ = ("_area_density", "_is_atom_density")

    @args_checked
    def __init__(
        self,
        material: Material,
        area_density: ty.PositiveReal,
        is_atom_density: bool = True,
    ):
        self._init_material(material)
        self._area_density = area_density
        self._is_atom_density = is_atom_density

    @classmethod
    def _parse_nodes(
        cls, material_node: syntax_node.ValueNode, density_node: syntax_node.ValueNode
    ) -> AttenuatorLayer:
        """Read a layer from its ``m`` and ``px`` nodes.

        Parameters
        ----------
        material_node : ValueNode
            The material number.
        density_node : ValueNode
            The density times thickness, negative for a mass density.

        Returns
        -------
        AttenuatorLayer
            The layer, with the material number as :attr:`old_mat_number`.
        """
        ret = cls.__new__(cls)
        ret._init_material(None)
        ret._old_mat_number = int(material_node.value)
        density = density_node.value
        ret._area_density = abs(density)
        ret._is_atom_density = density >= 0
        return ret

    @prop_pointer_from_problem(
        "_material",
        "old_mat_number",
        "materials",
        Material,
        validator=_MaterialPointer._set_material,
    )
    def material(self) -> Material:
        """The material of this layer.

        This is ``None`` if the layer was read from an input and isn't in a
        problem yet; see :attr:`old_mat_number`.

        Returns
        -------
        Material
        """
        pass

    @property
    def area_density(self) -> float:
        """The density times the thickness of this layer.

        This is always positive; see :attr:`is_atom_density`.

        Returns
        -------
        float
        """
        return self._area_density

    @property
    def is_atom_density(self) -> bool:
        """``True`` if :attr:`area_density` is from an atom density, ``False`` if from a mass density.

        Returns
        -------
        bool
        """
        return self._is_atom_density

    def _signed_density(self) -> float:
        """The density as MCNP writes it: negative for a mass density."""
        return self._area_density if self._is_atom_density else -self._area_density

    def __eq__(self, other):
        if not isinstance(other, AttenuatorLayer):
            return NotImplemented
        return (
            self._material_number() == other._material_number()
            and self._area_density == other._area_density
            and self._is_atom_density == other._is_atom_density
        )

    def __str__(self):
        kind = "atom" if self._is_atom_density else "mass"
        return f"σ(m{self._material_number()}) * {self._area_density} ({kind})"

    def __repr__(self):
        return f"AttenuatorLayer({self._material_number()}, {self._area_density}, is_atom_density={self._is_atom_density})"


class AttenuatorSet(_MultiplierItem):
    """An FM attenuator set: ``c -1 m1 px1 m2 px2 ...``.

    It multiplies a tally by
    :math:`c\\exp(-\\sigma_1 p_1 - \\sigma_2 p_2 - \\ldots)`, the line-of-sight
    attenuation of thin layers, one per :class:`AttenuatorLayer`. Add a layer
    with ``&``.

    .. versionadded:: 1.6.0

    Examples
    --------

    .. doctest::

        >>> import montepy
        >>> from montepy import AttenuatorLayer, AttenuatorSet
        >>> steel = montepy.Material(number=3)
        >>> lead = montepy.Material(number=4)
        >>> attenuator = AttenuatorSet(1.0, [AttenuatorLayer(steel, 0.05)])
        >>> attenuator = attenuator & AttenuatorLayer(lead, 0.1, is_atom_density=False)
        >>> print(attenuator)
        1.0 * exp(-σ(m3) * 0.05 (atom) - σ(m4) * 0.1 (mass))

    MCNP Manual references
    ----------------------

    .. mcnp-manuals::

       :632: 5.9.7
       :631: 5.9.7
       :63: 5.9.7
       :62: 264

    Parameters
    ----------
    constant : ty.Real
        The constant ``c`` the tally is multiplied by.
    layers : list[AttenuatorLayer]
        The layers, in order.
    """

    __slots__ = ("_constant", "_layers", "_layer_nodes", "_node")

    @args_checked
    def __init__(self, constant: ty.Real, layers: list[AttenuatorLayer]):
        self._constant = constant
        self._layers = list(layers)
        node = syntax_node.ListNode("attenuator set")
        node.append(MCNP_Object._generate_default_node(float, constant))
        node.append(MCNP_Object._generate_default_node(int, -1))
        # The set, not the layer, holds the nodes of a layer, so a layer can
        # be in more than one set.
        self._layer_nodes = []
        for layer in self._layers:
            nodes = (
                # A placeholder, so a longer number after a renumbering
                # isn't a line expansion.
                MCNP_Object._generate_default_node(
                    int, layer._material_number_for_output(), placeholder=True
                ),
                MCNP_Object._generate_default_node(float, layer._signed_density()),
            )
            self._layer_nodes.append(nodes)
            for n in nodes:
                node.append(n)
        self._node = node

    @classmethod
    @args_checked
    def parse_input_node(cls, node: syntax_node.ListNode) -> AttenuatorSet:
        """Read an attenuator set from its syntax node, and keep the node.

        .. versionadded:: 1.6.0

        Parameters
        ----------
        node : ListNode
            The node of the set, ``c -1 m1 px1 ...``, in parentheses or not.

        Returns
        -------
        AttenuatorSet
            The attenuator set.
        """
        items = cls._items(node)
        ret = cls.__new__(cls)
        ret._constant = items[0].value
        ret._layers = []
        ret._layer_nodes = []
        layer_items = items[2:]
        for i in range(0, len(layer_items) - 1, 2):
            nodes = (layer_items[i], layer_items[i + 1])
            ret._layers.append(AttenuatorLayer._parse_nodes(*nodes))
            ret._layer_nodes.append(nodes)
        ret._node = node
        return ret

    @property
    def constant(self) -> float:
        """The constant ``c`` the tally is multiplied by.

        Returns
        -------
        float
        """
        return self._constant

    @property
    def layers(self) -> list[AttenuatorLayer]:
        """The layers, in order.

        This is a copy; changing it doesn't change the set.

        Returns
        -------
        list[AttenuatorLayer]
        """
        return list(self._layers)

    def _update_material_nodes(self):
        for layer, (material_node, _) in zip(self._layers, self._layer_nodes):
            number = layer._material_number_for_output()
            if material_node.value != number:
                material_node.value = number

    def _link_to_multiplier(self, multiplier):
        for layer in self._layers:
            layer._link_to_multiplier(multiplier)

    @args_checked
    def __and__(self, other: AttenuatorLayer | AttenuatorSet) -> AttenuatorSet:
        """Add layers: ``attenuator & layer`` or ``attenuator & other_attenuator``.

        The constant of this set is kept.

        Examples
        --------

        .. doctest::

            >>> import montepy
            >>> from montepy import AttenuatorLayer, AttenuatorSet
            >>> steel = montepy.Material(number=3)
            >>> attenuator = AttenuatorSet(2.0, [AttenuatorLayer(steel, 0.05)])
            >>> len((attenuator & AttenuatorLayer(steel, 0.1)).layers)
            2

        Parameters
        ----------
        other : AttenuatorLayer | AttenuatorSet
            The layer, or the set whose layers are added.

        Returns
        -------
        AttenuatorSet
            A new set, with the layers of this set and then those of ``other``.

        Raises
        ------
        TypeError
            If ``other`` isn't a layer or an attenuator set.
        """
        if isinstance(other, AttenuatorLayer):
            new_layers = [other]
        else:
            new_layers = other.layers
        return AttenuatorSet(self._constant, self._layers + new_layers)

    def __eq__(self, other):
        if not isinstance(other, AttenuatorSet):
            return NotImplemented
        return self._constant == other._constant and self._layers == other._layers

    def __str__(self):
        exponent = " - ".join(str(layer) for layer in self._layers)
        return f"{self._constant} * exp(-{exponent})"

    def __repr__(self):
        return f"AttenuatorSet({self._constant}, {self._layers!r})"


class MultiplierSet(_MaterialPointer, _MultiplierItem):
    """An FM multiplier set: ``c m (reaction list 1) (reaction list 2) ...``.

    It multiplies a tally by the constant ``c`` and by the cross sections of
    the material ``m`` that a reaction list gives. MCNP makes one output bin
    for each reaction list. Usually you make one by joining a material and a
    reaction expression with ``&``.

    .. versionadded:: 1.6.0

    Examples
    --------

    .. doctest::

        >>> import montepy
        >>> from montepy import MultiplierSet, Reaction
        >>> iron = montepy.Material(number=26)
        >>> capture = 2.0 * (iron & Reaction.CAPTURE)
        >>> capture == MultiplierSet(2.0, iron, [Reaction.CAPTURE])
        True
        >>> capture.mcnp_str()
        '2.0 26 102'
        >>> two_bins = MultiplierSet(1.0, iron, [Reaction.CAPTURE, Reaction.N_ALPHA])
        >>> two_bins.mcnp_str()
        '1.0 26 (102) (107)'

    MCNP Manual references
    ----------------------

    .. mcnp-manuals::

       :632: 5.9.7
       :631: 5.9.7
       :63: 5.9.7
       :62: 264

    Parameters
    ----------
    constant : ty.Real
        The constant ``c``. If it is negative (type 4 tallies only), MCNP
        multiplies ``|c|`` by the atom density of the cell the tally is in.
    material : Material, optional
        The material. ``None`` is written as ``m = 0``, which MCNP only allows
        for FMESH tallies, where it means the material the particle is in.
    reactions : list[ReactionExpression]
        The reaction lists, one per output bin.
    """

    __slots__ = ("_constant", "_reactions", "_material_node", "_node")

    @args_checked
    def __init__(
        self,
        constant: ty.Real,
        material: Material | None,
        reactions: list[ReactionExpression],
    ):
        self._init_values(constant, material, None, reactions)

    def _init_values(
        self,
        constant: ty.Real,
        material: Material | None,
        old_mat_number: int | None,
        reactions: list[ReactionExpression],
    ):
        """Set the values of a set made from scratch, and make its nodes."""
        self._init_material(material)
        if material is None:
            self._old_mat_number = old_mat_number
        self._constant = constant
        self._reactions = list(reactions)
        node = syntax_node.ListNode("multiplier set")
        node.append(MCNP_Object._generate_default_node(float, constant))
        self._material_node = None
        number = self._material_number_for_output()
        if number is not None:
            self._material_node = MCNP_Object._generate_default_node(
                int, number, placeholder=True
            )
            node.append(self._material_node)
        if len(self._reactions) == 1:
            for n in self._reactions[0]._generate_nodes():
                node.append(n)
        else:
            groups = [self._make_group(r._generate_nodes()) for r in self._reactions]
            self._space_groups(groups)
            for group in groups:
                node.append(group)
        self._node = node

    @classmethod
    @args_checked
    def parse_input_node(cls, node: syntax_node.ListNode) -> MultiplierSet:
        """Read a multiplier set from its syntax node, and keep the node.

        .. versionadded:: 1.6.0

        Parameters
        ----------
        node : ListNode
            The node of the set, ``c m (reaction list 1) ...``, in parentheses
            or not.

        Returns
        -------
        MultiplierSet
            The multiplier set, with the material number as
            :attr:`old_mat_number`.
        """
        items = cls._items(node)
        ret = cls.__new__(cls)
        ret._init_material(None)
        ret._constant = items[0].value
        ret._material_node = None
        if len(items) > 1:
            ret._material_node = items[1]
            ret._old_mat_number = int(items[1].value)
        reaction_items = items[2:]
        groups = [n for n in reaction_items if cls._is_group(n)]
        if groups:
            ret._reactions = [
                ReactionExpression._parse_nodes(cls._items(g)) for g in groups
            ]
        elif reaction_items:
            ret._reactions = [ReactionExpression._parse_nodes(reaction_items)]
        else:
            ret._reactions = []
        ret._node = node
        return ret

    @property
    def constant(self) -> float:
        """The constant ``c`` the tally is multiplied by.

        Returns
        -------
        float
        """
        return self._constant

    @prop_pointer_from_problem(
        "_material",
        "old_mat_number",
        "materials",
        (Material, type(None)),
        validator=_MaterialPointer._set_material,
    )
    def material(self) -> Material | None:
        """The material whose cross sections are used.

        ``None`` means ``m = 0``, which MCNP only allows for FMESH tallies,
        where it means the material the particle is in. It is also ``None``
        if the set was read from an input and isn't in a problem yet; see
        :attr:`old_mat_number`.

        Returns
        -------
        Material | None
        """
        pass

    @property
    def reactions(self) -> list[ReactionExpression]:
        """The reaction lists, one per output bin.

        This is a copy; changing it doesn't change the set.

        Returns
        -------
        list[ReactionExpression]
        """
        return list(self._reactions)

    def _update_material_nodes(self):
        if self._material_node is not None:
            number = self._material_number_for_output()
            if self._material_node.value != number:
                self._material_node.value = number

    def _material_number_for_output(self) -> int | None:
        number = super()._material_number_for_output()
        # With no material, the first reaction would be read as one.
        if number is None and self._reactions:
            return 0
        return number

    def _score_material(self) -> Material | int | None:
        if self._problem is not None:
            return self.material
        if self._material is not None:
            return self._material
        return self._old_mat_number or None

    @args_checked
    def __rmul__(self, constant: ty.Real) -> MultiplierSet:
        """Scale the constant: ``1.5 * (material & reaction)``.

        Examples
        --------

        .. doctest::

            >>> import montepy
            >>> from montepy import Reaction
            >>> iron = montepy.Material(number=26)
            >>> (1.5 * (iron & Reaction.CAPTURE)).constant
            1.5

        Parameters
        ----------
        constant : ty.Real
            The new constant. It replaces the old one; it isn't multiplied by it.

        Returns
        -------
        MultiplierSet
            A new set with the new constant, the same material, and the same
            reaction lists.

        Raises
        ------
        TypeError
            If ``constant`` isn't a number.
        """
        ret = MultiplierSet.__new__(MultiplierSet)
        ret._init_values(
            constant, self._material, self._old_mat_number, self._reactions
        )
        return ret

    def __eq__(self, other):
        if not isinstance(other, MultiplierSet):
            return NotImplemented
        return (
            self._constant == other._constant
            and self._material_number() == other._material_number()
            and self._reactions == other._reactions
        )

    def mcnp_str(self) -> str:
        """The MCNP input text for this multiplier set.

        A set read from an input keeps its original formatting, including
        comments.

        .. versionadded:: 1.6.0

        Returns
        -------
        str
            The text of this set, as it would be written in an ``FM`` input.
        """
        self._update_material_nodes()
        return "".join(n.format() for n in self._written_nodes(False)).rstrip()

    @staticmethod
    def _reaction_str(reaction: ReactionExpression) -> str:
        """A reaction list for ``str``, in parentheses if it is a sum or difference.

        This is so that ``1.0 * m26 * (MT16 + MT102)`` isn't read as a sum.
        """
        if reaction._precedence < 2:
            return f"({reaction})"
        return str(reaction)

    def __str__(self):
        parts = [str(self._constant)]
        number = self._material_number()
        if number is not None:
            parts.append(f"m{number}")
        if len(self._reactions) == 1:
            parts.append(self._reaction_str(self._reactions[0]))
        elif self._reactions:
            parts.append(f"[{', '.join(str(r) for r in self._reactions)}]")
        return " * ".join(parts)

    def __repr__(self):
        return f"MultiplierSet({self._constant}, {self._material_number()}, {self._reactions!r})"


class SpecialMultiplierSet(_MultiplierItem):
    """An FM special multiplier set: ``c k``.

    It multiplies a tally by the constant ``c`` and by a quantity that isn't
    a cross section, such as 1/weight; see :class:`~montepy.SpecialMultiplier`.

    .. versionadded:: 1.6.0

    Examples
    --------

    .. doctest::

        >>> from montepy import SpecialMultiplier, SpecialMultiplierSet
        >>> tracks = SpecialMultiplierSet(1.0, SpecialMultiplier.INVERSE_WEIGHT)
        >>> print(tracks)
        1.0 * INVERSE_WEIGHT

    MCNP Manual references
    ----------------------

    .. mcnp-manuals::

       :632: 5.9.7
       :631: 5.9.7
       :63: 5.9.7
       :62: 264

    Parameters
    ----------
    constant : ty.Real
        The constant ``c`` the tally is multiplied by.
    kind : SpecialMultiplier
        Which special multiplier option (``k``) this is.
    """

    __slots__ = ("_constant", "_kind", "_node")

    @args_checked
    def __init__(self, constant: ty.Real, kind: SpecialMultiplier):
        self._constant = constant
        self._kind = kind
        node = syntax_node.ListNode("special multiplier set")
        node.append(MCNP_Object._generate_default_node(float, constant))
        node.append(MCNP_Object._generate_default_node(int, kind.value))
        self._node = node

    @classmethod
    @args_checked
    def parse_input_node(cls, node: syntax_node.ListNode) -> SpecialMultiplierSet:
        """Read a special multiplier set from its syntax node, and keep the node.

        .. versionadded:: 1.6.0

        Parameters
        ----------
        node : ListNode
            The node of the set, ``c k``, in parentheses or not.

        Returns
        -------
        SpecialMultiplierSet
            The special multiplier set.
        """
        items = cls._items(node)
        ret = cls.__new__(cls)
        ret._constant = items[0].value
        ret._kind = SpecialMultiplier(int(items[1].value))
        ret._node = node
        return ret

    @property
    def constant(self) -> float:
        """The constant ``c`` the tally is multiplied by.

        Returns
        -------
        float
        """
        return self._constant

    @property
    def kind(self) -> SpecialMultiplier:
        """Which special multiplier option this is.

        Returns
        -------
        SpecialMultiplier
        """
        return self._kind

    def __eq__(self, other):
        if not isinstance(other, SpecialMultiplierSet):
            return NotImplemented
        return self._constant == other._constant and self._kind == other._kind

    def __str__(self):
        return f"{self._constant} * {self._kind.name}"

    def __repr__(self):
        return f"SpecialMultiplierSet({self._constant}, {self._kind})"


class MultiplierScore:
    """What one output bin of a tally with an ``FM`` input scores.

    Each reaction list of a :class:`~montepy.MultiplierSet`, and each
    :class:`~montepy.SpecialMultiplierSet`, makes one output bin. Exactly one
    of ``reaction`` and ``kind`` is set: ``reaction`` for a bin from a
    multiplier set, and ``kind`` for one from a special multiplier set. A bin
    set with only an attenuator set makes one bin with neither. You get these
    from :attr:`montepy.Tally.scores`, or
    :attr:`~montepy.data_inputs.tally_multiplier.MultiplierBin.scores`,
    rather than making them.

    .. versionadded:: 1.6.0

    Examples
    --------

    .. doctest::

        >>> import montepy
        >>> fm = montepy.TallyMultiplier("fm4 (1.0 26 (16) (102))")
        >>> for score in fm.bins[0].scores:
        ...     print(score)
        1.0 * m26 * MT16
        1.0 * m26 * MT102

    Parameters
    ----------
    constant : ty.Real
        The constant the tally is multiplied by.
    material : Material | ty.Integral | None
        The material, if any. This is the material number only if the ``FM``
        input was read but isn't in a problem, so the material can't be
        looked up.
    reaction : ReactionExpression | None
        The reaction list, for a bin from a multiplier set.
    kind : SpecialMultiplier | None
        The special multiplier option, for a bin from a special multiplier
        set.
    attenuator : AttenuatorSet | None
        The attenuator set of the bin set, if any.
    """

    __slots__ = ("_constant", "_material", "_reaction", "_kind", "_attenuator")

    @args_checked
    def __init__(
        self,
        constant: ty.Real,
        material: Material | ty.Integral | None,
        reaction: ReactionExpression | None,
        kind: SpecialMultiplier | None,
        attenuator: AttenuatorSet | None,
    ):
        self._constant = constant
        self._material = material
        self._reaction = reaction
        self._kind = kind
        self._attenuator = attenuator

    @property
    def constant(self) -> float:
        """The constant the tally is multiplied by.

        Returns
        -------
        float
        """
        return self._constant

    @property
    def material(self) -> Material | int | None:
        """The material, or ``None`` if there is none (``m = 0``).

        Like :attr:`montepy.UnitHalfSpace.divider`, this is the material
        number until the ``FM`` input is in a problem.

        Returns
        -------
        Material | int | None
        """
        return self._material

    def _material_number(self) -> int | None:
        if isinstance(self._material, Material):
            return self._material.number
        return self._material

    @property
    def reaction(self) -> ReactionExpression | None:
        """The reaction list, if this bin is from a :class:`~montepy.MultiplierSet`.

        Returns
        -------
        ReactionExpression | None
        """
        return self._reaction

    @property
    def kind(self) -> SpecialMultiplier | None:
        """The special multiplier option, if this bin is from a :class:`~montepy.SpecialMultiplierSet`.

        Returns
        -------
        SpecialMultiplier | None
        """
        return self._kind

    @property
    def attenuator(self) -> AttenuatorSet | None:
        """The attenuator set of the bin set, if any.

        Returns
        -------
        AttenuatorSet | None
        """
        return self._attenuator

    def __eq__(self, other):
        if not isinstance(other, MultiplierScore):
            return NotImplemented
        return (
            self._constant == other._constant
            and self._material_number() == other._material_number()
            and self._reaction == other._reaction
            and self._kind == other._kind
            and self._attenuator == other._attenuator
        )

    def __str__(self):
        # A bin with only an attenuator set: the constant is the attenuator's own.
        if (
            self._reaction is None
            and self._kind is None
            and self._material is None
            and self._attenuator is not None
            and self._constant == self._attenuator.constant
        ):
            return str(self._attenuator)
        parts = [str(self._constant)]
        if self._material is not None:
            parts.append(f"m{self._material_number()}")
        if self._reaction is not None:
            parts.append(MultiplierSet._reaction_str(self._reaction))
        if self._kind is not None:
            parts.append(self._kind.name)
        if self._attenuator is not None:
            parts.append(str(self._attenuator))
        return " * ".join(parts)

    def __repr__(self):
        return (
            f"MultiplierScore({self._constant}, {self._material_number()}, "
            f"{self._reaction!r}, {self._kind!s}, {self._attenuator!r})"
        )


class MultiplierBin(_MultiplierItem):
    """One bin set of an FM input, such as ``((c1 m1 r1) (c2 m2 r2) (c3 -1 m3 px3))``.

    A bin set has one or more multiplier sets or special multiplier sets,
    and at most one attenuator set, which applies to every output bin the
    other sets make. You get these from :attr:`montepy.TallyMultiplier.bins`.
    To put one :class:`~montepy.MultiplierSet` in an ``FM`` input, you don't
    need one of these: :meth:`~montepy.TallyMultiplier.add_bin` takes the set.

    .. versionadded:: 1.6.0

    Examples
    --------

    .. doctest::

        >>> import montepy
        >>> from montepy import AttenuatorLayer, AttenuatorSet, Reaction
        >>> from montepy.data_inputs.tally_multiplier import MultiplierBin
        >>> iron = montepy.Material(number=26)
        >>> steel = montepy.Material(number=3)
        >>> shielded = MultiplierBin(
        ...     [iron & Reaction.CAPTURE, iron & Reaction.N_ALPHA],
        ...     AttenuatorSet(1.0, [AttenuatorLayer(steel, 0.05)]),
        ... )
        >>> fm = montepy.TallyMultiplier(number=4)
        >>> fm.add_bin(shielded)
        >>> fm.mcnp_str()
        'FM4 ((1.0 26 102) (1.0 26 107) (1.0 -1 3 0.05))'

    MCNP Manual references
    ----------------------

    .. mcnp-manuals::

       :632: 5.9.7
       :631: 5.9.7
       :63: 5.9.7
       :62: 264

    Parameters
    ----------
    terms : list[MultiplierSet | SpecialMultiplierSet]
        The multiplier sets and special multiplier sets.
    attenuator : AttenuatorSet, optional
        The attenuator set, if any. It applies to every output bin that
        ``terms`` make.
    """

    __slots__ = ("_terms", "_attenuator", "_node")

    @args_checked
    def __init__(
        self,
        terms: list[MultiplierSet | SpecialMultiplierSet],
        attenuator: AttenuatorSet | None = None,
    ):
        self._terms = list(terms)
        self._attenuator = attenuator
        items = self._all_items()
        node = syntax_node.ListNode("bin body")
        if len(items) > 1:
            groups = [item._written_nodes(True)[0] for item in items]
            self._space_groups(groups)
            for group in groups:
                node.append(group)
        else:
            for item in items:
                for n in item._written_nodes(False):
                    node.append(n)
        self._node = node

    @classmethod
    @args_checked
    def parse_input_node(cls, node: syntax_node.ListNode) -> MultiplierBin:
        """Read a bin set from its syntax node, and keep the node.

        .. versionadded:: 1.6.0

        Parameters
        ----------
        node : ListNode
            The node of the bin set, in parentheses or not.

        Returns
        -------
        MultiplierBin
            The bin set.
        """
        items = cls._items(node)
        if items and all(cls._is_group(n) for n in items):
            # Several sets, each in parentheses (FM parenthesization rule 2).
            terms = [cls._parse_term(group) for group in items]
        else:
            # One set, with no parentheses of its own (rules 1 and 3).
            terms = [cls._parse_term(node)]
        ret = cls.__new__(cls)
        ret._terms = []
        ret._attenuator = None
        for term in terms:
            if isinstance(term, AttenuatorSet):
                ret._attenuator = term
            else:
                ret._terms.append(term)
        ret._node = node
        return ret

    @staticmethod
    def _parse_term(
        node: syntax_node.ListNode,
    ) -> MultiplierSet | SpecialMultiplierSet | AttenuatorSet:
        """Read one multiplier, special multiplier, or attenuator set.

        Parameters
        ----------
        node : ListNode
            The node of the set.

        Returns
        -------
        MultiplierSet | SpecialMultiplierSet | AttenuatorSet
            The set.
        """
        rest = MultiplierBin._items(node)[1:]
        first = (
            rest[0].value
            if rest and isinstance(rest[0], syntax_node.ValueNode)
            else None
        )
        if len(rest) == 1 and first in {kind.value for kind in SpecialMultiplier}:
            return SpecialMultiplierSet.parse_input_node(node)
        if first == -1 and len(rest) > 1:
            return AttenuatorSet.parse_input_node(node)
        return MultiplierSet.parse_input_node(node)

    @property
    def terms(self) -> list[MultiplierSet | SpecialMultiplierSet]:
        """The multiplier sets and special multiplier sets.

        This is a copy; changing it doesn't change the bin set.

        Returns
        -------
        list[MultiplierSet | SpecialMultiplierSet]
        """
        return list(self._terms)

    @property
    def attenuator(self) -> AttenuatorSet | None:
        """The attenuator set, if any.

        Returns
        -------
        AttenuatorSet | None
        """
        return self._attenuator

    def _all_items(self) -> list[MultiplierSet | SpecialMultiplierSet | AttenuatorSet]:
        items = list(self._terms)
        if self._attenuator is not None:
            items.append(self._attenuator)
        return items

    def _update_material_nodes(self):
        for item in self._all_items():
            item._update_material_nodes()

    def _link_to_multiplier(self, multiplier):
        for item in self._all_items():
            item._link_to_multiplier(multiplier)

    def _own_item_count(self) -> int:
        return len(self._all_items())

    @property
    def scores(self) -> list[MultiplierScore]:
        """What each output bin of this bin set scores.

        Each reaction list of a multiplier set, and each special multiplier
        set, makes one output bin.

        Returns
        -------
        list[MultiplierScore]
            One score per output bin, in order.
        """
        if not self._terms and self._attenuator is not None:
            return [
                MultiplierScore(
                    self._attenuator.constant, None, None, None, self._attenuator
                )
            ]
        result = []
        for term in self._terms:
            if isinstance(term, MultiplierSet):
                material = term._score_material()
                if not term.reactions:
                    result.append(
                        MultiplierScore(
                            term.constant, material, None, None, self._attenuator
                        )
                    )
                for reaction in term.reactions:
                    result.append(
                        MultiplierScore(
                            term.constant,
                            material,
                            reaction,
                            None,
                            self._attenuator,
                        )
                    )
            elif isinstance(term, SpecialMultiplierSet):
                result.append(
                    MultiplierScore(
                        term.constant, None, None, term.kind, self._attenuator
                    )
                )
        return result

    def __eq__(self, other):
        if not isinstance(other, MultiplierBin):
            return NotImplemented
        return self._terms == other._terms and self._attenuator == other._attenuator

    def __str__(self):
        if not self._terms:
            return str(self._attenuator)
        if len(self._terms) == 1:
            ret = str(self._terms[0])
        else:
            ret = f"[{', '.join(str(term) for term in self._terms)}]"
        if self._attenuator is not None:
            ret += f" * {self._attenuator}"
        return ret

    def __repr__(self):
        return f"MultiplierBin({self._terms!r}, attenuator={self._attenuator!r})"


class TallyMultiplier(Numbered_MCNP_Object, TallyModifier):
    """An ``FMn`` tally multiplier input.

    It multiplies what tally ``n`` scores by constants and cross sections,
    to give reaction rates, heating, and so on. It must have a
    :class:`~montepy.data_inputs.tally.Tally` with the same number; see
    :attr:`parent_tally`. Its :attr:`bins` are the bin sets of the input.

    .. versionadded:: 1.6.0

    Examples
    --------

    .. doctest::

        >>> import montepy
        >>> from montepy import Reaction
        >>> fm = montepy.TallyMultiplier("fm4 (1.0 26 102) (2.0 26 107)")
        >>> len(fm.bins)
        2
        >>> print(fm.bins[1])
        2.0 * m26 * MT107
        >>> iron = montepy.Material(number=26)
        >>> fm.add_bin(iron & Reaction.N_P)
        >>> fm.mcnp_str()
        'fm4 (1.0 26 102) (2.0 26 107) (1.0 26 103)'

    MCNP Manual references
    ----------------------

    .. mcnp-manuals::

       :632: 5.9.7
       :631: 5.9.7
       :63: 5.9.7
       :62: 264
       :4c: 342
       :4b: 303
       :3a: 236
       :2: 156
    """

    _KEYS_TO_PRESERVE = {"_parent_tally"}

    @staticmethod
    def _parser():
        return tally_parser.TallyMultiplierParser()

    def _init_blank(self):
        super()._init_blank()
        self._old_number = self._generate_default_node(int, -1)
        self._bins = []
        self._parsed_bins = []
        self._include_total = False
        self._cumulative = False
        # The flags as written in the tree.
        self._parsed_include_total = False
        self._parsed_cumulative = False
        self._parent_tally = None

    def _jit_light_init(self, input):
        super()._jit_light_init(input)
        self._old_number = self._input_number

    def _parse_tree(self):
        super()._parse_tree()
        num = self._input_number
        self._old_number = copy.deepcopy(num)
        self._number = num
        self._parse_multiplier_body()

    def _generate_default_tree(self, **kwargs):
        ret = {}
        ret["start_pad"] = syntax_node.PaddingNode()
        ret["classifier"] = syntax_node.ClassifierNode()
        ret["classifier"].modifier = self._generate_default_node(
            str, "", None, True, placeholder=True
        )
        ret["classifier"].prefix = syntax_node.ValueNode(
            self._class_prefix().upper(), str, padding=None, never_pad=True
        )
        ret["classifier"].number = self._generate_default_node(
            int, -1, None, True, placeholder=True
        )
        ret["classifier"].padding = syntax_node.PaddingNode(" ")
        ret["keyword"] = syntax_node.ValueNode(None, str, padding=None)
        tally_numbers = syntax_node.ListNode("tally numbers")
        ret["data"] = syntax_node.SyntaxNode(
            "tally list",
            {
                "tally": tally_numbers,
                "end": syntax_node.ValueNode(None, str),
                "cumulative": syntax_node.ValueNode(None, str),
            },
        )
        ret["parameters"] = syntax_node.ParametersNode()
        self._tree = syntax_node.SyntaxNode("blank data tree", ret)

    @staticmethod
    def _class_prefix() -> str:
        return "fm"

    @staticmethod
    def _has_number() -> bool:
        return True

    @staticmethod
    def _has_classifier() -> int:
        # FMn has no particle designator; the particles are on the Fn tally.
        return 0

    def _parse_multiplier_body(self):
        if self._input is None:
            return
        tally_list = self._tree["data"]
        # The parser puts T under "end" and C under "cumulative".
        self._include_total = bool(tally_list["end"].value)
        self._cumulative = bool(tally_list["cumulative"].value)
        self._parsed_include_total = self._include_total
        self._parsed_cumulative = self._cumulative
        if self._has_jump(tally_list["tally"]):
            raise MalformedInputError(
                self._input,
                "An FM input can't use the nJ (jump) shortcut: its entries have no "
                "default values to jump to.",
            )
        self._bins = self._parse_bins(tally_list["tally"])
        self._parsed_bins = list(self._bins)
        for bin_set in self._bins:
            bin_set._link_to_multiplier(self)

    @staticmethod
    def _has_jump(node: syntax_node.SyntaxNodeBase) -> bool:
        """Whether ``node`` or anything in it is an ``nJ`` shortcut.

        :manual631sub:`4.4.5.1` defines ``nJ`` as taking an entry's default value,
        and :manual631:`5.9.7` gives FM entries no defaults.

        Parameters
        ----------
        node : SyntaxNodeBase
            The node to search.

        Returns
        -------
        bool
            ``True`` if a jump is in ``node``.
        """
        if isinstance(node, syntax_node.ShortcutNode):
            return node.type == Shortcuts.JUMP
        if isinstance(node, (syntax_node.ValueNode, syntax_node.PaddingNode)):
            return False
        children = node.nodes.values() if isinstance(node.nodes, dict) else node.nodes
        return any(
            TallyMultiplier._has_jump(child)
            for child in children
            if isinstance(child, syntax_node.SyntaxNodeBase)
        )

    @staticmethod
    def _parse_bins(tally_numbers_node: syntax_node.ListNode) -> list[MultiplierBin]:
        """Read the bin sets of an FM input from its ``tally numbers`` node."""
        TallyMultiplier._mark_never_pad(tally_numbers_node.nodes)
        items = MultiplierBin._items(tally_numbers_node)
        if items and all(MultiplierBin._is_group(n) for n in items):
            return [MultiplierBin.parse_input_node(group) for group in items]
        # FM parenthesization rule 3: the whole input is one bin set with one
        # set, written without outer parentheses. Any groups are its reaction
        # lists, e.g. ``FM4 1.0 5 (16) (102)``. The parser has no node for
        # just the bin set, so one holds the nodes from the tree.
        node = syntax_node.ListNode("bin body")
        for n in tally_numbers_node.nodes:
            node.append(n)
        return [MultiplierBin.parse_input_node(node)]

    @staticmethod
    def _mark_never_pad(nodes: list[syntax_node.SyntaxNodeBase]):
        """Keep values written right before a parenthesis glued to it, as read."""
        for i, n in enumerate(nodes):
            if (
                isinstance(n, syntax_node.ValueNode)
                and n.padding is None
                and i + 1 < len(nodes)
                and not isinstance(nodes[i + 1], syntax_node.PaddingNode)
            ):
                n.never_pad = True
            if isinstance(n, syntax_node.ListNode):
                TallyMultiplier._mark_never_pad(n.nodes)

    @staticmethod
    def _as_bin_set(bin_set: MultiplierBin | MultiplierSet) -> MultiplierBin:
        """Put a :class:`MultiplierSet` in a bin set of that one set."""
        if isinstance(bin_set, MultiplierSet):
            return MultiplierBin([bin_set])
        return bin_set

    @make_prop_val_node("_old_number")
    def old_number(self) -> int:
        """The FM number as read from the input file.

        Returns
        -------
        int
        """
        pass

    @property
    @needs_full_ast
    def bins(self) -> list[MultiplierBin]:
        """The bin sets of this FM input.

        This returns a copy; changing it doesn't change the input. To change
        the bin sets, set this, or use :meth:`add_bin` and :meth:`remove_bin`.
        A :class:`MultiplierSet` is set as a bin set of that one set, so
        ``fm.bins = [mat & Reaction.N_2N]`` works.

        Returns
        -------
        list[MultiplierBin]
        """
        return list(self._bins)

    @bins.setter
    @args_checked
    @needs_full_cst
    def bins(self, bin_sets: ty.Iterable[MultiplierBin | MultiplierSet]):
        bin_sets = [self._as_bin_set(bin_set) for bin_set in bin_sets]
        for bin_set in self._bins:
            bin_set._link_to_multiplier(None)
        self._bins = bin_sets
        for bin_set in self._bins:
            bin_set._link_to_multiplier(self)

    @args_checked
    @needs_full_cst
    def add_bin(self, bin_set: MultiplierBin | MultiplierSet) -> None:
        """Add a bin set to this FM input.

        A :class:`MultiplierSet` is added as a bin set of that one set, so
        ``fm.add_bin(mat & Reaction.N_2N)`` works.

        Parameters
        ----------
        bin_set : MultiplierBin | MultiplierSet
            The bin set to add.
        """
        bin_set = self._as_bin_set(bin_set)
        bin_set._link_to_multiplier(self)
        self._bins.append(bin_set)

    @args_checked
    @needs_full_cst
    def remove_bin(self, bin_set: MultiplierBin) -> None:
        """Remove a bin set from this FM input.

        Parameters
        ----------
        bin_set : MultiplierBin
            The bin set to remove.
        """
        self._bins.remove(bin_set)
        bin_set._link_to_multiplier(None)

    @property
    @needs_full_ast
    def include_total(self) -> bool:
        """``True`` if a total bin (``T``) is appended.

        Independent of :attr:`cumulative`: :manual631:`5.9.7` allows both, written
        ``T C``.

        Returns
        -------
        bool
        """
        return self._include_total

    @include_total.setter
    @args_checked
    @needs_full_cst
    def include_total(self, value: bool):
        self._include_total = value

    @property
    @needs_full_ast
    def cumulative(self) -> bool:
        """``True`` if the bins are cumulative (``C``), with the last being the total.

        Independent of :attr:`include_total`: :manual631:`5.9.7` allows both,
        written ``T C``.

        Returns
        -------
        bool
        """
        return self._cumulative

    @cumulative.setter
    @args_checked
    @needs_full_cst
    def cumulative(self, value: bool):
        self._cumulative = value

    @property
    def parent_tally(self) -> montepy.data_inputs.tally.Tally | None:
        """The :class:`~montepy.data_inputs.tally.Tally` this multiplier is linked to.

        Returns
        -------
        Tally | None
        """
        return self._parent_tally

    def _link_to_parent(self, tally: "montepy.data_inputs.tally.Tally"):
        if tally.multiplier is not None:
            warnings.warn(
                f"Multiple FM inputs were specified for tally: {self.old_number}.",
                MalformedInputWarning,
            )
        self._parent_tally = tally

    @args_checked
    @needs_full_cst
    def clone(
        self, tally: "montepy.data_inputs.tally.Tally" = None
    ) -> "TallyMultiplier":
        """Create an independent copy of this ``FM`` input.

        Unlike the generic :meth:`~montepy.numbered_mcnp_object.Numbered_MCNP_Object.clone`,
        a ``TallyMultiplier`` has no independent number or collection of its
        own -- its number always matches its parent tally's -- so this is a
        bespoke override.

        Parameters
        ----------
        tally : Tally
            The tally to link the clone to. Its number is copied onto the
            clone, and the clone is registered as that tally's
            :attr:`~montepy.Tally.multiplier`. If omitted,
            a detached, unregistered clone is returned instead.

        Returns
        -------
        TallyMultiplier
            The cloned ``FM`` input.
        """
        ret = copy.deepcopy(self)
        ret._parent_tally = None
        # The copy has copies of the materials; look the originals up instead.
        for set_ in ret._material_pointers():
            set_._old_mat_number = set_._material_number()
            set_._material = None
        problem = tally._problem if tally is not None else self._problem
        if problem is not None:
            ret.link_to_problem(problem)
        if tally is not None:
            ret.number = tally.number
            ret._old_number.value = tally.number
            tally.multiplier = ret
        return ret

    def __setstate__(self, crunchy_data):
        super().__setstate__(crunchy_data)
        # The sets' weakrefs to this input aren't pickled or deep copied.
        for bin_set in getattr(self, "_bins", ()):
            bin_set._link_to_multiplier(self)

    def _link_material(self, material: Material):
        """Look up ``material`` for the sets that name it, before it's renumbered."""
        for pointer in self._material_pointers():
            if pointer._material is None and pointer.old_mat_number == material.number:
                pointer._material = material

    def _material_pointers(self):
        """Every multiplier set and attenuator layer, which name a material."""
        for bin_set in self._bins:
            for term in bin_set.terms:
                if isinstance(term, MultiplierSet):
                    yield term
            if bin_set.attenuator is not None:
                yield from bin_set.attenuator.layers

    def _update_values(self):
        if self._bins != self._parsed_bins:
            in_parentheses = len(self._bins) > 1 or any(
                bin_._own_item_count() > 1 for bin_ in self._bins
            )
            for bin_ in self._bins:
                bin_._update_material_nodes()
            nodes = []
            for bin_ in self._bins:
                nodes += bin_._written_nodes(in_parentheses)
            if in_parentheses:
                MultiplierBin._space_groups(nodes)
            tally_numbers_node = self._tree["data"]["tally"]
            tally_numbers_node.nodes.clear()
            tally_numbers_node.nodes.extend(nodes)
            self._parsed_bins = list(self._bins)
            self._end_rewritten = True
        else:
            for bin_ in self._bins:
                bin_._update_material_nodes()
        # Only rewrite a flag when it changed, so an untouched lowercase
        # "t" or "c" is kept as written.
        if self._include_total != self._parsed_include_total:
            _tally_tree._set_end_flag(
                self._tree["data"], "T" if self._include_total else None
            )
            self._parsed_include_total = self._include_total
            self._end_rewritten = True
        if self._cumulative != self._parsed_cumulative:
            _tally_tree._set_end_flag(
                self._tree["data"], "C" if self._cumulative else None, "cumulative"
            )
            self._parsed_cumulative = self._cumulative
            self._end_rewritten = True

    #: Whether MontePy rewrote the end of this input; see
    #: :func:`~montepy.data_inputs._tally_tree._strip_added_end_space`.
    _end_rewritten = False

    def _format_tree(self) -> str:
        return _tally_tree._strip_added_end_space(
            super()._format_tree(), self._end_rewritten
        )
