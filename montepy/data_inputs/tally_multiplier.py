# Copyright 2024-2026, Battelle Energy Alliance, LLC All Rights Reserved.
from __future__ import annotations
import copy
import warnings
import weakref
from abc import ABC, abstractmethod
from typing import Union

import montepy
from montepy.data_inputs.data_input import DataInputAbstract
from montepy.data_inputs.material import Material
from montepy.data_inputs.tally_modifier import TallyModifier
from montepy.data_inputs.tally_multiplier_type import (
    ReactionOperator,
    SpecialMultiplier,
)
from montepy.exceptions import MalformedInputWarning, ReactionExpansionWarning
from montepy.input_parser import syntax_node, tally_parser
from montepy.numbered_mcnp_object import Numbered_MCNP_Object
import montepy.types as ty
from montepy.utilities import *

_SPECIAL_KIND_MAP = {
    -1: SpecialMultiplier.INVERSE_WEIGHT,
    -2: SpecialMultiplier.INVERSE_VELOCITY,
    -3: SpecialMultiplier.FIRST_INTERACTION_XS,
}
_SPECIAL_KIND_MAP_INVERSE = {v: k for k, v in _SPECIAL_KIND_MAP.items()}


def _make_value_node(value_type, default, padding=" ", never_pad=False):
    padding_node = syntax_node.PaddingNode(padding) if padding else None
    if default is None:
        return syntax_node.ValueNode(default, value_type, padding_node, never_pad)
    return syntax_node.ValueNode(str(default), value_type, padding_node, never_pad)


def _last_value_node(nodes) -> syntax_node.ValueNode | None:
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
            return _last_value_node(children)
    return None


def _paren_groups(node_lists) -> list[syntax_node.ListNode]:
    """Wrap each list of nodes in parentheses, as ``(a b) (c d)``.

    The space a new value is written with is dropped before ``)``, so it isn't
    written as ``(a b )``. Padding that holds anything else, such as a comment,
    is kept. Each group but the last is followed by a space, so the groups
    aren't glued together.
    """
    node_lists = list(node_lists)
    groups = []
    for i, nodes in enumerate(node_lists):
        last = _last_value_node(nodes)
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
        group.append(syntax_node.PaddingNode(")" if i == len(node_lists) - 1 else ") "))
        groups.append(group)
    return groups


def _coerce(value) -> ReactionExpression:
    """Wrap a bare ``int`` reaction number in a :class:`Reaction`, or pass through."""
    if isinstance(value, ReactionExpression):
        return value
    if isinstance(value, ty.Integral):
        return Reaction(int(value))
    raise TypeError(f"Cannot combine a reaction expression with {value!r}.")


_OPERATOR_SYMBOLS = {
    ReactionOperator.MULTIPLY: "×",
    ReactionOperator.ADD: "+",
    ReactionOperator.SUBTRACT: "-",
}
_OPERATOR_PRECEDENCE = {
    ReactionOperator.MULTIPLY: 2,
    ReactionOperator.ADD: 1,
    ReactionOperator.SUBTRACT: 1,
}


def _precedence(expression: ReactionExpression) -> int:
    if isinstance(expression, Reaction):
        return 3
    return _OPERATOR_PRECEDENCE[expression.operator]


def _format_expression(
    left: ReactionExpression, operator: ReactionOperator, right: ReactionExpression
) -> str:
    """Format ``left operator right``, with parentheses where precedence needs them."""
    precedence = _OPERATOR_PRECEDENCE[operator]
    left_str = str(left)
    if _precedence(left) < precedence:
        left_str = f"({left_str})"
    right_str = str(right)
    right_precedence = _precedence(right)
    if right_precedence < precedence or (
        operator == ReactionOperator.SUBTRACT and right_precedence == precedence
    ):
        right_str = f"({right_str})"
    return f"{left_str} {_OPERATOR_SYMBOLS[operator]} {right_str}"


def _signed_products(
    left: ReactionExpression, operator: ReactionOperator, right: ReactionExpression
) -> list[tuple[bool, list[Reaction]]]:
    """Expand ``left operator right`` into a sum of products.

    Returns
    -------
    list[tuple[bool, list[Reaction]]]
        One ``(is_subtracted, factors)`` pair per product term, in order.
    """

    def expand(expression):
        if isinstance(expression, Reaction):
            return [(False, [expression])]
        return _signed_products(expression.left, expression.operator, expression.right)

    left_terms = expand(left)
    right_terms = expand(right)
    if operator == ReactionOperator.MULTIPLY:
        return [
            (left_negative != right_negative, left_factors + right_factors)
            for left_negative, left_factors in left_terms
            for right_negative, right_factors in right_terms
        ]
    if operator == ReactionOperator.SUBTRACT:
        right_terms = [(not negative, factors) for negative, factors in right_terms]
    return left_terms + right_terms


class ReactionExpression(ABC):
    """Anything that can go in an FM reaction list.

    This is either a single :class:`Reaction`, or a :class:`ReactionOperation`
    that combines reactions. Combine them with Python's operators:

    * ``a * b`` multiplies their cross sections, written ``a b`` in MCNP,
    * ``a + b`` adds them, written ``a:b``, and
    * ``a - b`` subtracts them, written ``a#b``.

    As in MCNP, multiplying comes before adding and subtracting. Join a
    reaction expression and a :class:`~montepy.Material` with ``&`` to make a
    :class:`~montepy.MultiplierSet`.

    .. versionadded:: 1.6.0
    """

    @property
    def node(self) -> syntax_node.ListNode:
        """The syntax node for this reaction expression.

        .. versionadded:: 1.6.0
        """
        self._ensure_has_node()
        return self._node

    @abstractmethod
    def _ensure_has_node(self):
        pass

    def __mul__(self, other) -> ReactionExpression:
        return ReactionOperation(self, ReactionOperator.MULTIPLY, _coerce(other))

    def __add__(self, other) -> ReactionExpression:
        return ReactionOperation(self, ReactionOperator.ADD, _coerce(other))

    def __sub__(self, other) -> ReactionExpression:
        return ReactionOperation(self, ReactionOperator.SUBTRACT, _coerce(other))

    def __rmul__(self, other) -> ReactionExpression:
        # Not a plain alias to __mul__: that would put ``self`` on the left,
        # reversing the operand order implied by e.g. ``16 * Reaction(103)``.
        return ReactionOperation(_coerce(other), ReactionOperator.MULTIPLY, self)

    def __radd__(self, other) -> ReactionExpression:
        return ReactionOperation(_coerce(other), ReactionOperator.ADD, self)

    def __rsub__(self, other) -> ReactionExpression:
        return ReactionOperation(_coerce(other), ReactionOperator.SUBTRACT, self)

    @args_checked
    def __and__(self, material: montepy.Material) -> MultiplierSet:
        """``reaction_expr & material`` -> a one-term :class:`MultiplierSet`.

        Both a single reaction and a combination support it:
        ``Reaction.CAPTURE & mat1`` and
        ``(Reaction.CAPTURE - Reaction.INELASTIC_SCATTER) & mat1`` both work,
        building a single-reaction :class:`MultiplierSet` with
        ``constant=1.0``. The order doesn't matter: ``mat1 & Reaction.CAPTURE``
        is the same. Scale it with ``*`` afterwards (see
        ``MultiplierSet.__rmul__``) or drop it straight into a
        :class:`~montepy.data_inputs.tally_multiplier.MultiplierBin`'s
        ``terms`` list.

        The set is linked to ``material``, so it follows a renumbering.

        Parameters
        ----------
        material : Material
            The material whose cross sections are used.

        Raises
        ------
        TypeError
            If ``material`` isn't a :class:`~montepy.Material`, such as a
            material number.
        """
        return MultiplierSet(1.0, material, [self])

    @args_checked
    def __rand__(self, material: montepy.Material) -> MultiplierSet:
        """``material & reaction_expr``: the same as ``reaction_expr & material``."""
        return MultiplierSet(1.0, material, [self])


class ReactionOperation(ReactionExpression):
    """Two reaction expressions joined by an operator.

    You'll normally get one from an operator, such as
    ``Reaction.N_2N + Reaction.CAPTURE``, rather than making one directly.

    Modeled on :class:`montepy.surfaces.half_space.HalfSpace`
    (``left``/``operator``/``right``, ``&``/``|``/``~`` there → ``*``/``+``/``-``
    here). Python's own operator precedence (``*`` binds tighter than
    ``+``/``-``) gives MCNP's "multiply first" reaction-list rule for free:
    ``Reaction(16) * Reaction(103) + Reaction(104)`` builds ``(16*103) + 104``
    with no custom precedence-climbing code.

    An MCNP reaction list can't contain parentheses, so it is always a sum
    of products, such as ``16 103 : 104``. An expression that needs
    parentheses is expanded into that form, with a
    :class:`~montepy.exceptions.ReactionExpansionWarning`:
    ``Reaction(16) * (Reaction(103) + Reaction(104))`` becomes
    ``16 103 : 16 104``, and ``Reaction(16) - (Reaction(103) + Reaction(104))``
    becomes ``16 # 103 # 104``. The tree is always stored as a
    left-to-right sum of left-to-right products, the same as a parsed
    reaction list.

    .. versionadded:: 1.6.0

    Parameters
    ----------
    left : ReactionExpression
        The left side.
    operator : ReactionOperator
        The operator joining the two sides.
    right : ReactionExpression
        The right side.

    Warns
    -----
    ReactionExpansionWarning
        If the expression needs parentheses, and so is expanded.
    """

    def __init__(
        self,
        left: ReactionExpression,
        operator: ReactionOperator,
        right: ReactionExpression,
    ):
        self._node = None
        left_ok = operator != ReactionOperator.MULTIPLY or _precedence(left) > 1
        if left_ok and _precedence(right) > 1:
            self._left = left
            self._operator = operator
            self._right = right
            return
        # Grouping that the MCNP text can't show without parentheses.
        if operator == ReactionOperator.MULTIPLY or (
            operator == ReactionOperator.SUBTRACT and _precedence(right) == 1
        ):
            original = _format_expression(left, operator, right)
            expanded = True
        else:
            # ``a + (b - c)``: same meaning and same text as ``(a + b) - c``.
            expanded = False
        terms = _signed_products(left, operator, right)

        def product(factors):
            ret = factors[0]
            for factor in factors[1:]:
                ret = ReactionOperation(ret, ReactionOperator.MULTIPLY, factor)
            return ret

        root = product(terms[0][1])
        for negative, factors in terms[1:]:
            op = ReactionOperator.SUBTRACT if negative else ReactionOperator.ADD
            root = ReactionOperation(root, op, product(factors))
        self._left = root._left
        self._operator = root._operator
        self._right = root._right
        if expanded:
            warnings.warn(
                f"The reaction expression {original} was expanded to {self}, "
                "because an MCNP reaction list can't contain parentheses.",
                ReactionExpansionWarning,
                stacklevel=3,
            )

    def _ensure_has_node(self):
        if self._node is not None:
            return
        node = syntax_node.ListNode("reaction expr")
        for n in self.left.node.nodes:
            node.append(n)
        if self._operator != ReactionOperator.MULTIPLY:
            symbol = ":" if self._operator == ReactionOperator.ADD else "#"
            node.append(_make_value_node(str, symbol, padding=" "))
        for n in self.right.node.nodes:
            node.append(n)
        self._node = node

    @make_prop_pointer("_left")
    def left(self):
        """The left side of this expression."""
        pass

    @make_prop_pointer("_operator")
    def operator(self):
        """The :class:`~montepy.data_inputs.tally_multiplier_type.ReactionOperator` joining the two sides."""
        pass

    @make_prop_pointer("_right")
    def right(self):
        """The right side of this expression."""
        pass

    def __eq__(self, other):
        if not isinstance(other, ReactionOperation):
            return NotImplemented
        return (
            self._left == other._left
            and self._operator == other._operator
            and self._right == other._right
        )

    def __str__(self):
        return _format_expression(self._left, self._operator, self._right)

    def __repr__(self):
        return f"ReactionOperation({self._left!r}, {self._operator!s}, {self._right!r})"


class Reaction(ReactionExpression):
    """A reaction number in an FM input's reaction list.

    A reaction number is an ENDF reaction type (MT) number, such as 102 for
    radiative capture. MCNP also uses negative numbers for some quantities it
    computes, such as -6 for the total fission cross section of neutrons (see
    :manual631sub:`5.9.7.2`).

    You don't need to remember the numbers: use the named constants listed
    below, such as ``Reaction.CAPTURE``. The rarely used ones, such as
    reactions to a single excited level, are in :class:`SpecialReaction`. Any
    other number works too, such as ``Reaction(11102)``; MontePy doesn't check
    reaction numbers against a list.

    The meaning of a negative number depends on the particle being tallied.
    The negative named constants, such as ``Reaction.ABSORPTION``, have their
    neutron meanings. For photons, for example, -1 is incoherent scattering,
    not the total cross section.

    The positive named constants follow Appendix B of the ENDF-6 formats manual
    (ENDF-102), where :math:`z` is any incident particle and :math:`n` an
    incident neutron. ``Reaction.RADIATION_DAMAGE`` is a number that NJOY uses
    for a quantity it computes, and isn't assigned by ENDF.

    Combine reactions into a reaction list with Python's operators:

    * ``a * b`` multiplies their cross sections, written ``a b`` in MCNP,
    * ``a + b`` adds them, written ``a:b``, and
    * ``a - b`` subtracts them, written ``a#b``.

    As in MCNP, multiplying comes before adding and subtracting. Join a
    reaction, or a reaction list, and a :class:`~montepy.Material` with ``&``
    to make a :class:`~montepy.MultiplierSet`. For more, see
    :doc:`/guide/tallies`.

    Examples
    --------

    .. doctest::

        >>> import montepy
        >>> from montepy import Reaction
        >>> Reaction.CAPTURE
        Reaction(102)
        >>> print(Reaction.N_2N * Reaction.N_P + Reaction.CAPTURE)
        MT16 × MT103 + MT102
        >>> iron = montepy.Material(number=26)
        >>> print(iron & Reaction.CAPTURE)
        1.0 × m26 × MT102
        >>> (iron & Reaction.CAPTURE).mcnp_str()
        '1.0 26 102'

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

    .. versionadded:: 1.6.0

    Parameters
    ----------
    number : ty.Integral
        The ENDF reaction type (MT) number, which identifies the section of a
        material's data for one reaction.
    """

    def __init__(self, number: ty.Integral):
        self._number = number
        self._node = None

    @property
    def number(self) -> int:
        """The ENDF reaction type (MT) number."""
        return self._number

    def _ensure_has_node(self):
        if self._node is None:
            node = syntax_node.ListNode("reaction expr")
            node.append(_make_value_node(int, self._number, padding=" "))
            self._node = node

    def __eq__(self, other):
        if not isinstance(other, Reaction):
            return NotImplemented
        return self._number == other._number

    def __str__(self):
        return f"MT{self._number}"

    def __repr__(self):
        return f"Reaction({self._number})"

    # The named reaction numbers are ints here, because a Reaction can't be made
    # inside its own class body. The loop right after the class turns them into
    # Reaction objects. The rare ones are in SpecialReaction, below.

    # MCNP's negative reaction numbers, with their neutron meanings.
    TOTAL_MCNP = -1
    """For neutrons, MCNP's total cross section, without thermal effects (MT -1). Use
    this, not ``TOTAL``, unless you need the MT 1 value from the data.
    """

    ABSORPTION = -2
    """For neutrons, the absorption cross section (MT -2)."""

    ELASTIC_MCNP = -3
    """For neutrons, MCNP's elastic cross section, without thermal effects (MT -3). Use
    this, not ``ELASTIC``, unless you need the MT 2 value from the data.
    """

    HEATING = -4
    """For neutrons, the average heating number (KERMA factor), in MeV per collision
    (MT -4).
    """

    PHOTON_PRODUCTION = -5
    """For neutrons, the photon production cross section, in barns (MT -5)."""

    FISSION_MCNP = -6
    """For neutrons, the total fission cross section (MT -6)."""

    # ENDF reaction (MT) numbers.
    TOTAL = 1
    """The total cross section from the nuclear data (MT 1). Usually you want
    ``TOTAL_MCNP`` (MT -1), MCNP's own total cross section for neutrons.
    """

    ELASTIC = 2
    """Elastic scattering, :math:`(z,z_0)`, from the nuclear data (MT 2). Usually you
    want ``ELASTIC_MCNP`` (MT -3), MCNP's own elastic cross section for neutrons.
    """

    NONELASTIC = 3
    """Nonelastic cross section, the total minus the elastic cross section."""

    INELASTIC_SCATTER = 4
    """Production of one neutron, :math:`(z,n')`, which for incident neutrons is
    inelastic scattering; the sum of MT 51–91.
    """

    N_2N = 16
    """Production of two neutrons, :math:`(z,2n)`; the sum of MT 875–891."""

    N_3N = 17
    """Production of three neutrons, :math:`(z,3n)`."""

    FISSION = 18
    """Total fission, :math:`(z,f)`; the sum of the first- through fourth-chance
    fission, MT 19, 20, 21, and 38.
    """

    NEUTRON_DISAPPEARANCE = 101
    r"""Neutron disappearance, :math:`(n,\mathrm{disap})`; the sum of MT 102–117, 155,
    182, 191–193, and 197.
    """

    CAPTURE = 102
    r"""Radiative capture, :math:`(z,\gamma)`."""

    N_P = 103
    """Production of a proton, :math:`(z,p)`; the sum of MT 600–649."""

    N_D = 104
    """Production of a deuteron, :math:`(z,d)`; the sum of MT 650–699."""

    N_T = 105
    """Production of a triton, :math:`(z,t)`; the sum of MT 700–749."""

    N_HE3 = 106
    r"""Production of a helion, :math:`(z,{}^3\mathrm{He})`; the sum of MT 750–799."""

    N_ALPHA = 107
    r"""Production of an alpha particle, :math:`(z,\alpha)`; the sum of MT 800–849."""

    NU_TOTAL = 452
    """Average total (prompt plus delayed) number of neutrons released per fission."""

    RADIATION_DAMAGE = 444
    """Total damage energy production, in eV-barns, from NJOY's HEATR module."""


for _name, _value in list(vars(Reaction).items()):
    if _name.isupper() and isinstance(_value, int):
        setattr(Reaction, _name, Reaction(_value))
del _name, _value


class SpecialReaction(Reaction):
    """The rarely used named reaction numbers.

    These are the reaction numbers most FM inputs never need: reactions to a
    single excited level, reactions with several outgoing particles, chance
    fission, particle production totals, photon and electron data, and numbers
    for data that NJOY computes. The common ones are on :class:`Reaction`.

    Each constant is an ordinary :class:`Reaction`; this class only groups
    their names. Use them the same way:

    .. doctest::

        >>> from montepy import Reaction, SpecialReaction
        >>> SpecialReaction.INELASTIC_SCATTER_L01
        Reaction(51)
        >>> SpecialReaction.INELASTIC_SCATTER_L01 == Reaction(51)
        True
        >>> print(Reaction.N_2N + SpecialReaction.N_2N_ALPHA)
        MT16 + MT24

    The ENDF numbers follow Appendix B of the ENDF-6 formats manual (ENDF-102),
    where :math:`z` is any incident particle and :math:`n` an incident neutron.
    The NJOY numbers come from the NJOY2016 manual.

    .. versionadded:: 1.6.0
    """

    # NJOY HEATR radiation-damage-energy family.
    RADIATION_DAMAGE_ELASTIC = Reaction(445)
    """Damage energy production from elastic scattering (MT 2), in eV-barns, from NJOY's
    HEATR module.
    """

    RADIATION_DAMAGE_INELASTIC = Reaction(446)
    """Damage energy production from inelastic scattering (MT 51–91), in eV-barns, from
    NJOY's HEATR module.
    """

    RADIATION_DAMAGE_DISAPPEARANCE = Reaction(447)
    """Damage energy production from neutron disappearance (MT 102–120), in eV-barns,
    from NJOY's HEATR module.
    """

    # Other NJOY-module-specific "MT" identifiers that aren't official ENDF-6
    # reaction numbers (transcribed from the NJOY2016 manual, LA-UR-17-20093):
    # GROUPR's special mtd values for slowing-down-moment group constants,
    # HEATR's mtk values for heating diagnostics, and DTFR's special edit MTs
    # for its DTF-format multigroup edits.
    AVERAGE_LETHARGY = Reaction(258)
    """Average lethargy, for each group, from NJOY's GROUPR module."""

    INVERSE_VELOCITY = Reaction(259)
    """Average inverse neutron velocity, for each group, in s/m, from NJOY's GROUPR
    module.
    """

    WEIGHTING_FLUX = Reaction(300)
    """Weighting flux, from NJOY's DTFR module (from MF 3, MT 1)."""

    PHOTON_HEATING = Reaction(442)
    """Photon contribution to heating, in eV-barns, from NJOY's HEATR module."""

    KINEMATIC_KERMA = Reaction(443)
    """Kinematic KERMA factor, the high limit computed from reaction kinematics, in
    eV-barns, from NJOY's HEATR module.
    """

    FISSION_STEADY_STATE_SPECTRUM = Reaction(470)
    """Steady-state fission spectrum, from NJOY's DTFR module."""

    FISSION_DELAYED_SPECTRUM = Reaction(471)
    """Delayed neutron spectrum, from NJOY's DTFR module (from MF 5, MT 455)."""

    ANYTHING = Reaction(5)
    r"""The sum of all reactions not given by another MT number,
    :math:`(z,\mathrm{anything})`.
    """

    TOTAL_CONTINUUM = Reaction(10)
    r"""All continuum reactions, excluding all discrete reactions,
    :math:`(z,\mathrm{continuum})`.
    """

    TOTAL_ABSORPTION = Reaction(27)
    r"""Absorption, :math:`(n,\mathrm{abs})`; the sum of MT 18, 102–117, 155, 182,
    191–193, and 197.
    """

    # Partial (chance) fission cross sections; sum to Reaction.FISSION.
    FISSION_FIRST_CHANCE = Reaction(19)
    """First-chance neutron-induced fission, :math:`(n,f)`."""

    FISSION_SECOND_CHANCE = Reaction(20)
    """Second-chance neutron-induced fission, :math:`(n,nf)`."""

    FISSION_THIRD_CHANCE = Reaction(21)
    """Third-chance neutron-induced fission, :math:`(n,2nf)`."""

    FISSION_FOURTH_CHANCE = Reaction(38)
    """Fourth-chance neutron-induced fission, :math:`(n,3nf)`."""

    # Exclusive multi-particle-emission channels (single/few discrete exit
    # channels, as opposed to the summed families like N_P above).
    N_2N_D = Reaction(11)
    """Production of two neutrons and a deuteron, :math:`(z,2nd)`."""

    N_N_ALPHA = Reaction(22)
    r"""Production of a neutron and an alpha particle, :math:`(z,n\alpha)`."""

    N_N_3ALPHA = Reaction(23)
    r"""Production of a neutron and three alpha particles, :math:`(n,n3\alpha)`."""

    N_2N_ALPHA = Reaction(24)
    r"""Production of two neutrons and an alpha particle, :math:`(z,2n\alpha)`."""

    N_3N_ALPHA = Reaction(25)
    r"""Production of three neutrons and an alpha particle, :math:`(z,3n\alpha)`."""

    N_N_P = Reaction(28)
    """Production of a neutron and a proton, :math:`(z,np)`."""

    N_N_2ALPHA = Reaction(29)
    r"""Production of a neutron and two alpha particles, :math:`(z,n2\alpha)`."""

    N_2N_2ALPHA = Reaction(30)
    r"""Production of two neutrons and two alpha particles, :math:`(z,2n2\alpha)`."""

    N_N_D = Reaction(32)
    """Production of a neutron and a deuteron, :math:`(z,nd)`."""

    N_N_T = Reaction(33)
    """Production of a neutron and a triton, :math:`(z,nt)`."""

    N_N_HE3 = Reaction(34)
    r"""Production of a neutron and a helion, :math:`(z,n{}^3\mathrm{He})`."""

    N_N_D_2ALPHA = Reaction(35)
    r"""Production of a neutron, a deuteron, and two alpha particles,
    :math:`(z,nd2\alpha)`.
    """

    N_N_T_2ALPHA = Reaction(36)
    r"""Production of a neutron, a triton, and two alpha particles,
    :math:`(z,nt2\alpha)`.
    """

    N_4N = Reaction(37)
    """Production of four neutrons, :math:`(z,4n)`."""

    N_2N_P = Reaction(41)
    """Production of two neutrons and a proton, :math:`(z,2np)`."""

    N_3N_P = Reaction(42)
    """Production of three neutrons and a proton, :math:`(z,3np)`."""

    N_N_2P = Reaction(44)
    """Production of a neutron and two protons, :math:`(z,n2p)`."""

    N_N_P_ALPHA = Reaction(45)
    r"""Production of a neutron, a proton, and an alpha particle, :math:`(z,np\alpha)`.
    """

    N_2ALPHA = Reaction(108)
    r"""Production of two alpha particles, :math:`(z,2\alpha)`."""

    N_3ALPHA = Reaction(109)
    r"""Production of three alpha particles, :math:`(z,3\alpha)`."""

    N_2P = Reaction(111)
    """Production of two protons, :math:`(z,2p)`."""

    N_P_ALPHA = Reaction(112)
    r"""Production of a proton and an alpha particle, :math:`(z,p\alpha)`."""

    N_T_2ALPHA = Reaction(113)
    r"""Production of a triton and two alpha particles, :math:`(z,t2\alpha)`."""

    N_D_2ALPHA = Reaction(114)
    r"""Production of a deuteron and two alpha particles, :math:`(z,d2\alpha)`."""

    N_P_D = Reaction(115)
    """Production of a proton and a deuteron, :math:`(z,pd)`."""

    N_P_T = Reaction(116)
    """Production of a proton and a triton, :math:`(z,pt)`."""

    N_D_ALPHA = Reaction(117)
    r"""Production of a deuteron and an alpha particle, :math:`(z,d\alpha)`."""

    # Resonance-parameter data (File 2); incident neutrons only.
    RESONANCE_PARAMETERS = Reaction(151)
    r"""Resonance parameters, :math:`(n,\mathrm{RES})`, used to calculate cross sections
    at different temperatures in the resolved and unresolved energy ranges.
    """

    # High-energy multi-particle-emission open channels, allocated to cover
    # all reaction channels (within +/-10 mb) up to 60 MeV incident energy.
    N_5N = Reaction(152)
    """Production of five neutrons, :math:`(z,5n)`."""

    N_6N = Reaction(153)
    """Production of six neutrons, :math:`(z,6n)`."""

    N_2N_T = Reaction(154)
    """Production of two neutrons and a triton, :math:`(z,2nt)`."""

    N_T_ALPHA = Reaction(155)
    r"""Production of a triton and an alpha particle, :math:`(z,t\alpha)`."""

    N_4N_P = Reaction(156)
    """Production of four neutrons and a proton, :math:`(z,4np)`."""

    N_3N_D = Reaction(157)
    """Production of three neutrons and a deuteron, :math:`(z,3nd)`."""

    N_N_D_ALPHA = Reaction(158)
    r"""Production of a neutron, a deuteron, and an alpha particle,
    :math:`(z,nd\alpha)`.
    """

    N_2N_P_ALPHA = Reaction(159)
    r"""Production of two neutrons, a proton, and an alpha particle,
    :math:`(z,2np\alpha)`.
    """

    N_7N = Reaction(160)
    """Production of seven neutrons, :math:`(z,7n)`."""

    N_8N = Reaction(161)
    """Production of eight neutrons, :math:`(z,8n)`."""

    N_5N_P = Reaction(162)
    """Production of five neutrons and a proton, :math:`(z,5np)`."""

    N_6N_P = Reaction(163)
    """Production of six neutrons and a proton, :math:`(z,6np)`."""

    N_7N_P = Reaction(164)
    """Production of seven neutrons and a proton, :math:`(z,7np)`."""

    N_4N_ALPHA = Reaction(165)
    r"""Production of four neutrons and an alpha particle, :math:`(z,4n\alpha)`."""

    N_5N_ALPHA = Reaction(166)
    r"""Production of five neutrons and an alpha particle, :math:`(z,5n\alpha)`."""

    N_6N_ALPHA = Reaction(167)
    r"""Production of six neutrons and an alpha particle, :math:`(z,6n\alpha)`."""

    N_7N_ALPHA = Reaction(168)
    r"""Production of seven neutrons and an alpha particle, :math:`(z,7n\alpha)`."""

    N_4N_D = Reaction(169)
    """Production of four neutrons and a deuteron, :math:`(z,4nd)`."""

    N_5N_D = Reaction(170)
    """Production of five neutrons and a deuteron, :math:`(z,5nd)`."""

    N_6N_D = Reaction(171)
    """Production of six neutrons and a deuteron, :math:`(z,6nd)`."""

    N_3N_T = Reaction(172)
    """Production of three neutrons and a triton, :math:`(z,3nt)`."""

    N_4N_T = Reaction(173)
    """Production of four neutrons and a triton, :math:`(z,4nt)`."""

    N_5N_T = Reaction(174)
    """Production of five neutrons and a triton, :math:`(z,5nt)`."""

    N_6N_T = Reaction(175)
    """Production of six neutrons and a triton, :math:`(z,6nt)`."""

    N_2N_HE3 = Reaction(176)
    r"""Production of two neutrons and a helion, :math:`(z,2n{}^3\mathrm{He})`."""

    N_3N_HE3 = Reaction(177)
    r"""Production of three neutrons and a helion, :math:`(z,3n{}^3\mathrm{He})`."""

    N_4N_HE3 = Reaction(178)
    r"""Production of four neutrons and a helion, :math:`(z,4n{}^3\mathrm{He})`."""

    N_3N_2P = Reaction(179)
    """Production of three neutrons and two protons, :math:`(z,3n2p)`."""

    N_3N_2ALPHA = Reaction(180)
    r"""Production of three neutrons and two alpha particles, :math:`(z,3n2\alpha)`."""

    N_3N_P_ALPHA = Reaction(181)
    r"""Production of three neutrons, a proton, and an alpha particle,
    :math:`(z,3np\alpha)`.
    """

    N_D_T = Reaction(182)
    """Production of a deuteron and a triton, :math:`(z,dt)`."""

    N_N_P_D = Reaction(183)
    """Production of a neutron, a proton, and a deuteron, :math:`(z,npd)`."""

    N_N_P_T = Reaction(184)
    """Production of a neutron, a proton, and a triton, :math:`(z,npt)`."""

    N_N_D_T = Reaction(185)
    """Production of a neutron, a deuteron, and a triton, :math:`(z,ndt)`."""

    N_N_P_HE3 = Reaction(186)
    r"""Production of a neutron, a proton, and a helion, :math:`(z,np{}^3\mathrm{He})`.
    """

    N_N_D_HE3 = Reaction(187)
    r"""Production of a neutron, a deuteron, and a helion,
    :math:`(z,nd{}^3\mathrm{He})`.
    """

    N_N_T_HE3 = Reaction(188)
    r"""Production of a neutron, a triton, and a helion, :math:`(z,nt{}^3\mathrm{He})`.
    """

    N_N_T_ALPHA = Reaction(189)
    r"""Production of a neutron, a triton, and an alpha particle, :math:`(z,nt\alpha)`.
    """

    N_2N_2P = Reaction(190)
    """Production of two neutrons and two protons, :math:`(z,2n2p)`."""

    N_P_HE3 = Reaction(191)
    r"""Production of a proton and a helion, :math:`(z,p{}^3\mathrm{He})`."""

    N_D_HE3 = Reaction(192)
    r"""Production of a deuteron and a helion, :math:`(z,d{}^3\mathrm{He})`."""

    N_HE3_ALPHA = Reaction(193)
    r"""Production of a helion and an alpha particle, :math:`(z,{}^3\mathrm{He}\alpha)`.
    """

    N_4N_2P = Reaction(194)
    """Production of four neutrons and two protons, :math:`(z,4n2p)`."""

    N_4N_2ALPHA = Reaction(195)
    r"""Production of four neutrons and two alpha particles, :math:`(z,4n2\alpha)`."""

    N_4N_P_ALPHA = Reaction(196)
    r"""Production of four neutrons, a proton, and an alpha particle,
    :math:`(z,4np\alpha)`.
    """

    N_3P = Reaction(197)
    """Production of three protons, :math:`(z,3p)`."""

    N_N_3P = Reaction(198)
    """Production of a neutron and three protons, :math:`(z,n3p)`."""

    N_3N_2P_ALPHA = Reaction(199)
    r"""Production of three neutrons, two protons, and an alpha particle,
    :math:`(z,3n2p\alpha)`.
    """

    N_5N_2P = Reaction(200)
    """Production of five neutrons and two protons, :math:`(z,5n2p)`."""

    # Redundant total-particle-production cross sections (derived files).
    TOTAL_NEUTRON_PRODUCTION = Reaction(201)
    """Total neutron production, :math:`(z,Xn)`."""

    TOTAL_GAMMA_PRODUCTION = Reaction(202)
    r"""Total gamma-ray production, :math:`(z,X\gamma)`."""

    TOTAL_PROTON_PRODUCTION = Reaction(203)
    """Total proton production, :math:`(z,Xp)`."""

    TOTAL_DEUTERON_PRODUCTION = Reaction(204)
    """Total deuteron production, :math:`(z,Xd)`."""

    TOTAL_TRITON_PRODUCTION = Reaction(205)
    """Total triton production, :math:`(z,Xt)`."""

    TOTAL_HE3_PRODUCTION = Reaction(206)
    r"""Total helion production, :math:`(z,X{}^3\mathrm{He})`."""

    TOTAL_ALPHA_PRODUCTION = Reaction(207)
    r"""Total alpha particle production, :math:`(z,X\alpha)`."""

    TOTAL_PI_PLUS_PRODUCTION = Reaction(208)
    r"""Total positive pion production, :math:`(z,X\pi^+)`."""

    TOTAL_PI_ZERO_PRODUCTION = Reaction(209)
    r"""Total neutral pion production, :math:`(z,X\pi^0)`."""

    TOTAL_PI_MINUS_PRODUCTION = Reaction(210)
    r"""Total negative pion production, :math:`(z,X\pi^-)`."""

    TOTAL_MU_PLUS_PRODUCTION = Reaction(211)
    r"""Total positive muon production, :math:`(z,X\mu^+)`."""

    TOTAL_MU_MINUS_PRODUCTION = Reaction(212)
    r"""Total negative muon production, :math:`(z,X\mu^-)`."""

    TOTAL_KAON_PLUS_PRODUCTION = Reaction(213)
    """Total positive kaon production, :math:`(z,XK^+)`."""

    TOTAL_KAON_ZERO_LONG_PRODUCTION = Reaction(214)
    """Total long-lived neutral kaon production, :math:`(z,XK^0_L)`."""

    TOTAL_KAON_ZERO_SHORT_PRODUCTION = Reaction(215)
    """Total short-lived neutral kaon production, :math:`(z,XK^0_S)`."""

    TOTAL_KAON_MINUS_PRODUCTION = Reaction(216)
    """Total negative kaon production, :math:`(z,XK^-)`."""

    TOTAL_ANTIPROTON_PRODUCTION = Reaction(217)
    r"""Total antiproton production, :math:`(z,X\bar{p})`."""

    TOTAL_ANTINEUTRON_PRODUCTION = Reaction(218)
    r"""Total antineutron production, :math:`(z,X\bar{n})`."""

    # Elastic-scattering slowing-down moments (derived files only).
    AVERAGE_COSINE_ELASTIC = Reaction(251)
    """Average cosine of the scattering angle in the laboratory system, for elastic
    scattering of neutrons.
    """

    AVERAGE_LOG_ENERGY_DECREMENT_ELASTIC = Reaction(252)
    """Average logarithmic energy decrement, for elastic scattering of neutrons."""

    AVERAGE_ENERGY_DECREMENT_RATIO_ELASTIC = Reaction(253)
    """The average of the square of the logarithmic energy decrement divided by twice
    the average logarithmic energy decrement, for elastic scattering of neutrons.
    """

    FISSION_YIELD_INDEPENDENT = Reaction(454)
    """Independent fission product yields."""

    NU_DELAYED = Reaction(455)
    """Average number of delayed neutrons released per fission."""

    NU_PROMPT = Reaction(456)
    """Average number of prompt neutrons released per fission."""

    RADIOACTIVE_DECAY_DATA = Reaction(457)
    """Radioactive decay data, such as the decay constant."""

    FISSION_ENERGY_RELEASE = Reaction(458)
    """Energy release in fission for incident neutrons."""

    FISSION_YIELD_CUMULATIVE = Reaction(459)
    """Cumulative fission product yields."""

    DELAYED_FISSION_PHOTONS = Reaction(460)
    """Delayed fission photons."""

    # Photo-/electro-atomic interaction data (incident photons/electrons
    # only, never incident neutrons; kept plainly-named for that reason).
    TOTAL_CHARGED_PARTICLE_STOPPING_POWER = Reaction(500)
    """Total charged-particle stopping power."""

    TOTAL_ATOMIC_INTERACTION = Reaction(501)
    """Total photo- or electro-atomic interaction."""

    PHOTON_COHERENT_SCATTERING = Reaction(502)
    """Photon coherent scattering."""

    PHOTON_INCOHERENT_SCATTERING = Reaction(504)
    """Photon incoherent scattering."""

    IMAGINARY_SCATTERING_FACTOR = Reaction(505)
    """Imaginary scattering factor."""

    REAL_SCATTERING_FACTOR = Reaction(506)
    """Real scattering factor."""

    PAIR_PRODUCTION_ELECTRON_FIELD = Reaction(515)
    """Pair production in the field of an electron."""

    PAIR_PRODUCTION_TOTAL = Reaction(516)
    """Total pair production; the sum of MT 515 and 517."""

    PAIR_PRODUCTION_NUCLEAR_FIELD = Reaction(517)
    """Pair production in the field of the nucleus."""

    IONIZATION_TOTAL = Reaction(522)
    """Ionization, the sum over all subshells; the sum of MT 534–572."""

    PHOTOEXCITATION = Reaction(523)
    """Photo-excitation cross section."""

    LARGE_ANGLE_SCATTERING = Reaction(525)
    """Large-angle electron scattering."""

    TOTAL_ELECTRO_ATOMIC_SCATTERING = Reaction(526)
    """Total electro-atomic scattering."""

    ELECTRO_ATOMIC_BREMSSTRAHLUNG = Reaction(527)
    """Electro-atomic bremsstrahlung."""

    ELECTRO_ATOMIC_EXCITATION = Reaction(528)
    """Electro-atomic excitation cross section."""

    ATOMIC_RELAXATION_DATA = Reaction(533)
    """Atomic relaxation data, such as fluorescence and Auger transitions."""

    # Atomic-subshell photoelectric/electro-atomic cross sections.
    SUBSHELL_K = Reaction(534)
    r"""Photoelectric or electro-atomic cross section of the K (1s\ :sub:`1/2`)
    subshell.
    """

    SUBSHELL_L1 = Reaction(535)
    r"""Photoelectric or electro-atomic cross section of the L1 (2s\ :sub:`1/2`)
    subshell.
    """

    SUBSHELL_L2 = Reaction(536)
    r"""Photoelectric or electro-atomic cross section of the L2 (2p\ :sub:`1/2`)
    subshell.
    """

    SUBSHELL_L3 = Reaction(537)
    r"""Photoelectric or electro-atomic cross section of the L3 (2p\ :sub:`3/2`)
    subshell.
    """

    SUBSHELL_M1 = Reaction(538)
    r"""Photoelectric or electro-atomic cross section of the M1 (3s\ :sub:`1/2`)
    subshell.
    """

    SUBSHELL_M2 = Reaction(539)
    r"""Photoelectric or electro-atomic cross section of the M2 (3p\ :sub:`1/2`)
    subshell.
    """

    SUBSHELL_M3 = Reaction(540)
    r"""Photoelectric or electro-atomic cross section of the M3 (3p\ :sub:`3/2`)
    subshell.
    """

    SUBSHELL_M4 = Reaction(541)
    r"""Photoelectric or electro-atomic cross section of the M4 (3d\ :sub:`3/2`)
    subshell.
    """

    SUBSHELL_M5 = Reaction(542)
    r"""Photoelectric or electro-atomic cross section of the M5 (3d\ :sub:`5/2`)
    subshell.
    """

    SUBSHELL_N1 = Reaction(543)
    r"""Photoelectric or electro-atomic cross section of the N1 (4s\ :sub:`1/2`)
    subshell.
    """

    SUBSHELL_N2 = Reaction(544)
    r"""Photoelectric or electro-atomic cross section of the N2 (4p\ :sub:`1/2`)
    subshell.
    """

    SUBSHELL_N3 = Reaction(545)
    r"""Photoelectric or electro-atomic cross section of the N3 (4p\ :sub:`3/2`)
    subshell.
    """

    SUBSHELL_N4 = Reaction(546)
    r"""Photoelectric or electro-atomic cross section of the N4 (4d\ :sub:`3/2`)
    subshell.
    """

    SUBSHELL_N5 = Reaction(547)
    r"""Photoelectric or electro-atomic cross section of the N5 (4d\ :sub:`5/2`)
    subshell.
    """

    SUBSHELL_N6 = Reaction(548)
    r"""Photoelectric or electro-atomic cross section of the N6 (4f\ :sub:`5/2`)
    subshell.
    """

    SUBSHELL_N7 = Reaction(549)
    r"""Photoelectric or electro-atomic cross section of the N7 (4f\ :sub:`7/2`)
    subshell.
    """

    SUBSHELL_O1 = Reaction(550)
    r"""Photoelectric or electro-atomic cross section of the O1 (5s\ :sub:`1/2`)
    subshell.
    """

    SUBSHELL_O2 = Reaction(551)
    r"""Photoelectric or electro-atomic cross section of the O2 (5p\ :sub:`1/2`)
    subshell.
    """

    SUBSHELL_O3 = Reaction(552)
    r"""Photoelectric or electro-atomic cross section of the O3 (5p\ :sub:`3/2`)
    subshell.
    """

    SUBSHELL_O4 = Reaction(553)
    r"""Photoelectric or electro-atomic cross section of the O4 (5d\ :sub:`3/2`)
    subshell.
    """

    SUBSHELL_O5 = Reaction(554)
    r"""Photoelectric or electro-atomic cross section of the O5 (5d\ :sub:`5/2`)
    subshell.
    """

    SUBSHELL_O6 = Reaction(555)
    r"""Photoelectric or electro-atomic cross section of the O6 (5f\ :sub:`5/2`)
    subshell.
    """

    SUBSHELL_O7 = Reaction(556)
    r"""Photoelectric or electro-atomic cross section of the O7 (5f\ :sub:`7/2`)
    subshell.
    """

    SUBSHELL_O8 = Reaction(557)
    r"""Photoelectric or electro-atomic cross section of the O8 (5g\ :sub:`7/2`)
    subshell.
    """

    SUBSHELL_O9 = Reaction(558)
    r"""Photoelectric or electro-atomic cross section of the O9 (5g\ :sub:`9/2`)
    subshell.
    """

    SUBSHELL_P1 = Reaction(559)
    r"""Photoelectric or electro-atomic cross section of the P1 (6s\ :sub:`1/2`)
    subshell.
    """

    SUBSHELL_P2 = Reaction(560)
    r"""Photoelectric or electro-atomic cross section of the P2 (6p\ :sub:`1/2`)
    subshell.
    """

    SUBSHELL_P3 = Reaction(561)
    r"""Photoelectric or electro-atomic cross section of the P3 (6p\ :sub:`3/2`)
    subshell.
    """

    SUBSHELL_P4 = Reaction(562)
    r"""Photoelectric or electro-atomic cross section of the P4 (6d\ :sub:`3/2`)
    subshell.
    """

    SUBSHELL_P5 = Reaction(563)
    r"""Photoelectric or electro-atomic cross section of the P5 (6d\ :sub:`5/2`)
    subshell.
    """

    SUBSHELL_P6 = Reaction(564)
    r"""Photoelectric or electro-atomic cross section of the P6 (6f\ :sub:`5/2`)
    subshell.
    """

    SUBSHELL_P7 = Reaction(565)
    r"""Photoelectric or electro-atomic cross section of the P7 (6f\ :sub:`7/2`)
    subshell.
    """

    SUBSHELL_P8 = Reaction(566)
    r"""Photoelectric or electro-atomic cross section of the P8 (6g\ :sub:`7/2`)
    subshell.
    """

    SUBSHELL_P9 = Reaction(567)
    r"""Photoelectric or electro-atomic cross section of the P9 (6g\ :sub:`9/2`)
    subshell.
    """

    SUBSHELL_P10 = Reaction(568)
    r"""Photoelectric or electro-atomic cross section of the P10 (6h\ :sub:`9/2`)
    subshell.
    """

    SUBSHELL_P11 = Reaction(569)
    r"""Photoelectric or electro-atomic cross section of the P11 (6h\ :sub:`11/2`)
    subshell.
    """

    SUBSHELL_Q1 = Reaction(570)
    r"""Photoelectric or electro-atomic cross section of the Q1 (7s\ :sub:`1/2`)
    subshell.
    """

    SUBSHELL_Q2 = Reaction(571)
    r"""Photoelectric or electro-atomic cross section of the Q2 (7p\ :sub:`1/2`)
    subshell.
    """

    SUBSHELL_Q3 = Reaction(572)
    r"""Photoelectric or electro-atomic cross section of the Q3 (7p\ :sub:`3/2`)
    subshell.
    """

    # (n,n') to individual discrete excited levels of the residual nucleus,
    # and the continuum remainder; sum to Reaction.INELASTIC_SCATTER (MT 4).
    # No L00/MT 50 (ground state) for incident neutrons -- that's elastic
    # scattering, Reaction.ELASTIC.
    INELASTIC_SCATTER_L01 = Reaction(51)
    """Production of a neutron, leaving the residual nucleus in the 1st excited state,
    :math:`(z,n_{1})`.
    """

    INELASTIC_SCATTER_L02 = Reaction(52)
    """Production of a neutron, leaving the residual nucleus in the 2nd excited state,
    :math:`(z,n_{2})`.
    """

    INELASTIC_SCATTER_L03 = Reaction(53)
    """Production of a neutron, leaving the residual nucleus in the 3rd excited state,
    :math:`(z,n_{3})`.
    """

    INELASTIC_SCATTER_L04 = Reaction(54)
    """Production of a neutron, leaving the residual nucleus in the 4th excited state,
    :math:`(z,n_{4})`.
    """

    INELASTIC_SCATTER_L05 = Reaction(55)
    """Production of a neutron, leaving the residual nucleus in the 5th excited state,
    :math:`(z,n_{5})`.
    """

    INELASTIC_SCATTER_L06 = Reaction(56)
    """Production of a neutron, leaving the residual nucleus in the 6th excited state,
    :math:`(z,n_{6})`.
    """

    INELASTIC_SCATTER_L07 = Reaction(57)
    """Production of a neutron, leaving the residual nucleus in the 7th excited state,
    :math:`(z,n_{7})`.
    """

    INELASTIC_SCATTER_L08 = Reaction(58)
    """Production of a neutron, leaving the residual nucleus in the 8th excited state,
    :math:`(z,n_{8})`.
    """

    INELASTIC_SCATTER_L09 = Reaction(59)
    """Production of a neutron, leaving the residual nucleus in the 9th excited state,
    :math:`(z,n_{9})`.
    """

    INELASTIC_SCATTER_L10 = Reaction(60)
    """Production of a neutron, leaving the residual nucleus in the 10th excited state,
    :math:`(z,n_{10})`.
    """

    INELASTIC_SCATTER_L11 = Reaction(61)
    """Production of a neutron, leaving the residual nucleus in the 11th excited state,
    :math:`(z,n_{11})`.
    """

    INELASTIC_SCATTER_L12 = Reaction(62)
    """Production of a neutron, leaving the residual nucleus in the 12th excited state,
    :math:`(z,n_{12})`.
    """

    INELASTIC_SCATTER_L13 = Reaction(63)
    """Production of a neutron, leaving the residual nucleus in the 13th excited state,
    :math:`(z,n_{13})`.
    """

    INELASTIC_SCATTER_L14 = Reaction(64)
    """Production of a neutron, leaving the residual nucleus in the 14th excited state,
    :math:`(z,n_{14})`.
    """

    INELASTIC_SCATTER_L15 = Reaction(65)
    """Production of a neutron, leaving the residual nucleus in the 15th excited state,
    :math:`(z,n_{15})`.
    """

    INELASTIC_SCATTER_L16 = Reaction(66)
    """Production of a neutron, leaving the residual nucleus in the 16th excited state,
    :math:`(z,n_{16})`.
    """

    INELASTIC_SCATTER_L17 = Reaction(67)
    """Production of a neutron, leaving the residual nucleus in the 17th excited state,
    :math:`(z,n_{17})`.
    """

    INELASTIC_SCATTER_L18 = Reaction(68)
    """Production of a neutron, leaving the residual nucleus in the 18th excited state,
    :math:`(z,n_{18})`.
    """

    INELASTIC_SCATTER_L19 = Reaction(69)
    """Production of a neutron, leaving the residual nucleus in the 19th excited state,
    :math:`(z,n_{19})`.
    """

    INELASTIC_SCATTER_L20 = Reaction(70)
    """Production of a neutron, leaving the residual nucleus in the 20th excited state,
    :math:`(z,n_{20})`.
    """

    INELASTIC_SCATTER_L21 = Reaction(71)
    """Production of a neutron, leaving the residual nucleus in the 21st excited state,
    :math:`(z,n_{21})`.
    """

    INELASTIC_SCATTER_L22 = Reaction(72)
    """Production of a neutron, leaving the residual nucleus in the 22nd excited state,
    :math:`(z,n_{22})`.
    """

    INELASTIC_SCATTER_L23 = Reaction(73)
    """Production of a neutron, leaving the residual nucleus in the 23rd excited state,
    :math:`(z,n_{23})`.
    """

    INELASTIC_SCATTER_L24 = Reaction(74)
    """Production of a neutron, leaving the residual nucleus in the 24th excited state,
    :math:`(z,n_{24})`.
    """

    INELASTIC_SCATTER_L25 = Reaction(75)
    """Production of a neutron, leaving the residual nucleus in the 25th excited state,
    :math:`(z,n_{25})`.
    """

    INELASTIC_SCATTER_L26 = Reaction(76)
    """Production of a neutron, leaving the residual nucleus in the 26th excited state,
    :math:`(z,n_{26})`.
    """

    INELASTIC_SCATTER_L27 = Reaction(77)
    """Production of a neutron, leaving the residual nucleus in the 27th excited state,
    :math:`(z,n_{27})`.
    """

    INELASTIC_SCATTER_L28 = Reaction(78)
    """Production of a neutron, leaving the residual nucleus in the 28th excited state,
    :math:`(z,n_{28})`.
    """

    INELASTIC_SCATTER_L29 = Reaction(79)
    """Production of a neutron, leaving the residual nucleus in the 29th excited state,
    :math:`(z,n_{29})`.
    """

    INELASTIC_SCATTER_L30 = Reaction(80)
    """Production of a neutron, leaving the residual nucleus in the 30th excited state,
    :math:`(z,n_{30})`.
    """

    INELASTIC_SCATTER_L31 = Reaction(81)
    """Production of a neutron, leaving the residual nucleus in the 31st excited state,
    :math:`(z,n_{31})`.
    """

    INELASTIC_SCATTER_L32 = Reaction(82)
    """Production of a neutron, leaving the residual nucleus in the 32nd excited state,
    :math:`(z,n_{32})`.
    """

    INELASTIC_SCATTER_L33 = Reaction(83)
    """Production of a neutron, leaving the residual nucleus in the 33rd excited state,
    :math:`(z,n_{33})`.
    """

    INELASTIC_SCATTER_L34 = Reaction(84)
    """Production of a neutron, leaving the residual nucleus in the 34th excited state,
    :math:`(z,n_{34})`.
    """

    INELASTIC_SCATTER_L35 = Reaction(85)
    """Production of a neutron, leaving the residual nucleus in the 35th excited state,
    :math:`(z,n_{35})`.
    """

    INELASTIC_SCATTER_L36 = Reaction(86)
    """Production of a neutron, leaving the residual nucleus in the 36th excited state,
    :math:`(z,n_{36})`.
    """

    INELASTIC_SCATTER_L37 = Reaction(87)
    """Production of a neutron, leaving the residual nucleus in the 37th excited state,
    :math:`(z,n_{37})`.
    """

    INELASTIC_SCATTER_L38 = Reaction(88)
    """Production of a neutron, leaving the residual nucleus in the 38th excited state,
    :math:`(z,n_{38})`.
    """

    INELASTIC_SCATTER_L39 = Reaction(89)
    """Production of a neutron, leaving the residual nucleus in the 39th excited state,
    :math:`(z,n_{39})`.
    """

    INELASTIC_SCATTER_L40 = Reaction(90)
    """Production of a neutron, leaving the residual nucleus in the 40th excited state,
    :math:`(z,n_{40})`.
    """

    INELASTIC_SCATTER_CONTINUUM = Reaction(91)
    """Production of a neutron in the continuum, not included in the discrete levels,
    :math:`(z,n_c)`.
    """

    # (n,p) to individual discrete levels (L00 = ground state) and the
    # continuum remainder; sum to Reaction.N_P (MT 103).
    N_P_L00 = Reaction(600)
    """Production of a proton, leaving the residual nucleus in the ground state,
    :math:`(z,p_0)`.
    """

    N_P_L01 = Reaction(601)
    """Production of a proton, leaving the residual nucleus in the 1st excited state,
    :math:`(z,p_{1})`.
    """

    N_P_L02 = Reaction(602)
    """Production of a proton, leaving the residual nucleus in the 2nd excited state,
    :math:`(z,p_{2})`.
    """

    N_P_L03 = Reaction(603)
    """Production of a proton, leaving the residual nucleus in the 3rd excited state,
    :math:`(z,p_{3})`.
    """

    N_P_L04 = Reaction(604)
    """Production of a proton, leaving the residual nucleus in the 4th excited state,
    :math:`(z,p_{4})`.
    """

    N_P_L05 = Reaction(605)
    """Production of a proton, leaving the residual nucleus in the 5th excited state,
    :math:`(z,p_{5})`.
    """

    N_P_L06 = Reaction(606)
    """Production of a proton, leaving the residual nucleus in the 6th excited state,
    :math:`(z,p_{6})`.
    """

    N_P_L07 = Reaction(607)
    """Production of a proton, leaving the residual nucleus in the 7th excited state,
    :math:`(z,p_{7})`.
    """

    N_P_L08 = Reaction(608)
    """Production of a proton, leaving the residual nucleus in the 8th excited state,
    :math:`(z,p_{8})`.
    """

    N_P_L09 = Reaction(609)
    """Production of a proton, leaving the residual nucleus in the 9th excited state,
    :math:`(z,p_{9})`.
    """

    N_P_L10 = Reaction(610)
    """Production of a proton, leaving the residual nucleus in the 10th excited state,
    :math:`(z,p_{10})`.
    """

    N_P_L11 = Reaction(611)
    """Production of a proton, leaving the residual nucleus in the 11th excited state,
    :math:`(z,p_{11})`.
    """

    N_P_L12 = Reaction(612)
    """Production of a proton, leaving the residual nucleus in the 12th excited state,
    :math:`(z,p_{12})`.
    """

    N_P_L13 = Reaction(613)
    """Production of a proton, leaving the residual nucleus in the 13th excited state,
    :math:`(z,p_{13})`.
    """

    N_P_L14 = Reaction(614)
    """Production of a proton, leaving the residual nucleus in the 14th excited state,
    :math:`(z,p_{14})`.
    """

    N_P_L15 = Reaction(615)
    """Production of a proton, leaving the residual nucleus in the 15th excited state,
    :math:`(z,p_{15})`.
    """

    N_P_L16 = Reaction(616)
    """Production of a proton, leaving the residual nucleus in the 16th excited state,
    :math:`(z,p_{16})`.
    """

    N_P_L17 = Reaction(617)
    """Production of a proton, leaving the residual nucleus in the 17th excited state,
    :math:`(z,p_{17})`.
    """

    N_P_L18 = Reaction(618)
    """Production of a proton, leaving the residual nucleus in the 18th excited state,
    :math:`(z,p_{18})`.
    """

    N_P_L19 = Reaction(619)
    """Production of a proton, leaving the residual nucleus in the 19th excited state,
    :math:`(z,p_{19})`.
    """

    N_P_L20 = Reaction(620)
    """Production of a proton, leaving the residual nucleus in the 20th excited state,
    :math:`(z,p_{20})`.
    """

    N_P_L21 = Reaction(621)
    """Production of a proton, leaving the residual nucleus in the 21st excited state,
    :math:`(z,p_{21})`.
    """

    N_P_L22 = Reaction(622)
    """Production of a proton, leaving the residual nucleus in the 22nd excited state,
    :math:`(z,p_{22})`.
    """

    N_P_L23 = Reaction(623)
    """Production of a proton, leaving the residual nucleus in the 23rd excited state,
    :math:`(z,p_{23})`.
    """

    N_P_L24 = Reaction(624)
    """Production of a proton, leaving the residual nucleus in the 24th excited state,
    :math:`(z,p_{24})`.
    """

    N_P_L25 = Reaction(625)
    """Production of a proton, leaving the residual nucleus in the 25th excited state,
    :math:`(z,p_{25})`.
    """

    N_P_L26 = Reaction(626)
    """Production of a proton, leaving the residual nucleus in the 26th excited state,
    :math:`(z,p_{26})`.
    """

    N_P_L27 = Reaction(627)
    """Production of a proton, leaving the residual nucleus in the 27th excited state,
    :math:`(z,p_{27})`.
    """

    N_P_L28 = Reaction(628)
    """Production of a proton, leaving the residual nucleus in the 28th excited state,
    :math:`(z,p_{28})`.
    """

    N_P_L29 = Reaction(629)
    """Production of a proton, leaving the residual nucleus in the 29th excited state,
    :math:`(z,p_{29})`.
    """

    N_P_L30 = Reaction(630)
    """Production of a proton, leaving the residual nucleus in the 30th excited state,
    :math:`(z,p_{30})`.
    """

    N_P_L31 = Reaction(631)
    """Production of a proton, leaving the residual nucleus in the 31st excited state,
    :math:`(z,p_{31})`.
    """

    N_P_L32 = Reaction(632)
    """Production of a proton, leaving the residual nucleus in the 32nd excited state,
    :math:`(z,p_{32})`.
    """

    N_P_L33 = Reaction(633)
    """Production of a proton, leaving the residual nucleus in the 33rd excited state,
    :math:`(z,p_{33})`.
    """

    N_P_L34 = Reaction(634)
    """Production of a proton, leaving the residual nucleus in the 34th excited state,
    :math:`(z,p_{34})`.
    """

    N_P_L35 = Reaction(635)
    """Production of a proton, leaving the residual nucleus in the 35th excited state,
    :math:`(z,p_{35})`.
    """

    N_P_L36 = Reaction(636)
    """Production of a proton, leaving the residual nucleus in the 36th excited state,
    :math:`(z,p_{36})`.
    """

    N_P_L37 = Reaction(637)
    """Production of a proton, leaving the residual nucleus in the 37th excited state,
    :math:`(z,p_{37})`.
    """

    N_P_L38 = Reaction(638)
    """Production of a proton, leaving the residual nucleus in the 38th excited state,
    :math:`(z,p_{38})`.
    """

    N_P_L39 = Reaction(639)
    """Production of a proton, leaving the residual nucleus in the 39th excited state,
    :math:`(z,p_{39})`.
    """

    N_P_L40 = Reaction(640)
    """Production of a proton, leaving the residual nucleus in the 40th excited state,
    :math:`(z,p_{40})`.
    """

    N_P_L41 = Reaction(641)
    """Production of a proton, leaving the residual nucleus in the 41st excited state,
    :math:`(z,p_{41})`.
    """

    N_P_L42 = Reaction(642)
    """Production of a proton, leaving the residual nucleus in the 42nd excited state,
    :math:`(z,p_{42})`.
    """

    N_P_L43 = Reaction(643)
    """Production of a proton, leaving the residual nucleus in the 43rd excited state,
    :math:`(z,p_{43})`.
    """

    N_P_L44 = Reaction(644)
    """Production of a proton, leaving the residual nucleus in the 44th excited state,
    :math:`(z,p_{44})`.
    """

    N_P_L45 = Reaction(645)
    """Production of a proton, leaving the residual nucleus in the 45th excited state,
    :math:`(z,p_{45})`.
    """

    N_P_L46 = Reaction(646)
    """Production of a proton, leaving the residual nucleus in the 46th excited state,
    :math:`(z,p_{46})`.
    """

    N_P_L47 = Reaction(647)
    """Production of a proton, leaving the residual nucleus in the 47th excited state,
    :math:`(z,p_{47})`.
    """

    N_P_L48 = Reaction(648)
    """Production of a proton, leaving the residual nucleus in the 48th excited state,
    :math:`(z,p_{48})`.
    """

    N_P_CONTINUUM = Reaction(649)
    """Production of a proton in the continuum, not included in the discrete levels,
    :math:`(z,p_c)`.
    """

    # (n,d) to individual discrete levels (L00 = ground state) and the
    # continuum remainder; sum to Reaction.N_D (MT 104).
    N_D_L00 = Reaction(650)
    """Production of a deuteron, leaving the residual nucleus in the ground state,
    :math:`(z,d_0)`.
    """

    N_D_L01 = Reaction(651)
    """Production of a deuteron, leaving the residual nucleus in the 1st excited state,
    :math:`(z,d_{1})`.
    """

    N_D_L02 = Reaction(652)
    """Production of a deuteron, leaving the residual nucleus in the 2nd excited state,
    :math:`(z,d_{2})`.
    """

    N_D_L03 = Reaction(653)
    """Production of a deuteron, leaving the residual nucleus in the 3rd excited state,
    :math:`(z,d_{3})`.
    """

    N_D_L04 = Reaction(654)
    """Production of a deuteron, leaving the residual nucleus in the 4th excited state,
    :math:`(z,d_{4})`.
    """

    N_D_L05 = Reaction(655)
    """Production of a deuteron, leaving the residual nucleus in the 5th excited state,
    :math:`(z,d_{5})`.
    """

    N_D_L06 = Reaction(656)
    """Production of a deuteron, leaving the residual nucleus in the 6th excited state,
    :math:`(z,d_{6})`.
    """

    N_D_L07 = Reaction(657)
    """Production of a deuteron, leaving the residual nucleus in the 7th excited state,
    :math:`(z,d_{7})`.
    """

    N_D_L08 = Reaction(658)
    """Production of a deuteron, leaving the residual nucleus in the 8th excited state,
    :math:`(z,d_{8})`.
    """

    N_D_L09 = Reaction(659)
    """Production of a deuteron, leaving the residual nucleus in the 9th excited state,
    :math:`(z,d_{9})`.
    """

    N_D_L10 = Reaction(660)
    """Production of a deuteron, leaving the residual nucleus in the 10th excited state,
    :math:`(z,d_{10})`.
    """

    N_D_L11 = Reaction(661)
    """Production of a deuteron, leaving the residual nucleus in the 11th excited state,
    :math:`(z,d_{11})`.
    """

    N_D_L12 = Reaction(662)
    """Production of a deuteron, leaving the residual nucleus in the 12th excited state,
    :math:`(z,d_{12})`.
    """

    N_D_L13 = Reaction(663)
    """Production of a deuteron, leaving the residual nucleus in the 13th excited state,
    :math:`(z,d_{13})`.
    """

    N_D_L14 = Reaction(664)
    """Production of a deuteron, leaving the residual nucleus in the 14th excited state,
    :math:`(z,d_{14})`.
    """

    N_D_L15 = Reaction(665)
    """Production of a deuteron, leaving the residual nucleus in the 15th excited state,
    :math:`(z,d_{15})`.
    """

    N_D_L16 = Reaction(666)
    """Production of a deuteron, leaving the residual nucleus in the 16th excited state,
    :math:`(z,d_{16})`.
    """

    N_D_L17 = Reaction(667)
    """Production of a deuteron, leaving the residual nucleus in the 17th excited state,
    :math:`(z,d_{17})`.
    """

    N_D_L18 = Reaction(668)
    """Production of a deuteron, leaving the residual nucleus in the 18th excited state,
    :math:`(z,d_{18})`.
    """

    N_D_L19 = Reaction(669)
    """Production of a deuteron, leaving the residual nucleus in the 19th excited state,
    :math:`(z,d_{19})`.
    """

    N_D_L20 = Reaction(670)
    """Production of a deuteron, leaving the residual nucleus in the 20th excited state,
    :math:`(z,d_{20})`.
    """

    N_D_L21 = Reaction(671)
    """Production of a deuteron, leaving the residual nucleus in the 21st excited state,
    :math:`(z,d_{21})`.
    """

    N_D_L22 = Reaction(672)
    """Production of a deuteron, leaving the residual nucleus in the 22nd excited state,
    :math:`(z,d_{22})`.
    """

    N_D_L23 = Reaction(673)
    """Production of a deuteron, leaving the residual nucleus in the 23rd excited state,
    :math:`(z,d_{23})`.
    """

    N_D_L24 = Reaction(674)
    """Production of a deuteron, leaving the residual nucleus in the 24th excited state,
    :math:`(z,d_{24})`.
    """

    N_D_L25 = Reaction(675)
    """Production of a deuteron, leaving the residual nucleus in the 25th excited state,
    :math:`(z,d_{25})`.
    """

    N_D_L26 = Reaction(676)
    """Production of a deuteron, leaving the residual nucleus in the 26th excited state,
    :math:`(z,d_{26})`.
    """

    N_D_L27 = Reaction(677)
    """Production of a deuteron, leaving the residual nucleus in the 27th excited state,
    :math:`(z,d_{27})`.
    """

    N_D_L28 = Reaction(678)
    """Production of a deuteron, leaving the residual nucleus in the 28th excited state,
    :math:`(z,d_{28})`.
    """

    N_D_L29 = Reaction(679)
    """Production of a deuteron, leaving the residual nucleus in the 29th excited state,
    :math:`(z,d_{29})`.
    """

    N_D_L30 = Reaction(680)
    """Production of a deuteron, leaving the residual nucleus in the 30th excited state,
    :math:`(z,d_{30})`.
    """

    N_D_L31 = Reaction(681)
    """Production of a deuteron, leaving the residual nucleus in the 31st excited state,
    :math:`(z,d_{31})`.
    """

    N_D_L32 = Reaction(682)
    """Production of a deuteron, leaving the residual nucleus in the 32nd excited state,
    :math:`(z,d_{32})`.
    """

    N_D_L33 = Reaction(683)
    """Production of a deuteron, leaving the residual nucleus in the 33rd excited state,
    :math:`(z,d_{33})`.
    """

    N_D_L34 = Reaction(684)
    """Production of a deuteron, leaving the residual nucleus in the 34th excited state,
    :math:`(z,d_{34})`.
    """

    N_D_L35 = Reaction(685)
    """Production of a deuteron, leaving the residual nucleus in the 35th excited state,
    :math:`(z,d_{35})`.
    """

    N_D_L36 = Reaction(686)
    """Production of a deuteron, leaving the residual nucleus in the 36th excited state,
    :math:`(z,d_{36})`.
    """

    N_D_L37 = Reaction(687)
    """Production of a deuteron, leaving the residual nucleus in the 37th excited state,
    :math:`(z,d_{37})`.
    """

    N_D_L38 = Reaction(688)
    """Production of a deuteron, leaving the residual nucleus in the 38th excited state,
    :math:`(z,d_{38})`.
    """

    N_D_L39 = Reaction(689)
    """Production of a deuteron, leaving the residual nucleus in the 39th excited state,
    :math:`(z,d_{39})`.
    """

    N_D_L40 = Reaction(690)
    """Production of a deuteron, leaving the residual nucleus in the 40th excited state,
    :math:`(z,d_{40})`.
    """

    N_D_L41 = Reaction(691)
    """Production of a deuteron, leaving the residual nucleus in the 41st excited state,
    :math:`(z,d_{41})`.
    """

    N_D_L42 = Reaction(692)
    """Production of a deuteron, leaving the residual nucleus in the 42nd excited state,
    :math:`(z,d_{42})`.
    """

    N_D_L43 = Reaction(693)
    """Production of a deuteron, leaving the residual nucleus in the 43rd excited state,
    :math:`(z,d_{43})`.
    """

    N_D_L44 = Reaction(694)
    """Production of a deuteron, leaving the residual nucleus in the 44th excited state,
    :math:`(z,d_{44})`.
    """

    N_D_L45 = Reaction(695)
    """Production of a deuteron, leaving the residual nucleus in the 45th excited state,
    :math:`(z,d_{45})`.
    """

    N_D_L46 = Reaction(696)
    """Production of a deuteron, leaving the residual nucleus in the 46th excited state,
    :math:`(z,d_{46})`.
    """

    N_D_L47 = Reaction(697)
    """Production of a deuteron, leaving the residual nucleus in the 47th excited state,
    :math:`(z,d_{47})`.
    """

    N_D_L48 = Reaction(698)
    """Production of a deuteron, leaving the residual nucleus in the 48th excited state,
    :math:`(z,d_{48})`.
    """

    N_D_CONTINUUM = Reaction(699)
    """Production of a deuteron in the continuum, not included in the discrete levels,
    :math:`(z,d_c)`.
    """

    # (n,t) to individual discrete levels (L00 = ground state) and the
    # continuum remainder; sum to Reaction.N_T (MT 105).
    N_T_L00 = Reaction(700)
    """Production of a triton, leaving the residual nucleus in the ground state,
    :math:`(z,t_0)`.
    """

    N_T_L01 = Reaction(701)
    """Production of a triton, leaving the residual nucleus in the 1st excited state,
    :math:`(z,t_{1})`.
    """

    N_T_L02 = Reaction(702)
    """Production of a triton, leaving the residual nucleus in the 2nd excited state,
    :math:`(z,t_{2})`.
    """

    N_T_L03 = Reaction(703)
    """Production of a triton, leaving the residual nucleus in the 3rd excited state,
    :math:`(z,t_{3})`.
    """

    N_T_L04 = Reaction(704)
    """Production of a triton, leaving the residual nucleus in the 4th excited state,
    :math:`(z,t_{4})`.
    """

    N_T_L05 = Reaction(705)
    """Production of a triton, leaving the residual nucleus in the 5th excited state,
    :math:`(z,t_{5})`.
    """

    N_T_L06 = Reaction(706)
    """Production of a triton, leaving the residual nucleus in the 6th excited state,
    :math:`(z,t_{6})`.
    """

    N_T_L07 = Reaction(707)
    """Production of a triton, leaving the residual nucleus in the 7th excited state,
    :math:`(z,t_{7})`.
    """

    N_T_L08 = Reaction(708)
    """Production of a triton, leaving the residual nucleus in the 8th excited state,
    :math:`(z,t_{8})`.
    """

    N_T_L09 = Reaction(709)
    """Production of a triton, leaving the residual nucleus in the 9th excited state,
    :math:`(z,t_{9})`.
    """

    N_T_L10 = Reaction(710)
    """Production of a triton, leaving the residual nucleus in the 10th excited state,
    :math:`(z,t_{10})`.
    """

    N_T_L11 = Reaction(711)
    """Production of a triton, leaving the residual nucleus in the 11th excited state,
    :math:`(z,t_{11})`.
    """

    N_T_L12 = Reaction(712)
    """Production of a triton, leaving the residual nucleus in the 12th excited state,
    :math:`(z,t_{12})`.
    """

    N_T_L13 = Reaction(713)
    """Production of a triton, leaving the residual nucleus in the 13th excited state,
    :math:`(z,t_{13})`.
    """

    N_T_L14 = Reaction(714)
    """Production of a triton, leaving the residual nucleus in the 14th excited state,
    :math:`(z,t_{14})`.
    """

    N_T_L15 = Reaction(715)
    """Production of a triton, leaving the residual nucleus in the 15th excited state,
    :math:`(z,t_{15})`.
    """

    N_T_L16 = Reaction(716)
    """Production of a triton, leaving the residual nucleus in the 16th excited state,
    :math:`(z,t_{16})`.
    """

    N_T_L17 = Reaction(717)
    """Production of a triton, leaving the residual nucleus in the 17th excited state,
    :math:`(z,t_{17})`.
    """

    N_T_L18 = Reaction(718)
    """Production of a triton, leaving the residual nucleus in the 18th excited state,
    :math:`(z,t_{18})`.
    """

    N_T_L19 = Reaction(719)
    """Production of a triton, leaving the residual nucleus in the 19th excited state,
    :math:`(z,t_{19})`.
    """

    N_T_L20 = Reaction(720)
    """Production of a triton, leaving the residual nucleus in the 20th excited state,
    :math:`(z,t_{20})`.
    """

    N_T_L21 = Reaction(721)
    """Production of a triton, leaving the residual nucleus in the 21st excited state,
    :math:`(z,t_{21})`.
    """

    N_T_L22 = Reaction(722)
    """Production of a triton, leaving the residual nucleus in the 22nd excited state,
    :math:`(z,t_{22})`.
    """

    N_T_L23 = Reaction(723)
    """Production of a triton, leaving the residual nucleus in the 23rd excited state,
    :math:`(z,t_{23})`.
    """

    N_T_L24 = Reaction(724)
    """Production of a triton, leaving the residual nucleus in the 24th excited state,
    :math:`(z,t_{24})`.
    """

    N_T_L25 = Reaction(725)
    """Production of a triton, leaving the residual nucleus in the 25th excited state,
    :math:`(z,t_{25})`.
    """

    N_T_L26 = Reaction(726)
    """Production of a triton, leaving the residual nucleus in the 26th excited state,
    :math:`(z,t_{26})`.
    """

    N_T_L27 = Reaction(727)
    """Production of a triton, leaving the residual nucleus in the 27th excited state,
    :math:`(z,t_{27})`.
    """

    N_T_L28 = Reaction(728)
    """Production of a triton, leaving the residual nucleus in the 28th excited state,
    :math:`(z,t_{28})`.
    """

    N_T_L29 = Reaction(729)
    """Production of a triton, leaving the residual nucleus in the 29th excited state,
    :math:`(z,t_{29})`.
    """

    N_T_L30 = Reaction(730)
    """Production of a triton, leaving the residual nucleus in the 30th excited state,
    :math:`(z,t_{30})`.
    """

    N_T_L31 = Reaction(731)
    """Production of a triton, leaving the residual nucleus in the 31st excited state,
    :math:`(z,t_{31})`.
    """

    N_T_L32 = Reaction(732)
    """Production of a triton, leaving the residual nucleus in the 32nd excited state,
    :math:`(z,t_{32})`.
    """

    N_T_L33 = Reaction(733)
    """Production of a triton, leaving the residual nucleus in the 33rd excited state,
    :math:`(z,t_{33})`.
    """

    N_T_L34 = Reaction(734)
    """Production of a triton, leaving the residual nucleus in the 34th excited state,
    :math:`(z,t_{34})`.
    """

    N_T_L35 = Reaction(735)
    """Production of a triton, leaving the residual nucleus in the 35th excited state,
    :math:`(z,t_{35})`.
    """

    N_T_L36 = Reaction(736)
    """Production of a triton, leaving the residual nucleus in the 36th excited state,
    :math:`(z,t_{36})`.
    """

    N_T_L37 = Reaction(737)
    """Production of a triton, leaving the residual nucleus in the 37th excited state,
    :math:`(z,t_{37})`.
    """

    N_T_L38 = Reaction(738)
    """Production of a triton, leaving the residual nucleus in the 38th excited state,
    :math:`(z,t_{38})`.
    """

    N_T_L39 = Reaction(739)
    """Production of a triton, leaving the residual nucleus in the 39th excited state,
    :math:`(z,t_{39})`.
    """

    N_T_L40 = Reaction(740)
    """Production of a triton, leaving the residual nucleus in the 40th excited state,
    :math:`(z,t_{40})`.
    """

    N_T_L41 = Reaction(741)
    """Production of a triton, leaving the residual nucleus in the 41st excited state,
    :math:`(z,t_{41})`.
    """

    N_T_L42 = Reaction(742)
    """Production of a triton, leaving the residual nucleus in the 42nd excited state,
    :math:`(z,t_{42})`.
    """

    N_T_L43 = Reaction(743)
    """Production of a triton, leaving the residual nucleus in the 43rd excited state,
    :math:`(z,t_{43})`.
    """

    N_T_L44 = Reaction(744)
    """Production of a triton, leaving the residual nucleus in the 44th excited state,
    :math:`(z,t_{44})`.
    """

    N_T_L45 = Reaction(745)
    """Production of a triton, leaving the residual nucleus in the 45th excited state,
    :math:`(z,t_{45})`.
    """

    N_T_L46 = Reaction(746)
    """Production of a triton, leaving the residual nucleus in the 46th excited state,
    :math:`(z,t_{46})`.
    """

    N_T_L47 = Reaction(747)
    """Production of a triton, leaving the residual nucleus in the 47th excited state,
    :math:`(z,t_{47})`.
    """

    N_T_L48 = Reaction(748)
    """Production of a triton, leaving the residual nucleus in the 48th excited state,
    :math:`(z,t_{48})`.
    """

    N_T_CONTINUUM = Reaction(749)
    """Production of a triton in the continuum, not included in the discrete levels,
    :math:`(z,t_c)`.
    """

    # (n,He3) to individual discrete levels (L00 = ground state) and the
    # continuum remainder; sum to Reaction.N_HE3 (MT 106).
    N_HE3_L00 = Reaction(750)
    r"""Production of a helion, leaving the residual nucleus in the ground state,
    :math:`(n,({}^3\mathrm{He})_0)`.
    """

    N_HE3_L01 = Reaction(751)
    r"""Production of a helion, leaving the residual nucleus in the 1st excited state,
    :math:`(n,({}^3\mathrm{He})_{1})`.
    """

    N_HE3_L02 = Reaction(752)
    r"""Production of a helion, leaving the residual nucleus in the 2nd excited state,
    :math:`(n,({}^3\mathrm{He})_{2})`.
    """

    N_HE3_L03 = Reaction(753)
    r"""Production of a helion, leaving the residual nucleus in the 3rd excited state,
    :math:`(n,({}^3\mathrm{He})_{3})`.
    """

    N_HE3_L04 = Reaction(754)
    r"""Production of a helion, leaving the residual nucleus in the 4th excited state,
    :math:`(n,({}^3\mathrm{He})_{4})`.
    """

    N_HE3_L05 = Reaction(755)
    r"""Production of a helion, leaving the residual nucleus in the 5th excited state,
    :math:`(n,({}^3\mathrm{He})_{5})`.
    """

    N_HE3_L06 = Reaction(756)
    r"""Production of a helion, leaving the residual nucleus in the 6th excited state,
    :math:`(n,({}^3\mathrm{He})_{6})`.
    """

    N_HE3_L07 = Reaction(757)
    r"""Production of a helion, leaving the residual nucleus in the 7th excited state,
    :math:`(n,({}^3\mathrm{He})_{7})`.
    """

    N_HE3_L08 = Reaction(758)
    r"""Production of a helion, leaving the residual nucleus in the 8th excited state,
    :math:`(n,({}^3\mathrm{He})_{8})`.
    """

    N_HE3_L09 = Reaction(759)
    r"""Production of a helion, leaving the residual nucleus in the 9th excited state,
    :math:`(n,({}^3\mathrm{He})_{9})`.
    """

    N_HE3_L10 = Reaction(760)
    r"""Production of a helion, leaving the residual nucleus in the 10th excited state,
    :math:`(n,({}^3\mathrm{He})_{10})`.
    """

    N_HE3_L11 = Reaction(761)
    r"""Production of a helion, leaving the residual nucleus in the 11th excited state,
    :math:`(n,({}^3\mathrm{He})_{11})`.
    """

    N_HE3_L12 = Reaction(762)
    r"""Production of a helion, leaving the residual nucleus in the 12th excited state,
    :math:`(n,({}^3\mathrm{He})_{12})`.
    """

    N_HE3_L13 = Reaction(763)
    r"""Production of a helion, leaving the residual nucleus in the 13th excited state,
    :math:`(n,({}^3\mathrm{He})_{13})`.
    """

    N_HE3_L14 = Reaction(764)
    r"""Production of a helion, leaving the residual nucleus in the 14th excited state,
    :math:`(n,({}^3\mathrm{He})_{14})`.
    """

    N_HE3_L15 = Reaction(765)
    r"""Production of a helion, leaving the residual nucleus in the 15th excited state,
    :math:`(n,({}^3\mathrm{He})_{15})`.
    """

    N_HE3_L16 = Reaction(766)
    r"""Production of a helion, leaving the residual nucleus in the 16th excited state,
    :math:`(n,({}^3\mathrm{He})_{16})`.
    """

    N_HE3_L17 = Reaction(767)
    r"""Production of a helion, leaving the residual nucleus in the 17th excited state,
    :math:`(n,({}^3\mathrm{He})_{17})`.
    """

    N_HE3_L18 = Reaction(768)
    r"""Production of a helion, leaving the residual nucleus in the 18th excited state,
    :math:`(n,({}^3\mathrm{He})_{18})`.
    """

    N_HE3_L19 = Reaction(769)
    r"""Production of a helion, leaving the residual nucleus in the 19th excited state,
    :math:`(n,({}^3\mathrm{He})_{19})`.
    """

    N_HE3_L20 = Reaction(770)
    r"""Production of a helion, leaving the residual nucleus in the 20th excited state,
    :math:`(n,({}^3\mathrm{He})_{20})`.
    """

    N_HE3_L21 = Reaction(771)
    r"""Production of a helion, leaving the residual nucleus in the 21st excited state,
    :math:`(n,({}^3\mathrm{He})_{21})`.
    """

    N_HE3_L22 = Reaction(772)
    r"""Production of a helion, leaving the residual nucleus in the 22nd excited state,
    :math:`(n,({}^3\mathrm{He})_{22})`.
    """

    N_HE3_L23 = Reaction(773)
    r"""Production of a helion, leaving the residual nucleus in the 23rd excited state,
    :math:`(n,({}^3\mathrm{He})_{23})`.
    """

    N_HE3_L24 = Reaction(774)
    r"""Production of a helion, leaving the residual nucleus in the 24th excited state,
    :math:`(n,({}^3\mathrm{He})_{24})`.
    """

    N_HE3_L25 = Reaction(775)
    r"""Production of a helion, leaving the residual nucleus in the 25th excited state,
    :math:`(n,({}^3\mathrm{He})_{25})`.
    """

    N_HE3_L26 = Reaction(776)
    r"""Production of a helion, leaving the residual nucleus in the 26th excited state,
    :math:`(n,({}^3\mathrm{He})_{26})`.
    """

    N_HE3_L27 = Reaction(777)
    r"""Production of a helion, leaving the residual nucleus in the 27th excited state,
    :math:`(n,({}^3\mathrm{He})_{27})`.
    """

    N_HE3_L28 = Reaction(778)
    r"""Production of a helion, leaving the residual nucleus in the 28th excited state,
    :math:`(n,({}^3\mathrm{He})_{28})`.
    """

    N_HE3_L29 = Reaction(779)
    r"""Production of a helion, leaving the residual nucleus in the 29th excited state,
    :math:`(n,({}^3\mathrm{He})_{29})`.
    """

    N_HE3_L30 = Reaction(780)
    r"""Production of a helion, leaving the residual nucleus in the 30th excited state,
    :math:`(n,({}^3\mathrm{He})_{30})`.
    """

    N_HE3_L31 = Reaction(781)
    r"""Production of a helion, leaving the residual nucleus in the 31st excited state,
    :math:`(n,({}^3\mathrm{He})_{31})`.
    """

    N_HE3_L32 = Reaction(782)
    r"""Production of a helion, leaving the residual nucleus in the 32nd excited state,
    :math:`(n,({}^3\mathrm{He})_{32})`.
    """

    N_HE3_L33 = Reaction(783)
    r"""Production of a helion, leaving the residual nucleus in the 33rd excited state,
    :math:`(n,({}^3\mathrm{He})_{33})`.
    """

    N_HE3_L34 = Reaction(784)
    r"""Production of a helion, leaving the residual nucleus in the 34th excited state,
    :math:`(n,({}^3\mathrm{He})_{34})`.
    """

    N_HE3_L35 = Reaction(785)
    r"""Production of a helion, leaving the residual nucleus in the 35th excited state,
    :math:`(n,({}^3\mathrm{He})_{35})`.
    """

    N_HE3_L36 = Reaction(786)
    r"""Production of a helion, leaving the residual nucleus in the 36th excited state,
    :math:`(n,({}^3\mathrm{He})_{36})`.
    """

    N_HE3_L37 = Reaction(787)
    r"""Production of a helion, leaving the residual nucleus in the 37th excited state,
    :math:`(n,({}^3\mathrm{He})_{37})`.
    """

    N_HE3_L38 = Reaction(788)
    r"""Production of a helion, leaving the residual nucleus in the 38th excited state,
    :math:`(n,({}^3\mathrm{He})_{38})`.
    """

    N_HE3_L39 = Reaction(789)
    r"""Production of a helion, leaving the residual nucleus in the 39th excited state,
    :math:`(n,({}^3\mathrm{He})_{39})`.
    """

    N_HE3_L40 = Reaction(790)
    r"""Production of a helion, leaving the residual nucleus in the 40th excited state,
    :math:`(n,({}^3\mathrm{He})_{40})`.
    """

    N_HE3_L41 = Reaction(791)
    r"""Production of a helion, leaving the residual nucleus in the 41st excited state,
    :math:`(n,({}^3\mathrm{He})_{41})`.
    """

    N_HE3_L42 = Reaction(792)
    r"""Production of a helion, leaving the residual nucleus in the 42nd excited state,
    :math:`(n,({}^3\mathrm{He})_{42})`.
    """

    N_HE3_L43 = Reaction(793)
    r"""Production of a helion, leaving the residual nucleus in the 43rd excited state,
    :math:`(n,({}^3\mathrm{He})_{43})`.
    """

    N_HE3_L44 = Reaction(794)
    r"""Production of a helion, leaving the residual nucleus in the 44th excited state,
    :math:`(n,({}^3\mathrm{He})_{44})`.
    """

    N_HE3_L45 = Reaction(795)
    r"""Production of a helion, leaving the residual nucleus in the 45th excited state,
    :math:`(n,({}^3\mathrm{He})_{45})`.
    """

    N_HE3_L46 = Reaction(796)
    r"""Production of a helion, leaving the residual nucleus in the 46th excited state,
    :math:`(n,({}^3\mathrm{He})_{46})`.
    """

    N_HE3_L47 = Reaction(797)
    r"""Production of a helion, leaving the residual nucleus in the 47th excited state,
    :math:`(n,({}^3\mathrm{He})_{47})`.
    """

    N_HE3_L48 = Reaction(798)
    r"""Production of a helion, leaving the residual nucleus in the 48th excited state,
    :math:`(n,({}^3\mathrm{He})_{48})`.
    """

    N_HE3_CONTINUUM = Reaction(799)
    r"""Production of a helion in the continuum, not included in the discrete levels,
    :math:`(n,({}^3\mathrm{He})_c)`.
    """

    # (n,alpha) to individual discrete levels (L00 = ground state) and the
    # continuum remainder; sum to Reaction.N_ALPHA (MT 107).
    N_ALPHA_L00 = Reaction(800)
    r"""Production of an alpha particle, leaving the residual nucleus in the ground
    state, :math:`(z,\alpha_0)`.
    """

    N_ALPHA_L01 = Reaction(801)
    r"""Production of an alpha particle, leaving the residual nucleus in the 1st excited
    state, :math:`(z,\alpha_{1})`.
    """

    N_ALPHA_L02 = Reaction(802)
    r"""Production of an alpha particle, leaving the residual nucleus in the 2nd excited
    state, :math:`(z,\alpha_{2})`.
    """

    N_ALPHA_L03 = Reaction(803)
    r"""Production of an alpha particle, leaving the residual nucleus in the 3rd excited
    state, :math:`(z,\alpha_{3})`.
    """

    N_ALPHA_L04 = Reaction(804)
    r"""Production of an alpha particle, leaving the residual nucleus in the 4th excited
    state, :math:`(z,\alpha_{4})`.
    """

    N_ALPHA_L05 = Reaction(805)
    r"""Production of an alpha particle, leaving the residual nucleus in the 5th excited
    state, :math:`(z,\alpha_{5})`.
    """

    N_ALPHA_L06 = Reaction(806)
    r"""Production of an alpha particle, leaving the residual nucleus in the 6th excited
    state, :math:`(z,\alpha_{6})`.
    """

    N_ALPHA_L07 = Reaction(807)
    r"""Production of an alpha particle, leaving the residual nucleus in the 7th excited
    state, :math:`(z,\alpha_{7})`.
    """

    N_ALPHA_L08 = Reaction(808)
    r"""Production of an alpha particle, leaving the residual nucleus in the 8th excited
    state, :math:`(z,\alpha_{8})`.
    """

    N_ALPHA_L09 = Reaction(809)
    r"""Production of an alpha particle, leaving the residual nucleus in the 9th excited
    state, :math:`(z,\alpha_{9})`.
    """

    N_ALPHA_L10 = Reaction(810)
    r"""Production of an alpha particle, leaving the residual nucleus in the 10th
    excited state, :math:`(z,\alpha_{10})`.
    """

    N_ALPHA_L11 = Reaction(811)
    r"""Production of an alpha particle, leaving the residual nucleus in the 11th
    excited state, :math:`(z,\alpha_{11})`.
    """

    N_ALPHA_L12 = Reaction(812)
    r"""Production of an alpha particle, leaving the residual nucleus in the 12th
    excited state, :math:`(z,\alpha_{12})`.
    """

    N_ALPHA_L13 = Reaction(813)
    r"""Production of an alpha particle, leaving the residual nucleus in the 13th
    excited state, :math:`(z,\alpha_{13})`.
    """

    N_ALPHA_L14 = Reaction(814)
    r"""Production of an alpha particle, leaving the residual nucleus in the 14th
    excited state, :math:`(z,\alpha_{14})`.
    """

    N_ALPHA_L15 = Reaction(815)
    r"""Production of an alpha particle, leaving the residual nucleus in the 15th
    excited state, :math:`(z,\alpha_{15})`.
    """

    N_ALPHA_L16 = Reaction(816)
    r"""Production of an alpha particle, leaving the residual nucleus in the 16th
    excited state, :math:`(z,\alpha_{16})`.
    """

    N_ALPHA_L17 = Reaction(817)
    r"""Production of an alpha particle, leaving the residual nucleus in the 17th
    excited state, :math:`(z,\alpha_{17})`.
    """

    N_ALPHA_L18 = Reaction(818)
    r"""Production of an alpha particle, leaving the residual nucleus in the 18th
    excited state, :math:`(z,\alpha_{18})`.
    """

    N_ALPHA_L19 = Reaction(819)
    r"""Production of an alpha particle, leaving the residual nucleus in the 19th
    excited state, :math:`(z,\alpha_{19})`.
    """

    N_ALPHA_L20 = Reaction(820)
    r"""Production of an alpha particle, leaving the residual nucleus in the 20th
    excited state, :math:`(z,\alpha_{20})`.
    """

    N_ALPHA_L21 = Reaction(821)
    r"""Production of an alpha particle, leaving the residual nucleus in the 21st
    excited state, :math:`(z,\alpha_{21})`.
    """

    N_ALPHA_L22 = Reaction(822)
    r"""Production of an alpha particle, leaving the residual nucleus in the 22nd
    excited state, :math:`(z,\alpha_{22})`.
    """

    N_ALPHA_L23 = Reaction(823)
    r"""Production of an alpha particle, leaving the residual nucleus in the 23rd
    excited state, :math:`(z,\alpha_{23})`.
    """

    N_ALPHA_L24 = Reaction(824)
    r"""Production of an alpha particle, leaving the residual nucleus in the 24th
    excited state, :math:`(z,\alpha_{24})`.
    """

    N_ALPHA_L25 = Reaction(825)
    r"""Production of an alpha particle, leaving the residual nucleus in the 25th
    excited state, :math:`(z,\alpha_{25})`.
    """

    N_ALPHA_L26 = Reaction(826)
    r"""Production of an alpha particle, leaving the residual nucleus in the 26th
    excited state, :math:`(z,\alpha_{26})`.
    """

    N_ALPHA_L27 = Reaction(827)
    r"""Production of an alpha particle, leaving the residual nucleus in the 27th
    excited state, :math:`(z,\alpha_{27})`.
    """

    N_ALPHA_L28 = Reaction(828)
    r"""Production of an alpha particle, leaving the residual nucleus in the 28th
    excited state, :math:`(z,\alpha_{28})`.
    """

    N_ALPHA_L29 = Reaction(829)
    r"""Production of an alpha particle, leaving the residual nucleus in the 29th
    excited state, :math:`(z,\alpha_{29})`.
    """

    N_ALPHA_L30 = Reaction(830)
    r"""Production of an alpha particle, leaving the residual nucleus in the 30th
    excited state, :math:`(z,\alpha_{30})`.
    """

    N_ALPHA_L31 = Reaction(831)
    r"""Production of an alpha particle, leaving the residual nucleus in the 31st
    excited state, :math:`(z,\alpha_{31})`.
    """

    N_ALPHA_L32 = Reaction(832)
    r"""Production of an alpha particle, leaving the residual nucleus in the 32nd
    excited state, :math:`(z,\alpha_{32})`.
    """

    N_ALPHA_L33 = Reaction(833)
    r"""Production of an alpha particle, leaving the residual nucleus in the 33rd
    excited state, :math:`(z,\alpha_{33})`.
    """

    N_ALPHA_L34 = Reaction(834)
    r"""Production of an alpha particle, leaving the residual nucleus in the 34th
    excited state, :math:`(z,\alpha_{34})`.
    """

    N_ALPHA_L35 = Reaction(835)
    r"""Production of an alpha particle, leaving the residual nucleus in the 35th
    excited state, :math:`(z,\alpha_{35})`.
    """

    N_ALPHA_L36 = Reaction(836)
    r"""Production of an alpha particle, leaving the residual nucleus in the 36th
    excited state, :math:`(z,\alpha_{36})`.
    """

    N_ALPHA_L37 = Reaction(837)
    r"""Production of an alpha particle, leaving the residual nucleus in the 37th
    excited state, :math:`(z,\alpha_{37})`.
    """

    N_ALPHA_L38 = Reaction(838)
    r"""Production of an alpha particle, leaving the residual nucleus in the 38th
    excited state, :math:`(z,\alpha_{38})`.
    """

    N_ALPHA_L39 = Reaction(839)
    r"""Production of an alpha particle, leaving the residual nucleus in the 39th
    excited state, :math:`(z,\alpha_{39})`.
    """

    N_ALPHA_L40 = Reaction(840)
    r"""Production of an alpha particle, leaving the residual nucleus in the 40th
    excited state, :math:`(z,\alpha_{40})`.
    """

    N_ALPHA_L41 = Reaction(841)
    r"""Production of an alpha particle, leaving the residual nucleus in the 41st
    excited state, :math:`(z,\alpha_{41})`.
    """

    N_ALPHA_L42 = Reaction(842)
    r"""Production of an alpha particle, leaving the residual nucleus in the 42nd
    excited state, :math:`(z,\alpha_{42})`.
    """

    N_ALPHA_L43 = Reaction(843)
    r"""Production of an alpha particle, leaving the residual nucleus in the 43rd
    excited state, :math:`(z,\alpha_{43})`.
    """

    N_ALPHA_L44 = Reaction(844)
    r"""Production of an alpha particle, leaving the residual nucleus in the 44th
    excited state, :math:`(z,\alpha_{44})`.
    """

    N_ALPHA_L45 = Reaction(845)
    r"""Production of an alpha particle, leaving the residual nucleus in the 45th
    excited state, :math:`(z,\alpha_{45})`.
    """

    N_ALPHA_L46 = Reaction(846)
    r"""Production of an alpha particle, leaving the residual nucleus in the 46th
    excited state, :math:`(z,\alpha_{46})`.
    """

    N_ALPHA_L47 = Reaction(847)
    r"""Production of an alpha particle, leaving the residual nucleus in the 47th
    excited state, :math:`(z,\alpha_{47})`.
    """

    N_ALPHA_L48 = Reaction(848)
    r"""Production of an alpha particle, leaving the residual nucleus in the 48th
    excited state, :math:`(z,\alpha_{48})`.
    """

    N_ALPHA_CONTINUUM = Reaction(849)
    r"""Production of an alpha particle in the continuum, not included in the discrete
    levels, :math:`(z,\alpha_c)`.
    """

    # (n,2n) to individual discrete levels (L00 = ground state) and the
    # continuum remainder; sum to Reaction.N_2N (MT 16).
    N_2N_L00 = Reaction(875)
    """Production of two neutrons, leaving the residual nucleus in the ground state,
    :math:`(z,2n_0)`.
    """

    N_2N_L01 = Reaction(876)
    """Production of two neutrons, leaving the residual nucleus in the 1st excited
    state, :math:`(z,2n_{1})`.
    """

    N_2N_L02 = Reaction(877)
    """Production of two neutrons, leaving the residual nucleus in the 2nd excited
    state, :math:`(z,2n_{2})`.
    """

    N_2N_L03 = Reaction(878)
    """Production of two neutrons, leaving the residual nucleus in the 3rd excited
    state, :math:`(z,2n_{3})`.
    """

    N_2N_L04 = Reaction(879)
    """Production of two neutrons, leaving the residual nucleus in the 4th excited
    state, :math:`(z,2n_{4})`.
    """

    N_2N_L05 = Reaction(880)
    """Production of two neutrons, leaving the residual nucleus in the 5th excited
    state, :math:`(z,2n_{5})`.
    """

    N_2N_L06 = Reaction(881)
    """Production of two neutrons, leaving the residual nucleus in the 6th excited
    state, :math:`(z,2n_{6})`.
    """

    N_2N_L07 = Reaction(882)
    """Production of two neutrons, leaving the residual nucleus in the 7th excited
    state, :math:`(z,2n_{7})`.
    """

    N_2N_L08 = Reaction(883)
    """Production of two neutrons, leaving the residual nucleus in the 8th excited
    state, :math:`(z,2n_{8})`.
    """

    N_2N_L09 = Reaction(884)
    """Production of two neutrons, leaving the residual nucleus in the 9th excited
    state, :math:`(z,2n_{9})`.
    """

    N_2N_L10 = Reaction(885)
    """Production of two neutrons, leaving the residual nucleus in the 10th excited
    state, :math:`(z,2n_{10})`.
    """

    N_2N_L11 = Reaction(886)
    """Production of two neutrons, leaving the residual nucleus in the 11th excited
    state, :math:`(z,2n_{11})`.
    """

    N_2N_L12 = Reaction(887)
    """Production of two neutrons, leaving the residual nucleus in the 12th excited
    state, :math:`(z,2n_{12})`.
    """

    N_2N_L13 = Reaction(888)
    """Production of two neutrons, leaving the residual nucleus in the 13th excited
    state, :math:`(z,2n_{13})`.
    """

    N_2N_L14 = Reaction(889)
    """Production of two neutrons, leaving the residual nucleus in the 14th excited
    state, :math:`(z,2n_{14})`.
    """

    N_2N_L15 = Reaction(890)
    """Production of two neutrons, leaving the residual nucleus in the 15th excited
    state, :math:`(z,2n_{15})`.
    """

    N_2N_CONTINUUM = Reaction(891)
    """Production of two neutrons in the continuum, not included in the discrete levels,
    :math:`(z,2n_c)`.
    """


class _MaterialPointer:
    """The material link shared by the FM sets that name a material.

    Like :attr:`montepy.Cell.material`, the material number read from the
    input is kept as :attr:`old_mat_number`, and :attr:`material` looks up
    the :class:`~montepy.Material` from the problem the first time it's
    needed. The MCNP text is written with the material's current number, so
    it follows a renumbering.

    The material is looked up in the problem of the :class:`TallyMultiplier`
    that holds the set, which it keeps a weakref to, like a cell's collection.
    """

    __slots__ = ("_material", "_old_mat_number", "_material_node", "_multiplier_ref")

    def _init_material(self, material: ty.Integral | Material | None):
        if isinstance(material, Material):
            self._material = material
            self._old_mat_number = material.number
        else:
            self._material = None
            self._old_mat_number = None if material is None else int(material)
        self._material_node = None
        self._multiplier_ref = None

    @property
    def old_mat_number(self) -> int | None:
        """The material number read from the input.

        .. versionadded:: 1.6.0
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

    def _update_material_node(self):
        if self._material_node is not None:
            number = self._material_number_for_output()
            if self._material_node.value != number:
                self._material_node.value = number


class AttenuatorLayer(_MaterialPointer):
    """One layer of an FM attenuator set: ``m px``.

    .. versionadded:: 1.6.0

    Parameters
    ----------
    material : ty.Integral | montepy.Material
        The material, or its number from an ``Mm`` input.
    areal_density : ty.Real
        Density times thickness of the attenuating layer. Always stored
        positive (like :attr:`montepy.Material.is_atom_fraction`'s
        convention) — the atom-vs-mass distinction is carried separately in
        ``is_atom_density``, not via sign.
    is_atom_density : bool
        ``True`` if ``areal_density`` is an atom density (atoms/barn-cm),
        ``False`` if it's a mass density (g/cm3). Corresponds to the sign
        of the raw MCNP ``px`` value (positive = atom, negative = mass).
    """

    __slots__ = ("_areal_density", "_is_atom_density")

    @args_checked
    def __init__(
        self,
        material: ty.Integral | Material,
        areal_density: ty.Real,
        is_atom_density: bool = True,
    ):
        self._init_material(material)
        self._areal_density = abs(areal_density)
        self._is_atom_density = is_atom_density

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
    def areal_density(self) -> float:
        """Density times thickness of this layer (always positive)."""
        return self._areal_density

    @property
    def is_atom_density(self) -> bool:
        """``True`` if :attr:`areal_density` is an atom density, ``False`` if mass density."""
        return self._is_atom_density

    def __eq__(self, other):
        if not isinstance(other, AttenuatorLayer):
            return NotImplemented
        return (
            self._material_number() == other._material_number()
            and self._areal_density == other._areal_density
            and self._is_atom_density == other._is_atom_density
        )

    def __str__(self):
        kind = "atom" if self._is_atom_density else "mass"
        return f"σ(m{self._material_number()}) × {self._areal_density} ({kind})"

    def __repr__(self):
        return f"AttenuatorLayer({self._material_number()}, {self._areal_density}, is_atom_density={self._is_atom_density})"


class AttenuatorSet:
    """An FM attenuator set: ``c -1 m1 px1 m2 px2 ...``.

    Models the thin-shield line-of-sight attenuation factor
    ``exp(-sum(sigma_i * px_i))``. Layers chain via ``&`` (mirrors
    :class:`~montepy.HalfSpace`'s own ``&``; layers stack multiplicatively
    in the exponent, like an intersection of independent attenuating
    conditions):

    .. code-block:: python

        attenuator = AttenuatorSet(1.0, [AttenuatorLayer(3, 0.05)])
        attenuator = attenuator & AttenuatorLayer(4, 0.1, is_atom_density=False)

    .. versionadded:: 1.6.0
    """

    __slots__ = ("_constant", "_layers", "_node")

    @args_checked
    def __init__(self, constant: ty.Real, layers: list[AttenuatorLayer]):
        self._constant = constant
        self._layers = list(layers)
        self._node = None

    @property
    def constant(self) -> float:
        """The scalar constant ``c`` for this attenuator set."""
        return self._constant

    @property
    def layers(self) -> list[AttenuatorLayer]:
        """The attenuating layers, in order."""
        return list(self._layers)

    @property
    def node(self) -> syntax_node.ListNode:
        """The syntax node for this attenuator set.

        .. versionadded:: 1.6.0
        """
        self._ensure_has_node()
        self._update_material_nodes()
        return self._node

    def _update_material_nodes(self):
        for layer in self._layers:
            layer._update_material_node()

    def _link_to_multiplier(self, multiplier):
        for layer in self._layers:
            layer._link_to_multiplier(multiplier)

    def _ensure_has_node(self):
        if self._node is not None:
            return
        node = syntax_node.ListNode("attenuator set")
        node.append(_make_value_node(float, self._constant))
        node.append(_make_value_node(int, -1))
        for layer in self._layers:
            layer._material_node = _make_value_node(
                int, layer._material_number_for_output()
            )
            node.append(layer._material_node)
            density = (
                layer.areal_density if layer.is_atom_density else -layer.areal_density
            )
            node.append(_make_value_node(float, density))
        self._node = node

    @args_checked
    def __and__(self, other: Union[AttenuatorLayer, "AttenuatorSet"]) -> AttenuatorSet:
        """Return a new :class:`AttenuatorSet` with ``other``'s layer(s) appended."""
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
        return f"{self._constant} × exp(-{exponent})"

    def __repr__(self):
        return f"AttenuatorSet({self._constant}, {self._layers!r})"


class MultiplierSet(_MaterialPointer):
    """An FM multiplier set: ``c m (reaction list 1) (reaction list 2) ...``.

    .. versionadded:: 1.6.0

    Parameters
    ----------
    constant : ty.Real
        The scalar constant ``c``. If negative (type-4 tallies only), MCNP
        replaces ``|c|`` with ``|c|`` times the tallying cell's atom density.
    material : ty.Integral | montepy.Material, optional
        The material, or its number from an ``Mm`` input. ``None`` is
        written as ``m = 0``, which MCNP only allows for FMESH tallies,
        where it means the material the particle is in (see
        :manual631:`5.9.7`).
    reactions : list[montepy.data_inputs.tally_multiplier.ReactionExpression]
        One entry per output bin this set creates (MCNP creates one bin per
        reaction list, per FM spec footnote 4).
    """

    __slots__ = ("_constant", "_reactions", "_node")

    @args_checked
    def __init__(
        self,
        constant: ty.Real,
        material: ty.Integral | Material | None,
        reactions: list[ReactionExpression],
    ):
        self._init_material(material)
        self._constant = constant
        self._reactions = list(reactions)
        self._node = None

    @property
    def constant(self) -> float:
        """The scalar constant ``c`` for this multiplier set."""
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
        """One :class:`~montepy.data_inputs.tally_multiplier.ReactionExpression` per output bin this set creates."""
        return list(self._reactions)

    @property
    def node(self) -> syntax_node.ListNode:
        """The syntax node for this multiplier set.

        .. versionadded:: 1.6.0
        """
        self._ensure_has_node()
        self._update_material_nodes()
        return self._node

    def _update_material_nodes(self):
        self._update_material_node()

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

    def _ensure_has_node(self):
        if self._node is not None:
            return
        node = syntax_node.ListNode("multiplier set")
        node.append(_make_value_node(float, self._constant))
        number = self._material_number_for_output()
        if number is not None:
            self._material_node = _make_value_node(int, number)
            node.append(self._material_node)
        if len(self._reactions) == 1:
            node.append(self._reactions[0].node)
        else:
            for group in _paren_groups(r.node.nodes for r in self._reactions):
                node.append(group)
        self._node = node

    def __rmul__(self, constant: ty.Real) -> MultiplierSet:
        """``1.5 * (mat1 & Reaction.CAPTURE)`` sets the constant.

        Completes the DSL alongside ``ReactionExpression.__and__``:
        ``material & reaction`` builds a :class:`MultiplierSet` with
        ``constant=1.0``, and this lets you scale it afterwards, mirroring
        ``ReactionExpression.__rmul__``'s int-first convenience
        (``16 * Reaction(103)``).
        """
        material = self._material
        if material is None:
            material = self._old_mat_number
        return MultiplierSet(constant, material, self._reactions)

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
        return self.node.format().rstrip()

    def __str__(self):
        parts = [str(self._constant)]
        number = self._material_number()
        if number is not None:
            parts.append(f"m{number}")
        if len(self._reactions) == 1:
            parts.append(str(self._reactions[0]))
        elif self._reactions:
            parts.append(f"[{', '.join(str(r) for r in self._reactions)}]")
        return " × ".join(parts)

    def __repr__(self):
        return f"MultiplierSet({self._constant}, {self._material_number()}, {self._reactions!r})"


class SpecialMultiplierSet:
    """An FM special multiplier set: ``c k``.

    .. versionadded:: 1.6.0

    Parameters
    ----------
    constant : ty.Real
        The scalar constant ``c``.
    kind : SpecialMultiplier
        Which special multiplier option (``k``) this is.
    """

    __slots__ = ("_constant", "_kind", "_node")

    @args_checked
    def __init__(self, constant: ty.Real, kind: SpecialMultiplier):
        self._constant = constant
        self._kind = kind
        self._node = None

    @property
    def constant(self) -> float:
        """The scalar constant ``c`` for this special multiplier set."""
        return self._constant

    @property
    def kind(self) -> SpecialMultiplier:
        """Which special multiplier option this is."""
        return self._kind

    @property
    def node(self) -> syntax_node.ListNode:
        """The syntax node for this special multiplier set.

        .. versionadded:: 1.6.0
        """
        self._ensure_has_node()
        return self._node

    def _ensure_has_node(self):
        if self._node is not None:
            return
        node = syntax_node.ListNode("special multiplier set")
        node.append(_make_value_node(float, self._constant))
        node.append(_make_value_node(int, _SPECIAL_KIND_MAP_INVERSE[self._kind]))
        self._node = node

    def _update_material_nodes(self):
        pass

    def _link_to_multiplier(self, multiplier):
        pass

    def __eq__(self, other):
        if not isinstance(other, SpecialMultiplierSet):
            return NotImplemented
        return self._constant == other._constant and self._kind == other._kind

    def __str__(self):
        return f"{self._constant} × {self._kind.name}"

    def __repr__(self):
        return f"SpecialMultiplierSet({self._constant}, {self._kind})"


class MultiplierScore:
    """One physical output bin's full recipe: exactly one FM-derived tally score.

    Exactly one of ``reaction``/``kind`` is non-``None``: ``reaction`` for a
    bin coming from a :class:`MultiplierSet`, ``kind`` for one coming from a
    :class:`SpecialMultiplierSet`.

    .. versionadded:: 1.6.0
    """

    __slots__ = ("_constant", "_material", "_reaction", "_kind", "_attenuator")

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
        """The scalar constant ``c`` for this score."""
        return self._constant

    @property
    def material(self) -> Material | int | None:
        """The material, or ``None`` if there is none (``m = 0``).

        Like :attr:`montepy.UnitHalfSpace.divider`, this is the material
        number until the ``FM`` input is in a problem.
        """
        return self._material

    def _material_number(self) -> int | None:
        if isinstance(self._material, Material):
            return self._material.number
        return self._material

    @property
    def reaction(self) -> ReactionExpression | None:
        """The reaction expression for this score, if from a :class:`MultiplierSet`."""
        return self._reaction

    @property
    def kind(self) -> SpecialMultiplier | None:
        """The special multiplier kind for this score, if from a :class:`SpecialMultiplierSet`."""
        return self._kind

    @property
    def attenuator(self) -> AttenuatorSet | None:
        """The attenuator applied to this score, if any, inherited from the parent :class:`MultiplierBin`."""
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
            parts.append(str(self._reaction))
        if self._kind is not None:
            parts.append(self._kind.name)
        if self._attenuator is not None:
            parts.append(str(self._attenuator))
        return " × ".join(parts)

    def __repr__(self):
        return (
            f"MultiplierScore({self._constant}, {self._material_number()}, "
            f"{self._reaction!r}, {self._kind!s}, {self._attenuator!r})"
        )


class MultiplierBin:
    """One top-level ``(bin set k)`` group of an FM input.

    .. versionadded:: 1.6.0

    Parameters
    ----------
    terms : list[MultiplierSet | SpecialMultiplierSet]
        The multiplier/special-multiplier sets in this bin set.
    attenuator : AttenuatorSet, optional
        The attenuator set for this bin set, if any -- applies to every bin
        the ``terms`` produce.
    """

    __slots__ = ("_terms", "_attenuator", "_node")

    def __init__(
        self,
        terms: list[MultiplierSet | SpecialMultiplierSet],
        attenuator: AttenuatorSet | None = None,
    ):
        self._terms = list(terms)
        self._attenuator = attenuator
        self._node = None

    @property
    def terms(self) -> list[MultiplierSet | SpecialMultiplierSet]:
        """The multiplier/special-multiplier sets in this bin set."""
        return list(self._terms)

    @property
    def attenuator(self) -> AttenuatorSet | None:
        """The attenuator set for this bin set, if any."""
        return self._attenuator

    @property
    def node(self) -> syntax_node.ListNode:
        """The syntax node for this bin's own content (not including the
        outer parens a sibling bin or multi-term structure may require --
        that's decided by :class:`TallyMultiplier`, which knows about
        sibling bins).

        .. versionadded:: 1.6.0
        """
        self._ensure_has_node()
        items = list(self._terms)
        if self._attenuator is not None:
            items.append(self._attenuator)
        for item in items:
            item._update_material_nodes()
        return self._node

    def _link_to_multiplier(self, multiplier):
        for term in self._terms:
            term._link_to_multiplier(multiplier)
        if self._attenuator is not None:
            self._attenuator._link_to_multiplier(multiplier)

    def _own_item_count(self):
        return len(self._terms) + (1 if self._attenuator is not None else 0)

    def _ensure_has_node(self):
        if self._node is not None:
            return
        items = list(self._terms)
        if self._attenuator is not None:
            items.append(self._attenuator)
        node = syntax_node.ListNode("bin body")
        if len(items) > 1:
            for group in _paren_groups(item.node.nodes for item in items):
                node.append(group)
        else:
            for item in items:
                for n in item.node.nodes:
                    node.append(n)
        self._node = node

    @property
    def scores(self) -> list[MultiplierScore]:
        """Flatten this bin set's terms into one :class:`MultiplierScore` per actual output bin."""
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

    @classmethod
    def from_items(cls, items: list) -> MultiplierBin:
        """Parse a bin set's flat CST items into a :class:`MultiplierBin`."""
        original = list(items)
        items = _non_padding(items)
        nested_groups = [n for n in items if _is_group(n)]
        if nested_groups and len(nested_groups) == len(items):
            # Multiple sibling multiplier/attenuator sets, each individually
            # parenthesized (FM parenthesization rule 2).
            raw_terms = [_parse_term(_group_body(g)) for g in nested_groups]
        else:
            # A single term, inline (rule 1) -- items are that term's content.
            raw_terms = [_parse_term(items)]
        terms = []
        attenuator = None
        for term in raw_terms:
            if isinstance(term, AttenuatorSet):
                attenuator = term
            else:
                terms.append(term)
        result = cls(terms, attenuator)
        node = syntax_node.ListNode("bin body")
        for n in original:
            node.append(n)
        result._node = node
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
            ret += f" × {self._attenuator}"
        return ret

    def __repr__(self):
        return f"MultiplierBin({self._terms!r}, attenuator={self._attenuator!r})"


def _is_group(node) -> bool:
    return isinstance(node, syntax_node.ListNode) and node.name == "tally group"


def _non_padding(nodes):
    return [n for n in nodes if not isinstance(n, syntax_node.PaddingNode)]


def _group_body(group_node):
    """Strip the leading/trailing paren ``ValueNode``s off a "tally group" ``ListNode``."""
    nodes = list(group_node.nodes)
    return _non_padding(nodes[1:-1]) if len(nodes) >= 2 else _non_padding(nodes)


def _numeric_value(node):
    return node.value


def _parse_term(items: list) -> MultiplierSet | SpecialMultiplierSet | AttenuatorSet:
    """Parse one multiplier/special-multiplier/attenuator set's flat content."""
    items = _non_padding(items)
    constant = _numeric_value(items[0])
    rest = items[1:]
    if not rest:
        return MultiplierSet(constant, None, [])

    first = rest[0]
    first_val = (
        _numeric_value(first) if isinstance(first, syntax_node.ValueNode) else None
    )

    if first_val in _SPECIAL_KIND_MAP and len(rest) == 1:
        return SpecialMultiplierSet(constant, _SPECIAL_KIND_MAP[first_val])

    if first_val == -1 and len(rest) > 1:
        layer_tokens = rest[1:]
        layers = []
        for i in range(0, len(layer_tokens), 2):
            mat = int(_numeric_value(layer_tokens[i]))
            px = _numeric_value(layer_tokens[i + 1])
            layer = AttenuatorLayer(mat, abs(px), px >= 0)
            layer._material_node = layer_tokens[i]
            layers.append(layer)
        return AttenuatorSet(constant, layers)

    # A multiplier set: material, then reaction list(s).
    material = int(first_val)
    reaction_items = rest[1:]
    nested = [n for n in reaction_items if _is_group(n)]
    if nested:
        reactions = [_parse_reaction_expr(_group_body(g)) for g in nested]
    elif reaction_items:
        reactions = [_parse_reaction_expr(reaction_items)]
    else:
        reactions = []
    ret = MultiplierSet(constant, material, reactions)
    ret._material_node = first
    return ret


def _parse_reaction_expr(items: list) -> ReactionExpression:
    """Resolve a flat reaction-list token stream into a :class:`ReactionExpression`.

    Applies "multiply first" precedence in Python (fold space-separated
    numbers with ``*``, then fold ``:``/``#``-separated groups with
    ``+``/``-``) rather than encoding it in the grammar -- mirrors how
    ``tally.py``'s own ``_parse_tally_group_node`` does its real
    interpretation as a second pass over a loosely structured CST.
    """
    original = list(items)
    items = _non_padding(items)
    groups: list[tuple[ReactionOperator | None, list[Reaction]]] = []
    current_op = None
    current_nums = []
    for item in items:
        val = item.value
        if isinstance(val, str) and val.strip() in (":", "#"):
            groups.append((current_op, current_nums))
            current_op = (
                ReactionOperator.ADD
                if val.strip() == ":"
                else ReactionOperator.SUBTRACT
            )
            current_nums = []
        else:
            current_nums.append(Reaction(int(val)))
    groups.append((current_op, current_nums))

    def fold_multiply(nums):
        expr = nums[0]
        for n in nums[1:]:
            expr = expr * n
        return expr

    expr = fold_multiply(groups[0][1])
    for op, nums in groups[1:]:
        term = fold_multiply(nums)
        expr = expr + term if op == ReactionOperator.ADD else expr - term
    node = syntax_node.ListNode("reaction expr")
    for n in original:
        node.append(n)
    expr._node = node
    return expr


def _mark_never_pad(nodes):
    for i, n in enumerate(nodes):
        if (
            isinstance(n, syntax_node.ValueNode)
            and n.padding is None
            and i + 1 < len(nodes)
            and not isinstance(nodes[i + 1], syntax_node.PaddingNode)
        ):
            n.never_pad = True
        if isinstance(n, syntax_node.ListNode):
            _mark_never_pad(n.nodes)


def _as_bin_set(bin_set: MultiplierBin | MultiplierSet) -> MultiplierBin:
    """Wrap a :class:`MultiplierSet` in a bin set of that one set."""
    if isinstance(bin_set, MultiplierSet):
        return MultiplierBin([bin_set])
    return bin_set


def _parse_multiplier_bins(tally_numbers_node) -> list[MultiplierBin]:
    """Parse a full FM input's ``tally numbers`` CST node into its bin sets."""
    raw = list(tally_numbers_node)
    _mark_never_pad(raw)
    items = _non_padding(raw)
    top_groups = [n for n in items if _is_group(n)]
    if not top_groups or len(top_groups) != len(items):
        # FM parenthesization rule 3: the whole input is one bin set with one
        # term, written without outer parens. Any groups are its reaction
        # lists, e.g. ``FM4 1.0 5 (16) (102)``.
        return [MultiplierBin.from_items(items)]
    return [MultiplierBin.from_items(_group_body(g)) for g in top_groups]


class TallyMultiplier(Numbered_MCNP_Object, TallyModifier):
    """An ``FMn`` tally multiplier input.

    Multiplies tally ``n``'s flux/current by a cross-section-derived
    response function. Must be paired with a
    :class:`~montepy.data_inputs.tally.Tally` of the same number -- see
    :attr:`parent_tally`.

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

    .. versionadded:: 1.6.0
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
        # The end flag ("T", "C", or None) as written in the tree.
        self._parsed_flag = None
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
        # The classifier's padding, not the number's, so that particles
        # added later go before it.
        ret["classifier"].padding = syntax_node.PaddingNode(" ")
        ret["keyword"] = syntax_node.ValueNode(None, str, padding=None)
        tally_numbers = syntax_node.ListNode("tally numbers")
        end_node = syntax_node.ValueNode(None, str)
        ret["data"] = syntax_node.SyntaxNode(
            "tally list", {"tally": tally_numbers, "end": end_node}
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
        return 1

    def _parse_multiplier_body(self):
        if self._input is None:
            return
        tally_list = self._tree["data"]
        end_node = tally_list["end"]
        end_val = str(end_node.value).upper() if end_node.value is not None else None
        self._include_total = end_val == "T"
        self._cumulative = end_val == "C"
        self._parsed_flag = self._flag
        self._bins = _parse_multiplier_bins(tally_list["tally"])
        self._parsed_bins = list(self._bins)
        for bin_set in self._bins:
            bin_set._link_to_multiplier(self)

    @make_prop_val_node("_old_number")
    def old_number(self):
        """The FM number as read from the input file."""
        pass

    @property
    @needs_full_ast
    def bins(self) -> list[MultiplierBin]:
        """The bin sets (top-level parenthesized groups) of this FM input.

        This returns a copy; changing it doesn't change the input. To change
        the bin sets, set this, or use :meth:`add_bin` and :meth:`remove_bin`.
        A :class:`MultiplierSet` is set as a bin set of that one set, so
        ``fm.bins = [mat & Reaction.N_2N]`` works.
        """
        return list(self._bins)

    @bins.setter
    @args_checked
    @needs_full_cst
    def bins(self, bin_sets: ty.Iterable[MultiplierBin | MultiplierSet]):
        bin_sets = [_as_bin_set(bin_set) for bin_set in bin_sets]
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
        bin_set = _as_bin_set(bin_set)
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
        """``True`` if a total bin (``T``) is appended."""
        return self._include_total

    @include_total.setter
    @args_checked
    @needs_full_cst
    def include_total(self, value: bool):
        self._include_total = value
        if value:
            self._cumulative = False

    @property
    @needs_full_ast
    def cumulative(self) -> bool:
        """``True`` if the bins are cumulative (``C``), with the last being the total."""
        return self._cumulative

    @cumulative.setter
    @args_checked
    @needs_full_cst
    def cumulative(self, value: bool):
        self._cumulative = value
        if value:
            self._include_total = False

    @property
    def parent_tally(self):
        """The :class:`~montepy.data_inputs.tally.Tally` this multiplier is linked to."""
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
            tally_numbers_node = self._tree["data"]["tally"]
            tally_numbers_node.nodes.clear()
            if len(self._bins) > 1 or any(
                bin_._own_item_count() > 1 for bin_ in self._bins
            ):
                for group in _paren_groups(bin_.node.nodes for bin_ in self._bins):
                    tally_numbers_node.nodes.append(group)
            else:
                for bin_ in self._bins:
                    for n in bin_.node.nodes:
                        tally_numbers_node.nodes.append(n)
            self._parsed_bins = list(self._bins)
            self._end_rewritten = True
        else:
            for bin_ in self._bins:
                if bin_._node is not None:
                    bin_.node
        # Only rewrite the flag when it changed, so an untouched lowercase
        # "t" or "c" is kept as written.
        if self._flag != self._parsed_flag:
            tally_parser._set_end_flag(self._tree["data"], self._flag)
            self._parsed_flag = self._flag
            self._end_rewritten = True

    #: Whether MontePy rewrote the end of this input; see
    #: :func:`~montepy.input_parser.tally_parser._strip_added_end_space`.
    _end_rewritten = False

    def _format_tree(self) -> str:
        return tally_parser._strip_added_end_space(
            super()._format_tree(), self._end_rewritten
        )

    @property
    def _flag(self) -> str | None:
        """The end flag for the current settings: ``"T"``, ``"C"``, or ``None``."""
        if self._include_total:
            return "T"
        if self._cumulative:
            return "C"
        return None
