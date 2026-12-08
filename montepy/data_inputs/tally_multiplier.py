# Copyright 2024-2026, Battelle Energy Alliance, LLC All Rights Reserved.
from __future__ import annotations
import copy
import warnings
from typing import Union

import montepy
from montepy.data_inputs.data_input import DataInputAbstract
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


class ReactionExpression:
    """A binary expression tree for one FM reaction list.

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

    .. versionadded:: 1.6.0b2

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
                ret = ReactionExpression(ret, ReactionOperator.MULTIPLY, factor)
            return ret

        root = product(terms[0][1])
        for negative, factors in terms[1:]:
            op = ReactionOperator.SUBTRACT if negative else ReactionOperator.ADD
            root = ReactionExpression(root, op, product(factors))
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

    @property
    def node(self) -> syntax_node.ListNode:
        """The syntax node for this reaction expression.

        .. versionadded:: 1.6.0b2
        """
        self._ensure_has_node()
        return self._node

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

    def __mul__(self, other) -> ReactionExpression:
        return ReactionExpression(self, ReactionOperator.MULTIPLY, _coerce(other))

    def __add__(self, other) -> ReactionExpression:
        return ReactionExpression(self, ReactionOperator.ADD, _coerce(other))

    def __sub__(self, other) -> ReactionExpression:
        return ReactionExpression(self, ReactionOperator.SUBTRACT, _coerce(other))

    def __rmul__(self, other) -> ReactionExpression:
        # Not a plain alias to __mul__: that would put ``self`` on the left,
        # reversing the operand order implied by e.g. ``16 * Reaction(103)``.
        return ReactionExpression(_coerce(other), ReactionOperator.MULTIPLY, self)

    def __radd__(self, other) -> ReactionExpression:
        return ReactionExpression(_coerce(other), ReactionOperator.ADD, self)

    def __rsub__(self, other) -> ReactionExpression:
        return ReactionExpression(_coerce(other), ReactionOperator.SUBTRACT, self)

    @args_checked
    def __and__(self, material: montepy.Material) -> MultiplierSet:
        """``reaction_expr & material`` -> a one-term :class:`MultiplierSet`.

        Defined here so both leaves and composite trees support it via
        inheritance: ``Reaction.CAPTURE & mat1`` and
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

    def __eq__(self, other):
        if not isinstance(other, ReactionExpression):
            return NotImplemented
        return (
            self._left == other._left
            and self._operator == other._operator
            and self._right == other._right
        )

    def __str__(self):
        return _format_expression(self._left, self._operator, self._right)

    def __repr__(self):
        return (
            f"ReactionExpression({self._left!r}, {self._operator!s}, {self._right!r})"
        )


class Reaction(ReactionExpression):
    """A reaction number in an FM card's reaction list.

    A reaction number is either:

    * an ENDF reaction type (MT) number, such as 102 for radiative capture, or
    * one of MCNP's special reaction (R) numbers, which are negative, such as -6
      for the total fission cross section of neutrons (see
      :manual631sub:`5.9.7.2`).

    You don't need to remember the numbers: use the named constants listed
    below, such as ``Reaction.CAPTURE``. Any other number works too, such as
    ``Reaction(11102)``; MontePy doesn't check reaction numbers against a list.

    The meaning of a special R number depends on the particle being tallied.
    The negative named constants, such as ``Reaction.ABSORPTION``, have their
    neutron meanings. For photons, for example, -1 is incoherent scattering,
    not the total cross section.

    The positive named constants follow Appendix B of the ENDF-6 formats manual
    (ENDF-102), where :math:`z` is any incident particle and :math:`n` an
    incident neutron. A few, such as ``Reaction.RADIATION_DAMAGE``, are numbers
    that NJOY uses for quantities it computes, and aren't assigned by ENDF.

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

    .. versionadded:: 1.6.0b2

    Parameters
    ----------
    number : int
        The ENDF (MT) or special (R) reaction number.
    """

    def __init__(self, number: int):
        # A leaf: doesn't call ReactionExpression.__init__, like UnitHalfSpace,
        # which holds its own state, not a composite node pointing at itself.
        # The operators are inherited unchanged; only __eq__, __str__, and
        # __repr__ are overridden.
        self._number = number
        self._left = None
        self._operator = None
        self._right = None
        self._node = None

    @property
    def number(self) -> int:
        """The raw ENDF (MT) or special (R) reaction number."""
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
        if self._number < 0:
            return f"R{self._number}"
        return f"MT{self._number}"

    def __repr__(self):
        return f"Reaction({self._number})"

    # Named reaction numbers. They're plain ints here, since a Reaction can't be
    # made inside its own class body; they're turned into Reaction objects right
    # after the class. Sphinx documents each one from its "#:" comment.

    # ENDF MT numbers (positive; direct ENDF cross-section channel)
    #: Total cross section, :math:`\sigma_t`.
    TOTAL = 1

    #: Elastic scattering, :math:`(z,z_0)`.
    ELASTIC = 2

    #: Production of one neutron, :math:`(z,n')`, which for incident neutrons is
    #: inelastic scattering; the sum of MT 51–91.
    INELASTIC_SCATTER = 4

    #: Production of two neutrons, :math:`(z,2n)`; the sum of MT 875–891.
    N_2N = 16

    #: Production of three neutrons, :math:`(z,3n)`.
    N_3N = 17

    #: Total fission, :math:`(z,f)`; the sum of the first- through fourth-chance
    #: fission, MT 19, 20, 21, and 38.
    FISSION = 18

    #: Radiative capture, :math:`(z,\gamma)`.
    CAPTURE = 102

    #: Production of a proton, :math:`(z,p)`; the sum of MT 600–649.
    N_P = 103

    #: Production of a deuteron, :math:`(z,d)`; the sum of MT 650–699.
    N_D = 104

    #: Production of a triton, :math:`(z,t)`; the sum of MT 700–749.
    N_T = 105

    #: Production of a helion, :math:`(z,{}^3\mathrm{He})`; the sum of MT 750–799.
    N_HE3 = 106

    #: Production of an alpha particle, :math:`(z,\alpha)`; the sum of MT 800–849.
    N_ALPHA = 107

    # NJOY HEATR radiation-damage-energy family.
    #: Total damage energy production, in :math:`\mathrm{eV \cdot b}`, from NJOY's HEATR
    #: module.
    RADIATION_DAMAGE = 444

    #: Damage energy production from elastic scattering (MT 2), in
    #: :math:`\mathrm{eV \cdot b}`, from NJOY's HEATR module.
    RADIATION_DAMAGE_ELASTIC = 445

    #: Damage energy production from inelastic scattering (MT 51–91), in
    #: :math:`\mathrm{eV \cdot b}`, from NJOY's HEATR module.
    RADIATION_DAMAGE_INELASTIC = 446

    #: Damage energy production from neutron disappearance (MT 102–120), in
    #: :math:`\mathrm{eV \cdot b}`, from NJOY's HEATR module.
    RADIATION_DAMAGE_DISAPPEARANCE = 447

    # Other NJOY-module-specific "MT" identifiers that aren't official ENDF-6
    # reaction numbers (transcribed from the NJOY2016 manual, LA-UR-17-20093):
    # GROUPR's special mtd values for slowing-down-moment group constants,
    # HEATR's mtk values for heating diagnostics, and DTFR's special edit MTs
    # for its DTF-format multigroup edits.
    #: Average lethargy, :math:`\bar{u}`, for each group, from NJOY's GROUPR module.
    AVERAGE_LETHARGY = 258

    #: Average inverse neutron velocity, :math:`\overline{1/v}`, for each group, in s/m,
    #: from NJOY's GROUPR module.
    INVERSE_VELOCITY = 259

    #: Weighting flux, :math:`\phi`, from NJOY's DTFR module (from MF 3, MT 1).
    WEIGHTING_FLUX = 300

    #: Photon contribution to heating, in :math:`\mathrm{eV \cdot b}`, from NJOY's HEATR
    #: module.
    PHOTON_HEATING = 442

    #: Kinematic KERMA factor, the high limit computed from reaction kinematics, in
    #: :math:`\mathrm{eV \cdot b}`, from NJOY's HEATR module.
    KINEMATIC_KERMA = 443

    #: Steady-state fission spectrum, :math:`\chi^{SS}`, from NJOY's DTFR module.
    FISSION_STEADY_STATE_SPECTRUM = 470

    #: Delayed neutron spectrum, :math:`\chi^{D}`, from NJOY's DTFR module (from MF 5,
    #: MT 455).
    FISSION_DELAYED_SPECTRUM = 471

    # MCNP's own special reaction-number aliases (negative; computed directly
    # from transport data, not a single ENDF MT channel).
    #: For neutrons, the total cross section without thermal effects, :math:`\sigma_t`.
    TOTAL_MCNP = -1

    #: For neutrons, the absorption cross section, :math:`\sigma_a`.
    ABSORPTION = -2

    #: For neutrons, the elastic cross section without thermal effects,
    #: :math:`\sigma_{el}`.
    ELASTIC_MCNP = -3

    #: For neutrons, the average heating number, :math:`H`, in MeV per collision.
    HEATING = -4

    #: For neutrons, the gamma-ray production cross section, :math:`\sigma_{\gamma}`, in
    #: barns.
    PHOTON_PRODUCTION = -5

    #: For neutrons, the total fission cross section, :math:`\sigma_f`.
    FISSION_MCNP = -6

    # The remaining constants below cover every other officially-assigned
    # ENDF-6 MT number from Appendix B of the ENDF-6 Formats Manual, transcribed
    # directly from that appendix. Skipped: MT numbers Appendix B marks
    # "(Unassigned)" or "Not allowed in Version 6"; MT 6-9, 26, 31, 39, 40, 46-49,
    # 120, 465-466 (old Version-5-only assignments); MT 301-450 (a formulaic
    # "MT=300+reaction" energy-release/KERMA transform over the other reaction
    # MTs, not itself a set of individually-assigned reactions); MT 451 (File 1
    # heading/title metadata, not a cross section); and MT 851-870 ("Lumped
    # reaction covariances", a covariance grouping rather than a reaction).

    # Redundant summary / total-type cross sections.
    #: Nonelastic cross section, :math:`\sigma_t - \sigma_{el}`.
    NONELASTIC = 3

    #: The sum of all reactions not given by another MT number,
    #: :math:`(z,\mathrm{anything})`.
    ANYTHING = 5

    #: All continuum reactions, excluding all discrete reactions,
    #: :math:`(z,\mathrm{continuum})`.
    TOTAL_CONTINUUM = 10

    #: Absorption, :math:`(n,\mathrm{abs})`; the sum of MT 18, 102–117, 155, 182,
    #: 191–193, and 197.
    TOTAL_ABSORPTION = 27

    # Partial (chance) fission cross sections; sum to Reaction.FISSION.
    #: First-chance neutron-induced fission, :math:`(n,f)`.
    FISSION_FIRST_CHANCE = 19

    #: Second-chance neutron-induced fission, :math:`(n,nf)`.
    FISSION_SECOND_CHANCE = 20

    #: Third-chance neutron-induced fission, :math:`(n,2nf)`.
    FISSION_THIRD_CHANCE = 21

    #: Fourth-chance neutron-induced fission, :math:`(n,3nf)`.
    FISSION_FOURTH_CHANCE = 38

    # Exclusive multi-particle-emission channels (single/few discrete exit
    # channels, as opposed to the summed families like N_P above).
    #: Production of two neutrons and a deuteron, :math:`(z,2nd)`.
    N_2N_D = 11

    #: Production of a neutron and an alpha particle, :math:`(z,n\alpha)`.
    N_N_ALPHA = 22

    #: Production of a neutron and three alpha particles, :math:`(n,n3\alpha)`.
    N_N_3ALPHA = 23

    #: Production of two neutrons and an alpha particle, :math:`(z,2n\alpha)`.
    N_2N_ALPHA = 24

    #: Production of three neutrons and an alpha particle, :math:`(z,3n\alpha)`.
    N_3N_ALPHA = 25

    #: Production of a neutron and a proton, :math:`(z,np)`.
    N_N_P = 28

    #: Production of a neutron and two alpha particles, :math:`(z,n2\alpha)`.
    N_N_2ALPHA = 29

    #: Production of two neutrons and two alpha particles, :math:`(z,2n2\alpha)`.
    N_2N_2ALPHA = 30

    #: Production of a neutron and a deuteron, :math:`(z,nd)`.
    N_N_D = 32

    #: Production of a neutron and a triton, :math:`(z,nt)`.
    N_N_T = 33

    #: Production of a neutron and a helion, :math:`(z,n{}^3\mathrm{He})`.
    N_N_HE3 = 34

    #: Production of a neutron, a deuteron, and two alpha particles,
    #: :math:`(z,nd2\alpha)`.
    N_N_D_2ALPHA = 35

    #: Production of a neutron, a triton, and two alpha particles,
    #: :math:`(z,nt2\alpha)`.
    N_N_T_2ALPHA = 36

    #: Production of four neutrons, :math:`(z,4n)`.
    N_4N = 37

    #: Production of two neutrons and a proton, :math:`(z,2np)`.
    N_2N_P = 41

    #: Production of three neutrons and a proton, :math:`(z,3np)`.
    N_3N_P = 42

    #: Production of a neutron and two protons, :math:`(z,n2p)`.
    N_N_2P = 44

    #: Production of a neutron, a proton, and an alpha particle, :math:`(z,np\alpha)`.
    N_N_P_ALPHA = 45

    #: Production of two alpha particles, :math:`(z,2\alpha)`.
    N_2ALPHA = 108

    #: Production of three alpha particles, :math:`(z,3\alpha)`.
    N_3ALPHA = 109

    #: Production of two protons, :math:`(z,2p)`.
    N_2P = 111

    #: Production of a proton and an alpha particle, :math:`(z,p\alpha)`.
    N_P_ALPHA = 112

    #: Production of a triton and two alpha particles, :math:`(z,t2\alpha)`.
    N_T_2ALPHA = 113

    #: Production of a deuteron and two alpha particles, :math:`(z,d2\alpha)`.
    N_D_2ALPHA = 114

    #: Production of a proton and a deuteron, :math:`(z,pd)`.
    N_P_D = 115

    #: Production of a proton and a triton, :math:`(z,pt)`.
    N_P_T = 116

    #: Production of a deuteron and an alpha particle, :math:`(z,d\alpha)`.
    N_D_ALPHA = 117

    # Neutron disappearance (capture-like absorption, excludes fission).
    #: Neutron disappearance, :math:`(n,\mathrm{disap})`; the sum of MT 102–117, 155,
    #: 182, 191–193, and 197.
    NEUTRON_DISAPPEARANCE = 101

    # Resonance-parameter data (File 2); incident neutrons only.
    #: Resonance parameters, :math:`(n,\mathrm{RES})`, used to calculate cross sections
    #: at different temperatures in the resolved and unresolved energy ranges.
    RESONANCE_PARAMETERS = 151

    # High-energy multi-particle-emission open channels, allocated to cover
    # all reaction channels (within +/-10 mb) up to 60 MeV incident energy.
    #: Production of five neutrons, :math:`(z,5n)`.
    N_5N = 152

    #: Production of six neutrons, :math:`(z,6n)`.
    N_6N = 153

    #: Production of two neutrons and a triton, :math:`(z,2nt)`.
    N_2N_T = 154

    #: Production of a triton and an alpha particle, :math:`(z,t\alpha)`.
    N_T_ALPHA = 155

    #: Production of four neutrons and a proton, :math:`(z,4np)`.
    N_4N_P = 156

    #: Production of three neutrons and a deuteron, :math:`(z,3nd)`.
    N_3N_D = 157

    #: Production of a neutron, a deuteron, and an alpha particle, :math:`(z,nd\alpha)`.
    N_N_D_ALPHA = 158

    #: Production of two neutrons, a proton, and an alpha particle,
    #: :math:`(z,2np\alpha)`.
    N_2N_P_ALPHA = 159

    #: Production of seven neutrons, :math:`(z,7n)`.
    N_7N = 160

    #: Production of eight neutrons, :math:`(z,8n)`.
    N_8N = 161

    #: Production of five neutrons and a proton, :math:`(z,5np)`.
    N_5N_P = 162

    #: Production of six neutrons and a proton, :math:`(z,6np)`.
    N_6N_P = 163

    #: Production of seven neutrons and a proton, :math:`(z,7np)`.
    N_7N_P = 164

    #: Production of four neutrons and an alpha particle, :math:`(z,4n\alpha)`.
    N_4N_ALPHA = 165

    #: Production of five neutrons and an alpha particle, :math:`(z,5n\alpha)`.
    N_5N_ALPHA = 166

    #: Production of six neutrons and an alpha particle, :math:`(z,6n\alpha)`.
    N_6N_ALPHA = 167

    #: Production of seven neutrons and an alpha particle, :math:`(z,7n\alpha)`.
    N_7N_ALPHA = 168

    #: Production of four neutrons and a deuteron, :math:`(z,4nd)`.
    N_4N_D = 169

    #: Production of five neutrons and a deuteron, :math:`(z,5nd)`.
    N_5N_D = 170

    #: Production of six neutrons and a deuteron, :math:`(z,6nd)`.
    N_6N_D = 171

    #: Production of three neutrons and a triton, :math:`(z,3nt)`.
    N_3N_T = 172

    #: Production of four neutrons and a triton, :math:`(z,4nt)`.
    N_4N_T = 173

    #: Production of five neutrons and a triton, :math:`(z,5nt)`.
    N_5N_T = 174

    #: Production of six neutrons and a triton, :math:`(z,6nt)`.
    N_6N_T = 175

    #: Production of two neutrons and a helion, :math:`(z,2n{}^3\mathrm{He})`.
    N_2N_HE3 = 176

    #: Production of three neutrons and a helion, :math:`(z,3n{}^3\mathrm{He})`.
    N_3N_HE3 = 177

    #: Production of four neutrons and a helion, :math:`(z,4n{}^3\mathrm{He})`.
    N_4N_HE3 = 178

    #: Production of three neutrons and two protons, :math:`(z,3n2p)`.
    N_3N_2P = 179

    #: Production of three neutrons and two alpha particles, :math:`(z,3n2\alpha)`.
    N_3N_2ALPHA = 180

    #: Production of three neutrons, a proton, and an alpha particle,
    #: :math:`(z,3np\alpha)`.
    N_3N_P_ALPHA = 181

    #: Production of a deuteron and a triton, :math:`(z,dt)`.
    N_D_T = 182

    #: Production of a neutron, a proton, and a deuteron, :math:`(z,npd)`.
    N_N_P_D = 183

    #: Production of a neutron, a proton, and a triton, :math:`(z,npt)`.
    N_N_P_T = 184

    #: Production of a neutron, a deuteron, and a triton, :math:`(z,ndt)`.
    N_N_D_T = 185

    #: Production of a neutron, a proton, and a helion, :math:`(z,np{}^3\mathrm{He})`.
    N_N_P_HE3 = 186

    #: Production of a neutron, a deuteron, and a helion, :math:`(z,nd{}^3\mathrm{He})`.
    N_N_D_HE3 = 187

    #: Production of a neutron, a triton, and a helion, :math:`(z,nt{}^3\mathrm{He})`.
    N_N_T_HE3 = 188

    #: Production of a neutron, a triton, and an alpha particle, :math:`(z,nt\alpha)`.
    N_N_T_ALPHA = 189

    #: Production of two neutrons and two protons, :math:`(z,2n2p)`.
    N_2N_2P = 190

    #: Production of a proton and a helion, :math:`(z,p{}^3\mathrm{He})`.
    N_P_HE3 = 191

    #: Production of a deuteron and a helion, :math:`(z,d{}^3\mathrm{He})`.
    N_D_HE3 = 192

    #: Production of a helion and an alpha particle, :math:`(z,{}^3\mathrm{He}\alpha)`.
    N_HE3_ALPHA = 193

    #: Production of four neutrons and two protons, :math:`(z,4n2p)`.
    N_4N_2P = 194

    #: Production of four neutrons and two alpha particles, :math:`(z,4n2\alpha)`.
    N_4N_2ALPHA = 195

    #: Production of four neutrons, a proton, and an alpha particle,
    #: :math:`(z,4np\alpha)`.
    N_4N_P_ALPHA = 196

    #: Production of three protons, :math:`(z,3p)`.
    N_3P = 197

    #: Production of a neutron and three protons, :math:`(z,n3p)`.
    N_N_3P = 198

    #: Production of three neutrons, two protons, and an alpha particle,
    #: :math:`(z,3n2p\alpha)`.
    N_3N_2P_ALPHA = 199

    #: Production of five neutrons and two protons, :math:`(z,5n2p)`.
    N_5N_2P = 200

    # Redundant total-particle-production cross sections (derived files).
    #: Total neutron production, :math:`(z,Xn)`.
    TOTAL_NEUTRON_PRODUCTION = 201

    #: Total gamma-ray production, :math:`(z,X\gamma)`.
    TOTAL_GAMMA_PRODUCTION = 202

    #: Total proton production, :math:`(z,Xp)`.
    TOTAL_PROTON_PRODUCTION = 203

    #: Total deuteron production, :math:`(z,Xd)`.
    TOTAL_DEUTERON_PRODUCTION = 204

    #: Total triton production, :math:`(z,Xt)`.
    TOTAL_TRITON_PRODUCTION = 205

    #: Total helion production, :math:`(z,X{}^3\mathrm{He})`.
    TOTAL_HE3_PRODUCTION = 206

    #: Total alpha particle production, :math:`(z,X\alpha)`.
    TOTAL_ALPHA_PRODUCTION = 207

    #: Total positive pion production, :math:`(z,X\pi^+)`.
    TOTAL_PI_PLUS_PRODUCTION = 208

    #: Total neutral pion production, :math:`(z,X\pi^0)`.
    TOTAL_PI_ZERO_PRODUCTION = 209

    #: Total negative pion production, :math:`(z,X\pi^-)`.
    TOTAL_PI_MINUS_PRODUCTION = 210

    #: Total positive muon production, :math:`(z,X\mu^+)`.
    TOTAL_MU_PLUS_PRODUCTION = 211

    #: Total negative muon production, :math:`(z,X\mu^-)`.
    TOTAL_MU_MINUS_PRODUCTION = 212

    #: Total positive kaon production, :math:`(z,XK^+)`.
    TOTAL_KAON_PLUS_PRODUCTION = 213

    #: Total long-lived neutral kaon production, :math:`(z,XK^0_L)`.
    TOTAL_KAON_ZERO_LONG_PRODUCTION = 214

    #: Total short-lived neutral kaon production, :math:`(z,XK^0_S)`.
    TOTAL_KAON_ZERO_SHORT_PRODUCTION = 215

    #: Total negative kaon production, :math:`(z,XK^-)`.
    TOTAL_KAON_MINUS_PRODUCTION = 216

    #: Total antiproton production, :math:`(z,X\bar{p})`.
    TOTAL_ANTIPROTON_PRODUCTION = 217

    #: Total antineutron production, :math:`(z,X\bar{n})`.
    TOTAL_ANTINEUTRON_PRODUCTION = 218

    # Elastic-scattering slowing-down moments (derived files only).
    #: Average cosine of the scattering angle in the laboratory system,
    #: :math:`\bar{\mu}`, for elastic scattering of neutrons.
    AVERAGE_COSINE_ELASTIC = 251

    #: Average logarithmic energy decrement, :math:`\xi`, for elastic scattering of
    #: neutrons.
    AVERAGE_LOG_ENERGY_DECREMENT_ELASTIC = 252

    #: The average of the square of the logarithmic energy decrement divided by twice
    #: the average logarithmic energy decrement,
    #: :math:`\gamma = \overline{\xi^2} / 2\bar{\xi}`, for elastic scattering of
    #: neutrons.
    AVERAGE_ENERGY_DECREMENT_RATIO_ELASTIC = 253

    # Fission nu-bar, yield, and decay data.
    #: Average total (prompt plus delayed) number of neutrons released per fission,
    #: :math:`\bar{\nu}_T`.
    NU_TOTAL = 452

    #: Independent fission product yields, :math:`Y_I`.
    FISSION_YIELD_INDEPENDENT = 454

    #: Average number of delayed neutrons released per fission, :math:`\bar{\nu}_d`.
    NU_DELAYED = 455

    #: Average number of prompt neutrons released per fission, :math:`\bar{\nu}_p`.
    NU_PROMPT = 456

    #: Radioactive decay data, such as the decay constant :math:`\lambda`.
    RADIOACTIVE_DECAY_DATA = 457

    #: Energy release in fission for incident neutrons, :math:`Q_f`.
    FISSION_ENERGY_RELEASE = 458

    #: Cumulative fission product yields, :math:`Y_C`.
    FISSION_YIELD_CUMULATIVE = 459

    #: Delayed fission photons, :math:`\gamma_d`.
    DELAYED_FISSION_PHOTONS = 460

    # Photo-/electro-atomic interaction data (incident photons/electrons
    # only, never incident neutrons; kept plainly-named for that reason).
    #: Total charged-particle stopping power, :math:`-dE/dx`.
    TOTAL_CHARGED_PARTICLE_STOPPING_POWER = 500

    #: Total photo- or electro-atomic interaction, :math:`\sigma_t`.
    TOTAL_ATOMIC_INTERACTION = 501

    #: Photon coherent scattering, :math:`\sigma_{coh}`.
    PHOTON_COHERENT_SCATTERING = 502

    #: Photon incoherent scattering, :math:`\sigma_{incoh}`.
    PHOTON_INCOHERENT_SCATTERING = 504

    #: Imaginary scattering factor, :math:`f''`.
    IMAGINARY_SCATTERING_FACTOR = 505

    #: Real scattering factor, :math:`f'`.
    REAL_SCATTERING_FACTOR = 506

    #: Pair production in the field of an electron, :math:`\sigma_{pp,e}`.
    PAIR_PRODUCTION_ELECTRON_FIELD = 515

    #: Total pair production, :math:`\sigma_{pp} = \sigma_{pp,e} + \sigma_{pp,n}`; the
    #: sum of MT 515 and 517.
    PAIR_PRODUCTION_TOTAL = 516

    #: Pair production in the field of the nucleus, :math:`\sigma_{pp,n}`.
    PAIR_PRODUCTION_NUCLEAR_FIELD = 517

    #: Ionization, the sum over all subshells, :math:`\sum_i \sigma_i`; the sum of MT
    #: 534–572.
    IONIZATION_TOTAL = 522

    #: Photo-excitation cross section, :math:`\sigma_{exc}`.
    PHOTOEXCITATION = 523

    #: Large-angle electron scattering, :math:`\sigma_{la}`.
    LARGE_ANGLE_SCATTERING = 525

    #: Total electro-atomic scattering, :math:`\sigma_{el}`.
    TOTAL_ELECTRO_ATOMIC_SCATTERING = 526

    #: Electro-atomic bremsstrahlung, :math:`\sigma_{brem}`.
    ELECTRO_ATOMIC_BREMSSTRAHLUNG = 527

    #: Electro-atomic excitation cross section, :math:`\sigma_{exc}`.
    ELECTRO_ATOMIC_EXCITATION = 528

    #: Atomic relaxation data, such as fluorescence and Auger transitions.
    ATOMIC_RELAXATION_DATA = 533

    # Atomic-subshell photoelectric/electro-atomic cross sections.
    #: Photoelectric or electro-atomic cross section of the K (:math:`1s_{1/2}`)
    #: subshell.
    SUBSHELL_K = 534

    #: Photoelectric or electro-atomic cross section of the L1 (:math:`2s_{1/2}`)
    #: subshell.
    SUBSHELL_L1 = 535

    #: Photoelectric or electro-atomic cross section of the L2 (:math:`2p_{1/2}`)
    #: subshell.
    SUBSHELL_L2 = 536

    #: Photoelectric or electro-atomic cross section of the L3 (:math:`2p_{3/2}`)
    #: subshell.
    SUBSHELL_L3 = 537

    #: Photoelectric or electro-atomic cross section of the M1 (:math:`3s_{1/2}`)
    #: subshell.
    SUBSHELL_M1 = 538

    #: Photoelectric or electro-atomic cross section of the M2 (:math:`3p_{1/2}`)
    #: subshell.
    SUBSHELL_M2 = 539

    #: Photoelectric or electro-atomic cross section of the M3 (:math:`3p_{3/2}`)
    #: subshell.
    SUBSHELL_M3 = 540

    #: Photoelectric or electro-atomic cross section of the M4 (:math:`3d_{3/2}`)
    #: subshell.
    SUBSHELL_M4 = 541

    #: Photoelectric or electro-atomic cross section of the M5 (:math:`3d_{5/2}`)
    #: subshell.
    SUBSHELL_M5 = 542

    #: Photoelectric or electro-atomic cross section of the N1 (:math:`4s_{1/2}`)
    #: subshell.
    SUBSHELL_N1 = 543

    #: Photoelectric or electro-atomic cross section of the N2 (:math:`4p_{1/2}`)
    #: subshell.
    SUBSHELL_N2 = 544

    #: Photoelectric or electro-atomic cross section of the N3 (:math:`4p_{3/2}`)
    #: subshell.
    SUBSHELL_N3 = 545

    #: Photoelectric or electro-atomic cross section of the N4 (:math:`4d_{3/2}`)
    #: subshell.
    SUBSHELL_N4 = 546

    #: Photoelectric or electro-atomic cross section of the N5 (:math:`4d_{5/2}`)
    #: subshell.
    SUBSHELL_N5 = 547

    #: Photoelectric or electro-atomic cross section of the N6 (:math:`4f_{5/2}`)
    #: subshell.
    SUBSHELL_N6 = 548

    #: Photoelectric or electro-atomic cross section of the N7 (:math:`4f_{7/2}`)
    #: subshell.
    SUBSHELL_N7 = 549

    #: Photoelectric or electro-atomic cross section of the O1 (:math:`5s_{1/2}`)
    #: subshell.
    SUBSHELL_O1 = 550

    #: Photoelectric or electro-atomic cross section of the O2 (:math:`5p_{1/2}`)
    #: subshell.
    SUBSHELL_O2 = 551

    #: Photoelectric or electro-atomic cross section of the O3 (:math:`5p_{3/2}`)
    #: subshell.
    SUBSHELL_O3 = 552

    #: Photoelectric or electro-atomic cross section of the O4 (:math:`5d_{3/2}`)
    #: subshell.
    SUBSHELL_O4 = 553

    #: Photoelectric or electro-atomic cross section of the O5 (:math:`5d_{5/2}`)
    #: subshell.
    SUBSHELL_O5 = 554

    #: Photoelectric or electro-atomic cross section of the O6 (:math:`5f_{5/2}`)
    #: subshell.
    SUBSHELL_O6 = 555

    #: Photoelectric or electro-atomic cross section of the O7 (:math:`5f_{7/2}`)
    #: subshell.
    SUBSHELL_O7 = 556

    #: Photoelectric or electro-atomic cross section of the O8 (:math:`5g_{7/2}`)
    #: subshell.
    SUBSHELL_O8 = 557

    #: Photoelectric or electro-atomic cross section of the O9 (:math:`5g_{9/2}`)
    #: subshell.
    SUBSHELL_O9 = 558

    #: Photoelectric or electro-atomic cross section of the P1 (:math:`6s_{1/2}`)
    #: subshell.
    SUBSHELL_P1 = 559

    #: Photoelectric or electro-atomic cross section of the P2 (:math:`6p_{1/2}`)
    #: subshell.
    SUBSHELL_P2 = 560

    #: Photoelectric or electro-atomic cross section of the P3 (:math:`6p_{3/2}`)
    #: subshell.
    SUBSHELL_P3 = 561

    #: Photoelectric or electro-atomic cross section of the P4 (:math:`6d_{3/2}`)
    #: subshell.
    SUBSHELL_P4 = 562

    #: Photoelectric or electro-atomic cross section of the P5 (:math:`6d_{5/2}`)
    #: subshell.
    SUBSHELL_P5 = 563

    #: Photoelectric or electro-atomic cross section of the P6 (:math:`6f_{5/2}`)
    #: subshell.
    SUBSHELL_P6 = 564

    #: Photoelectric or electro-atomic cross section of the P7 (:math:`6f_{7/2}`)
    #: subshell.
    SUBSHELL_P7 = 565

    #: Photoelectric or electro-atomic cross section of the P8 (:math:`6g_{7/2}`)
    #: subshell.
    SUBSHELL_P8 = 566

    #: Photoelectric or electro-atomic cross section of the P9 (:math:`6g_{9/2}`)
    #: subshell.
    SUBSHELL_P9 = 567

    #: Photoelectric or electro-atomic cross section of the P10 (:math:`6h_{9/2}`)
    #: subshell.
    SUBSHELL_P10 = 568

    #: Photoelectric or electro-atomic cross section of the P11 (:math:`6h_{11/2}`)
    #: subshell.
    SUBSHELL_P11 = 569

    #: Photoelectric or electro-atomic cross section of the Q1 (:math:`7s_{1/2}`)
    #: subshell.
    SUBSHELL_Q1 = 570

    #: Photoelectric or electro-atomic cross section of the Q2 (:math:`7p_{1/2}`)
    #: subshell.
    SUBSHELL_Q2 = 571

    #: Photoelectric or electro-atomic cross section of the Q3 (:math:`7p_{3/2}`)
    #: subshell.
    SUBSHELL_Q3 = 572

    # (n,n') to individual discrete excited levels of the residual nucleus,
    # and the continuum remainder; sum to Reaction.INELASTIC_SCATTER (MT 4).
    # No L00/MT 50 (ground state) for incident neutrons -- that's elastic
    # scattering, Reaction.ELASTIC.
    #: Production of a neutron, leaving the residual nucleus in the 1st excited state,
    #: :math:`(z,n_{1})`.
    INELASTIC_SCATTER_L01 = 51

    #: Production of a neutron, leaving the residual nucleus in the 2nd excited state,
    #: :math:`(z,n_{2})`.
    INELASTIC_SCATTER_L02 = 52

    #: Production of a neutron, leaving the residual nucleus in the 3rd excited state,
    #: :math:`(z,n_{3})`.
    INELASTIC_SCATTER_L03 = 53

    #: Production of a neutron, leaving the residual nucleus in the 4th excited state,
    #: :math:`(z,n_{4})`.
    INELASTIC_SCATTER_L04 = 54

    #: Production of a neutron, leaving the residual nucleus in the 5th excited state,
    #: :math:`(z,n_{5})`.
    INELASTIC_SCATTER_L05 = 55

    #: Production of a neutron, leaving the residual nucleus in the 6th excited state,
    #: :math:`(z,n_{6})`.
    INELASTIC_SCATTER_L06 = 56

    #: Production of a neutron, leaving the residual nucleus in the 7th excited state,
    #: :math:`(z,n_{7})`.
    INELASTIC_SCATTER_L07 = 57

    #: Production of a neutron, leaving the residual nucleus in the 8th excited state,
    #: :math:`(z,n_{8})`.
    INELASTIC_SCATTER_L08 = 58

    #: Production of a neutron, leaving the residual nucleus in the 9th excited state,
    #: :math:`(z,n_{9})`.
    INELASTIC_SCATTER_L09 = 59

    #: Production of a neutron, leaving the residual nucleus in the 10th excited state,
    #: :math:`(z,n_{10})`.
    INELASTIC_SCATTER_L10 = 60

    #: Production of a neutron, leaving the residual nucleus in the 11th excited state,
    #: :math:`(z,n_{11})`.
    INELASTIC_SCATTER_L11 = 61

    #: Production of a neutron, leaving the residual nucleus in the 12th excited state,
    #: :math:`(z,n_{12})`.
    INELASTIC_SCATTER_L12 = 62

    #: Production of a neutron, leaving the residual nucleus in the 13th excited state,
    #: :math:`(z,n_{13})`.
    INELASTIC_SCATTER_L13 = 63

    #: Production of a neutron, leaving the residual nucleus in the 14th excited state,
    #: :math:`(z,n_{14})`.
    INELASTIC_SCATTER_L14 = 64

    #: Production of a neutron, leaving the residual nucleus in the 15th excited state,
    #: :math:`(z,n_{15})`.
    INELASTIC_SCATTER_L15 = 65

    #: Production of a neutron, leaving the residual nucleus in the 16th excited state,
    #: :math:`(z,n_{16})`.
    INELASTIC_SCATTER_L16 = 66

    #: Production of a neutron, leaving the residual nucleus in the 17th excited state,
    #: :math:`(z,n_{17})`.
    INELASTIC_SCATTER_L17 = 67

    #: Production of a neutron, leaving the residual nucleus in the 18th excited state,
    #: :math:`(z,n_{18})`.
    INELASTIC_SCATTER_L18 = 68

    #: Production of a neutron, leaving the residual nucleus in the 19th excited state,
    #: :math:`(z,n_{19})`.
    INELASTIC_SCATTER_L19 = 69

    #: Production of a neutron, leaving the residual nucleus in the 20th excited state,
    #: :math:`(z,n_{20})`.
    INELASTIC_SCATTER_L20 = 70

    #: Production of a neutron, leaving the residual nucleus in the 21st excited state,
    #: :math:`(z,n_{21})`.
    INELASTIC_SCATTER_L21 = 71

    #: Production of a neutron, leaving the residual nucleus in the 22nd excited state,
    #: :math:`(z,n_{22})`.
    INELASTIC_SCATTER_L22 = 72

    #: Production of a neutron, leaving the residual nucleus in the 23rd excited state,
    #: :math:`(z,n_{23})`.
    INELASTIC_SCATTER_L23 = 73

    #: Production of a neutron, leaving the residual nucleus in the 24th excited state,
    #: :math:`(z,n_{24})`.
    INELASTIC_SCATTER_L24 = 74

    #: Production of a neutron, leaving the residual nucleus in the 25th excited state,
    #: :math:`(z,n_{25})`.
    INELASTIC_SCATTER_L25 = 75

    #: Production of a neutron, leaving the residual nucleus in the 26th excited state,
    #: :math:`(z,n_{26})`.
    INELASTIC_SCATTER_L26 = 76

    #: Production of a neutron, leaving the residual nucleus in the 27th excited state,
    #: :math:`(z,n_{27})`.
    INELASTIC_SCATTER_L27 = 77

    #: Production of a neutron, leaving the residual nucleus in the 28th excited state,
    #: :math:`(z,n_{28})`.
    INELASTIC_SCATTER_L28 = 78

    #: Production of a neutron, leaving the residual nucleus in the 29th excited state,
    #: :math:`(z,n_{29})`.
    INELASTIC_SCATTER_L29 = 79

    #: Production of a neutron, leaving the residual nucleus in the 30th excited state,
    #: :math:`(z,n_{30})`.
    INELASTIC_SCATTER_L30 = 80

    #: Production of a neutron, leaving the residual nucleus in the 31st excited state,
    #: :math:`(z,n_{31})`.
    INELASTIC_SCATTER_L31 = 81

    #: Production of a neutron, leaving the residual nucleus in the 32nd excited state,
    #: :math:`(z,n_{32})`.
    INELASTIC_SCATTER_L32 = 82

    #: Production of a neutron, leaving the residual nucleus in the 33rd excited state,
    #: :math:`(z,n_{33})`.
    INELASTIC_SCATTER_L33 = 83

    #: Production of a neutron, leaving the residual nucleus in the 34th excited state,
    #: :math:`(z,n_{34})`.
    INELASTIC_SCATTER_L34 = 84

    #: Production of a neutron, leaving the residual nucleus in the 35th excited state,
    #: :math:`(z,n_{35})`.
    INELASTIC_SCATTER_L35 = 85

    #: Production of a neutron, leaving the residual nucleus in the 36th excited state,
    #: :math:`(z,n_{36})`.
    INELASTIC_SCATTER_L36 = 86

    #: Production of a neutron, leaving the residual nucleus in the 37th excited state,
    #: :math:`(z,n_{37})`.
    INELASTIC_SCATTER_L37 = 87

    #: Production of a neutron, leaving the residual nucleus in the 38th excited state,
    #: :math:`(z,n_{38})`.
    INELASTIC_SCATTER_L38 = 88

    #: Production of a neutron, leaving the residual nucleus in the 39th excited state,
    #: :math:`(z,n_{39})`.
    INELASTIC_SCATTER_L39 = 89

    #: Production of a neutron, leaving the residual nucleus in the 40th excited state,
    #: :math:`(z,n_{40})`.
    INELASTIC_SCATTER_L40 = 90

    #: Production of a neutron in the continuum, not included in the discrete levels,
    #: :math:`(z,n_c)`.
    INELASTIC_SCATTER_CONTINUUM = 91

    # (n,p) to individual discrete levels (L00 = ground state) and the
    # continuum remainder; sum to Reaction.N_P (MT 103).
    #: Production of a proton, leaving the residual nucleus in the ground state,
    #: :math:`(z,p_0)`.
    N_P_L00 = 600

    #: Production of a proton, leaving the residual nucleus in the 1st excited state,
    #: :math:`(z,p_{1})`.
    N_P_L01 = 601

    #: Production of a proton, leaving the residual nucleus in the 2nd excited state,
    #: :math:`(z,p_{2})`.
    N_P_L02 = 602

    #: Production of a proton, leaving the residual nucleus in the 3rd excited state,
    #: :math:`(z,p_{3})`.
    N_P_L03 = 603

    #: Production of a proton, leaving the residual nucleus in the 4th excited state,
    #: :math:`(z,p_{4})`.
    N_P_L04 = 604

    #: Production of a proton, leaving the residual nucleus in the 5th excited state,
    #: :math:`(z,p_{5})`.
    N_P_L05 = 605

    #: Production of a proton, leaving the residual nucleus in the 6th excited state,
    #: :math:`(z,p_{6})`.
    N_P_L06 = 606

    #: Production of a proton, leaving the residual nucleus in the 7th excited state,
    #: :math:`(z,p_{7})`.
    N_P_L07 = 607

    #: Production of a proton, leaving the residual nucleus in the 8th excited state,
    #: :math:`(z,p_{8})`.
    N_P_L08 = 608

    #: Production of a proton, leaving the residual nucleus in the 9th excited state,
    #: :math:`(z,p_{9})`.
    N_P_L09 = 609

    #: Production of a proton, leaving the residual nucleus in the 10th excited state,
    #: :math:`(z,p_{10})`.
    N_P_L10 = 610

    #: Production of a proton, leaving the residual nucleus in the 11th excited state,
    #: :math:`(z,p_{11})`.
    N_P_L11 = 611

    #: Production of a proton, leaving the residual nucleus in the 12th excited state,
    #: :math:`(z,p_{12})`.
    N_P_L12 = 612

    #: Production of a proton, leaving the residual nucleus in the 13th excited state,
    #: :math:`(z,p_{13})`.
    N_P_L13 = 613

    #: Production of a proton, leaving the residual nucleus in the 14th excited state,
    #: :math:`(z,p_{14})`.
    N_P_L14 = 614

    #: Production of a proton, leaving the residual nucleus in the 15th excited state,
    #: :math:`(z,p_{15})`.
    N_P_L15 = 615

    #: Production of a proton, leaving the residual nucleus in the 16th excited state,
    #: :math:`(z,p_{16})`.
    N_P_L16 = 616

    #: Production of a proton, leaving the residual nucleus in the 17th excited state,
    #: :math:`(z,p_{17})`.
    N_P_L17 = 617

    #: Production of a proton, leaving the residual nucleus in the 18th excited state,
    #: :math:`(z,p_{18})`.
    N_P_L18 = 618

    #: Production of a proton, leaving the residual nucleus in the 19th excited state,
    #: :math:`(z,p_{19})`.
    N_P_L19 = 619

    #: Production of a proton, leaving the residual nucleus in the 20th excited state,
    #: :math:`(z,p_{20})`.
    N_P_L20 = 620

    #: Production of a proton, leaving the residual nucleus in the 21st excited state,
    #: :math:`(z,p_{21})`.
    N_P_L21 = 621

    #: Production of a proton, leaving the residual nucleus in the 22nd excited state,
    #: :math:`(z,p_{22})`.
    N_P_L22 = 622

    #: Production of a proton, leaving the residual nucleus in the 23rd excited state,
    #: :math:`(z,p_{23})`.
    N_P_L23 = 623

    #: Production of a proton, leaving the residual nucleus in the 24th excited state,
    #: :math:`(z,p_{24})`.
    N_P_L24 = 624

    #: Production of a proton, leaving the residual nucleus in the 25th excited state,
    #: :math:`(z,p_{25})`.
    N_P_L25 = 625

    #: Production of a proton, leaving the residual nucleus in the 26th excited state,
    #: :math:`(z,p_{26})`.
    N_P_L26 = 626

    #: Production of a proton, leaving the residual nucleus in the 27th excited state,
    #: :math:`(z,p_{27})`.
    N_P_L27 = 627

    #: Production of a proton, leaving the residual nucleus in the 28th excited state,
    #: :math:`(z,p_{28})`.
    N_P_L28 = 628

    #: Production of a proton, leaving the residual nucleus in the 29th excited state,
    #: :math:`(z,p_{29})`.
    N_P_L29 = 629

    #: Production of a proton, leaving the residual nucleus in the 30th excited state,
    #: :math:`(z,p_{30})`.
    N_P_L30 = 630

    #: Production of a proton, leaving the residual nucleus in the 31st excited state,
    #: :math:`(z,p_{31})`.
    N_P_L31 = 631

    #: Production of a proton, leaving the residual nucleus in the 32nd excited state,
    #: :math:`(z,p_{32})`.
    N_P_L32 = 632

    #: Production of a proton, leaving the residual nucleus in the 33rd excited state,
    #: :math:`(z,p_{33})`.
    N_P_L33 = 633

    #: Production of a proton, leaving the residual nucleus in the 34th excited state,
    #: :math:`(z,p_{34})`.
    N_P_L34 = 634

    #: Production of a proton, leaving the residual nucleus in the 35th excited state,
    #: :math:`(z,p_{35})`.
    N_P_L35 = 635

    #: Production of a proton, leaving the residual nucleus in the 36th excited state,
    #: :math:`(z,p_{36})`.
    N_P_L36 = 636

    #: Production of a proton, leaving the residual nucleus in the 37th excited state,
    #: :math:`(z,p_{37})`.
    N_P_L37 = 637

    #: Production of a proton, leaving the residual nucleus in the 38th excited state,
    #: :math:`(z,p_{38})`.
    N_P_L38 = 638

    #: Production of a proton, leaving the residual nucleus in the 39th excited state,
    #: :math:`(z,p_{39})`.
    N_P_L39 = 639

    #: Production of a proton, leaving the residual nucleus in the 40th excited state,
    #: :math:`(z,p_{40})`.
    N_P_L40 = 640

    #: Production of a proton, leaving the residual nucleus in the 41st excited state,
    #: :math:`(z,p_{41})`.
    N_P_L41 = 641

    #: Production of a proton, leaving the residual nucleus in the 42nd excited state,
    #: :math:`(z,p_{42})`.
    N_P_L42 = 642

    #: Production of a proton, leaving the residual nucleus in the 43rd excited state,
    #: :math:`(z,p_{43})`.
    N_P_L43 = 643

    #: Production of a proton, leaving the residual nucleus in the 44th excited state,
    #: :math:`(z,p_{44})`.
    N_P_L44 = 644

    #: Production of a proton, leaving the residual nucleus in the 45th excited state,
    #: :math:`(z,p_{45})`.
    N_P_L45 = 645

    #: Production of a proton, leaving the residual nucleus in the 46th excited state,
    #: :math:`(z,p_{46})`.
    N_P_L46 = 646

    #: Production of a proton, leaving the residual nucleus in the 47th excited state,
    #: :math:`(z,p_{47})`.
    N_P_L47 = 647

    #: Production of a proton, leaving the residual nucleus in the 48th excited state,
    #: :math:`(z,p_{48})`.
    N_P_L48 = 648

    #: Production of a proton in the continuum, not included in the discrete levels,
    #: :math:`(z,p_c)`.
    N_P_CONTINUUM = 649

    # (n,d) to individual discrete levels (L00 = ground state) and the
    # continuum remainder; sum to Reaction.N_D (MT 104).
    #: Production of a deuteron, leaving the residual nucleus in the ground state,
    #: :math:`(z,d_0)`.
    N_D_L00 = 650

    #: Production of a deuteron, leaving the residual nucleus in the 1st excited state,
    #: :math:`(z,d_{1})`.
    N_D_L01 = 651

    #: Production of a deuteron, leaving the residual nucleus in the 2nd excited state,
    #: :math:`(z,d_{2})`.
    N_D_L02 = 652

    #: Production of a deuteron, leaving the residual nucleus in the 3rd excited state,
    #: :math:`(z,d_{3})`.
    N_D_L03 = 653

    #: Production of a deuteron, leaving the residual nucleus in the 4th excited state,
    #: :math:`(z,d_{4})`.
    N_D_L04 = 654

    #: Production of a deuteron, leaving the residual nucleus in the 5th excited state,
    #: :math:`(z,d_{5})`.
    N_D_L05 = 655

    #: Production of a deuteron, leaving the residual nucleus in the 6th excited state,
    #: :math:`(z,d_{6})`.
    N_D_L06 = 656

    #: Production of a deuteron, leaving the residual nucleus in the 7th excited state,
    #: :math:`(z,d_{7})`.
    N_D_L07 = 657

    #: Production of a deuteron, leaving the residual nucleus in the 8th excited state,
    #: :math:`(z,d_{8})`.
    N_D_L08 = 658

    #: Production of a deuteron, leaving the residual nucleus in the 9th excited state,
    #: :math:`(z,d_{9})`.
    N_D_L09 = 659

    #: Production of a deuteron, leaving the residual nucleus in the 10th excited state,
    #: :math:`(z,d_{10})`.
    N_D_L10 = 660

    #: Production of a deuteron, leaving the residual nucleus in the 11th excited state,
    #: :math:`(z,d_{11})`.
    N_D_L11 = 661

    #: Production of a deuteron, leaving the residual nucleus in the 12th excited state,
    #: :math:`(z,d_{12})`.
    N_D_L12 = 662

    #: Production of a deuteron, leaving the residual nucleus in the 13th excited state,
    #: :math:`(z,d_{13})`.
    N_D_L13 = 663

    #: Production of a deuteron, leaving the residual nucleus in the 14th excited state,
    #: :math:`(z,d_{14})`.
    N_D_L14 = 664

    #: Production of a deuteron, leaving the residual nucleus in the 15th excited state,
    #: :math:`(z,d_{15})`.
    N_D_L15 = 665

    #: Production of a deuteron, leaving the residual nucleus in the 16th excited state,
    #: :math:`(z,d_{16})`.
    N_D_L16 = 666

    #: Production of a deuteron, leaving the residual nucleus in the 17th excited state,
    #: :math:`(z,d_{17})`.
    N_D_L17 = 667

    #: Production of a deuteron, leaving the residual nucleus in the 18th excited state,
    #: :math:`(z,d_{18})`.
    N_D_L18 = 668

    #: Production of a deuteron, leaving the residual nucleus in the 19th excited state,
    #: :math:`(z,d_{19})`.
    N_D_L19 = 669

    #: Production of a deuteron, leaving the residual nucleus in the 20th excited state,
    #: :math:`(z,d_{20})`.
    N_D_L20 = 670

    #: Production of a deuteron, leaving the residual nucleus in the 21st excited state,
    #: :math:`(z,d_{21})`.
    N_D_L21 = 671

    #: Production of a deuteron, leaving the residual nucleus in the 22nd excited state,
    #: :math:`(z,d_{22})`.
    N_D_L22 = 672

    #: Production of a deuteron, leaving the residual nucleus in the 23rd excited state,
    #: :math:`(z,d_{23})`.
    N_D_L23 = 673

    #: Production of a deuteron, leaving the residual nucleus in the 24th excited state,
    #: :math:`(z,d_{24})`.
    N_D_L24 = 674

    #: Production of a deuteron, leaving the residual nucleus in the 25th excited state,
    #: :math:`(z,d_{25})`.
    N_D_L25 = 675

    #: Production of a deuteron, leaving the residual nucleus in the 26th excited state,
    #: :math:`(z,d_{26})`.
    N_D_L26 = 676

    #: Production of a deuteron, leaving the residual nucleus in the 27th excited state,
    #: :math:`(z,d_{27})`.
    N_D_L27 = 677

    #: Production of a deuteron, leaving the residual nucleus in the 28th excited state,
    #: :math:`(z,d_{28})`.
    N_D_L28 = 678

    #: Production of a deuteron, leaving the residual nucleus in the 29th excited state,
    #: :math:`(z,d_{29})`.
    N_D_L29 = 679

    #: Production of a deuteron, leaving the residual nucleus in the 30th excited state,
    #: :math:`(z,d_{30})`.
    N_D_L30 = 680

    #: Production of a deuteron, leaving the residual nucleus in the 31st excited state,
    #: :math:`(z,d_{31})`.
    N_D_L31 = 681

    #: Production of a deuteron, leaving the residual nucleus in the 32nd excited state,
    #: :math:`(z,d_{32})`.
    N_D_L32 = 682

    #: Production of a deuteron, leaving the residual nucleus in the 33rd excited state,
    #: :math:`(z,d_{33})`.
    N_D_L33 = 683

    #: Production of a deuteron, leaving the residual nucleus in the 34th excited state,
    #: :math:`(z,d_{34})`.
    N_D_L34 = 684

    #: Production of a deuteron, leaving the residual nucleus in the 35th excited state,
    #: :math:`(z,d_{35})`.
    N_D_L35 = 685

    #: Production of a deuteron, leaving the residual nucleus in the 36th excited state,
    #: :math:`(z,d_{36})`.
    N_D_L36 = 686

    #: Production of a deuteron, leaving the residual nucleus in the 37th excited state,
    #: :math:`(z,d_{37})`.
    N_D_L37 = 687

    #: Production of a deuteron, leaving the residual nucleus in the 38th excited state,
    #: :math:`(z,d_{38})`.
    N_D_L38 = 688

    #: Production of a deuteron, leaving the residual nucleus in the 39th excited state,
    #: :math:`(z,d_{39})`.
    N_D_L39 = 689

    #: Production of a deuteron, leaving the residual nucleus in the 40th excited state,
    #: :math:`(z,d_{40})`.
    N_D_L40 = 690

    #: Production of a deuteron, leaving the residual nucleus in the 41st excited state,
    #: :math:`(z,d_{41})`.
    N_D_L41 = 691

    #: Production of a deuteron, leaving the residual nucleus in the 42nd excited state,
    #: :math:`(z,d_{42})`.
    N_D_L42 = 692

    #: Production of a deuteron, leaving the residual nucleus in the 43rd excited state,
    #: :math:`(z,d_{43})`.
    N_D_L43 = 693

    #: Production of a deuteron, leaving the residual nucleus in the 44th excited state,
    #: :math:`(z,d_{44})`.
    N_D_L44 = 694

    #: Production of a deuteron, leaving the residual nucleus in the 45th excited state,
    #: :math:`(z,d_{45})`.
    N_D_L45 = 695

    #: Production of a deuteron, leaving the residual nucleus in the 46th excited state,
    #: :math:`(z,d_{46})`.
    N_D_L46 = 696

    #: Production of a deuteron, leaving the residual nucleus in the 47th excited state,
    #: :math:`(z,d_{47})`.
    N_D_L47 = 697

    #: Production of a deuteron, leaving the residual nucleus in the 48th excited state,
    #: :math:`(z,d_{48})`.
    N_D_L48 = 698

    #: Production of a deuteron in the continuum, not included in the discrete levels,
    #: :math:`(z,d_c)`.
    N_D_CONTINUUM = 699

    # (n,t) to individual discrete levels (L00 = ground state) and the
    # continuum remainder; sum to Reaction.N_T (MT 105).
    #: Production of a triton, leaving the residual nucleus in the ground state,
    #: :math:`(z,t_0)`.
    N_T_L00 = 700

    #: Production of a triton, leaving the residual nucleus in the 1st excited state,
    #: :math:`(z,t_{1})`.
    N_T_L01 = 701

    #: Production of a triton, leaving the residual nucleus in the 2nd excited state,
    #: :math:`(z,t_{2})`.
    N_T_L02 = 702

    #: Production of a triton, leaving the residual nucleus in the 3rd excited state,
    #: :math:`(z,t_{3})`.
    N_T_L03 = 703

    #: Production of a triton, leaving the residual nucleus in the 4th excited state,
    #: :math:`(z,t_{4})`.
    N_T_L04 = 704

    #: Production of a triton, leaving the residual nucleus in the 5th excited state,
    #: :math:`(z,t_{5})`.
    N_T_L05 = 705

    #: Production of a triton, leaving the residual nucleus in the 6th excited state,
    #: :math:`(z,t_{6})`.
    N_T_L06 = 706

    #: Production of a triton, leaving the residual nucleus in the 7th excited state,
    #: :math:`(z,t_{7})`.
    N_T_L07 = 707

    #: Production of a triton, leaving the residual nucleus in the 8th excited state,
    #: :math:`(z,t_{8})`.
    N_T_L08 = 708

    #: Production of a triton, leaving the residual nucleus in the 9th excited state,
    #: :math:`(z,t_{9})`.
    N_T_L09 = 709

    #: Production of a triton, leaving the residual nucleus in the 10th excited state,
    #: :math:`(z,t_{10})`.
    N_T_L10 = 710

    #: Production of a triton, leaving the residual nucleus in the 11th excited state,
    #: :math:`(z,t_{11})`.
    N_T_L11 = 711

    #: Production of a triton, leaving the residual nucleus in the 12th excited state,
    #: :math:`(z,t_{12})`.
    N_T_L12 = 712

    #: Production of a triton, leaving the residual nucleus in the 13th excited state,
    #: :math:`(z,t_{13})`.
    N_T_L13 = 713

    #: Production of a triton, leaving the residual nucleus in the 14th excited state,
    #: :math:`(z,t_{14})`.
    N_T_L14 = 714

    #: Production of a triton, leaving the residual nucleus in the 15th excited state,
    #: :math:`(z,t_{15})`.
    N_T_L15 = 715

    #: Production of a triton, leaving the residual nucleus in the 16th excited state,
    #: :math:`(z,t_{16})`.
    N_T_L16 = 716

    #: Production of a triton, leaving the residual nucleus in the 17th excited state,
    #: :math:`(z,t_{17})`.
    N_T_L17 = 717

    #: Production of a triton, leaving the residual nucleus in the 18th excited state,
    #: :math:`(z,t_{18})`.
    N_T_L18 = 718

    #: Production of a triton, leaving the residual nucleus in the 19th excited state,
    #: :math:`(z,t_{19})`.
    N_T_L19 = 719

    #: Production of a triton, leaving the residual nucleus in the 20th excited state,
    #: :math:`(z,t_{20})`.
    N_T_L20 = 720

    #: Production of a triton, leaving the residual nucleus in the 21st excited state,
    #: :math:`(z,t_{21})`.
    N_T_L21 = 721

    #: Production of a triton, leaving the residual nucleus in the 22nd excited state,
    #: :math:`(z,t_{22})`.
    N_T_L22 = 722

    #: Production of a triton, leaving the residual nucleus in the 23rd excited state,
    #: :math:`(z,t_{23})`.
    N_T_L23 = 723

    #: Production of a triton, leaving the residual nucleus in the 24th excited state,
    #: :math:`(z,t_{24})`.
    N_T_L24 = 724

    #: Production of a triton, leaving the residual nucleus in the 25th excited state,
    #: :math:`(z,t_{25})`.
    N_T_L25 = 725

    #: Production of a triton, leaving the residual nucleus in the 26th excited state,
    #: :math:`(z,t_{26})`.
    N_T_L26 = 726

    #: Production of a triton, leaving the residual nucleus in the 27th excited state,
    #: :math:`(z,t_{27})`.
    N_T_L27 = 727

    #: Production of a triton, leaving the residual nucleus in the 28th excited state,
    #: :math:`(z,t_{28})`.
    N_T_L28 = 728

    #: Production of a triton, leaving the residual nucleus in the 29th excited state,
    #: :math:`(z,t_{29})`.
    N_T_L29 = 729

    #: Production of a triton, leaving the residual nucleus in the 30th excited state,
    #: :math:`(z,t_{30})`.
    N_T_L30 = 730

    #: Production of a triton, leaving the residual nucleus in the 31st excited state,
    #: :math:`(z,t_{31})`.
    N_T_L31 = 731

    #: Production of a triton, leaving the residual nucleus in the 32nd excited state,
    #: :math:`(z,t_{32})`.
    N_T_L32 = 732

    #: Production of a triton, leaving the residual nucleus in the 33rd excited state,
    #: :math:`(z,t_{33})`.
    N_T_L33 = 733

    #: Production of a triton, leaving the residual nucleus in the 34th excited state,
    #: :math:`(z,t_{34})`.
    N_T_L34 = 734

    #: Production of a triton, leaving the residual nucleus in the 35th excited state,
    #: :math:`(z,t_{35})`.
    N_T_L35 = 735

    #: Production of a triton, leaving the residual nucleus in the 36th excited state,
    #: :math:`(z,t_{36})`.
    N_T_L36 = 736

    #: Production of a triton, leaving the residual nucleus in the 37th excited state,
    #: :math:`(z,t_{37})`.
    N_T_L37 = 737

    #: Production of a triton, leaving the residual nucleus in the 38th excited state,
    #: :math:`(z,t_{38})`.
    N_T_L38 = 738

    #: Production of a triton, leaving the residual nucleus in the 39th excited state,
    #: :math:`(z,t_{39})`.
    N_T_L39 = 739

    #: Production of a triton, leaving the residual nucleus in the 40th excited state,
    #: :math:`(z,t_{40})`.
    N_T_L40 = 740

    #: Production of a triton, leaving the residual nucleus in the 41st excited state,
    #: :math:`(z,t_{41})`.
    N_T_L41 = 741

    #: Production of a triton, leaving the residual nucleus in the 42nd excited state,
    #: :math:`(z,t_{42})`.
    N_T_L42 = 742

    #: Production of a triton, leaving the residual nucleus in the 43rd excited state,
    #: :math:`(z,t_{43})`.
    N_T_L43 = 743

    #: Production of a triton, leaving the residual nucleus in the 44th excited state,
    #: :math:`(z,t_{44})`.
    N_T_L44 = 744

    #: Production of a triton, leaving the residual nucleus in the 45th excited state,
    #: :math:`(z,t_{45})`.
    N_T_L45 = 745

    #: Production of a triton, leaving the residual nucleus in the 46th excited state,
    #: :math:`(z,t_{46})`.
    N_T_L46 = 746

    #: Production of a triton, leaving the residual nucleus in the 47th excited state,
    #: :math:`(z,t_{47})`.
    N_T_L47 = 747

    #: Production of a triton, leaving the residual nucleus in the 48th excited state,
    #: :math:`(z,t_{48})`.
    N_T_L48 = 748

    #: Production of a triton in the continuum, not included in the discrete levels,
    #: :math:`(z,t_c)`.
    N_T_CONTINUUM = 749

    # (n,He3) to individual discrete levels (L00 = ground state) and the
    # continuum remainder; sum to Reaction.N_HE3 (MT 106).
    #: Production of a helion, leaving the residual nucleus in the ground state,
    #: :math:`(n,({}^3\mathrm{He})_0)`.
    N_HE3_L00 = 750

    #: Production of a helion, leaving the residual nucleus in the 1st excited state,
    #: :math:`(n,({}^3\mathrm{He})_{1})`.
    N_HE3_L01 = 751

    #: Production of a helion, leaving the residual nucleus in the 2nd excited state,
    #: :math:`(n,({}^3\mathrm{He})_{2})`.
    N_HE3_L02 = 752

    #: Production of a helion, leaving the residual nucleus in the 3rd excited state,
    #: :math:`(n,({}^3\mathrm{He})_{3})`.
    N_HE3_L03 = 753

    #: Production of a helion, leaving the residual nucleus in the 4th excited state,
    #: :math:`(n,({}^3\mathrm{He})_{4})`.
    N_HE3_L04 = 754

    #: Production of a helion, leaving the residual nucleus in the 5th excited state,
    #: :math:`(n,({}^3\mathrm{He})_{5})`.
    N_HE3_L05 = 755

    #: Production of a helion, leaving the residual nucleus in the 6th excited state,
    #: :math:`(n,({}^3\mathrm{He})_{6})`.
    N_HE3_L06 = 756

    #: Production of a helion, leaving the residual nucleus in the 7th excited state,
    #: :math:`(n,({}^3\mathrm{He})_{7})`.
    N_HE3_L07 = 757

    #: Production of a helion, leaving the residual nucleus in the 8th excited state,
    #: :math:`(n,({}^3\mathrm{He})_{8})`.
    N_HE3_L08 = 758

    #: Production of a helion, leaving the residual nucleus in the 9th excited state,
    #: :math:`(n,({}^3\mathrm{He})_{9})`.
    N_HE3_L09 = 759

    #: Production of a helion, leaving the residual nucleus in the 10th excited state,
    #: :math:`(n,({}^3\mathrm{He})_{10})`.
    N_HE3_L10 = 760

    #: Production of a helion, leaving the residual nucleus in the 11th excited state,
    #: :math:`(n,({}^3\mathrm{He})_{11})`.
    N_HE3_L11 = 761

    #: Production of a helion, leaving the residual nucleus in the 12th excited state,
    #: :math:`(n,({}^3\mathrm{He})_{12})`.
    N_HE3_L12 = 762

    #: Production of a helion, leaving the residual nucleus in the 13th excited state,
    #: :math:`(n,({}^3\mathrm{He})_{13})`.
    N_HE3_L13 = 763

    #: Production of a helion, leaving the residual nucleus in the 14th excited state,
    #: :math:`(n,({}^3\mathrm{He})_{14})`.
    N_HE3_L14 = 764

    #: Production of a helion, leaving the residual nucleus in the 15th excited state,
    #: :math:`(n,({}^3\mathrm{He})_{15})`.
    N_HE3_L15 = 765

    #: Production of a helion, leaving the residual nucleus in the 16th excited state,
    #: :math:`(n,({}^3\mathrm{He})_{16})`.
    N_HE3_L16 = 766

    #: Production of a helion, leaving the residual nucleus in the 17th excited state,
    #: :math:`(n,({}^3\mathrm{He})_{17})`.
    N_HE3_L17 = 767

    #: Production of a helion, leaving the residual nucleus in the 18th excited state,
    #: :math:`(n,({}^3\mathrm{He})_{18})`.
    N_HE3_L18 = 768

    #: Production of a helion, leaving the residual nucleus in the 19th excited state,
    #: :math:`(n,({}^3\mathrm{He})_{19})`.
    N_HE3_L19 = 769

    #: Production of a helion, leaving the residual nucleus in the 20th excited state,
    #: :math:`(n,({}^3\mathrm{He})_{20})`.
    N_HE3_L20 = 770

    #: Production of a helion, leaving the residual nucleus in the 21st excited state,
    #: :math:`(n,({}^3\mathrm{He})_{21})`.
    N_HE3_L21 = 771

    #: Production of a helion, leaving the residual nucleus in the 22nd excited state,
    #: :math:`(n,({}^3\mathrm{He})_{22})`.
    N_HE3_L22 = 772

    #: Production of a helion, leaving the residual nucleus in the 23rd excited state,
    #: :math:`(n,({}^3\mathrm{He})_{23})`.
    N_HE3_L23 = 773

    #: Production of a helion, leaving the residual nucleus in the 24th excited state,
    #: :math:`(n,({}^3\mathrm{He})_{24})`.
    N_HE3_L24 = 774

    #: Production of a helion, leaving the residual nucleus in the 25th excited state,
    #: :math:`(n,({}^3\mathrm{He})_{25})`.
    N_HE3_L25 = 775

    #: Production of a helion, leaving the residual nucleus in the 26th excited state,
    #: :math:`(n,({}^3\mathrm{He})_{26})`.
    N_HE3_L26 = 776

    #: Production of a helion, leaving the residual nucleus in the 27th excited state,
    #: :math:`(n,({}^3\mathrm{He})_{27})`.
    N_HE3_L27 = 777

    #: Production of a helion, leaving the residual nucleus in the 28th excited state,
    #: :math:`(n,({}^3\mathrm{He})_{28})`.
    N_HE3_L28 = 778

    #: Production of a helion, leaving the residual nucleus in the 29th excited state,
    #: :math:`(n,({}^3\mathrm{He})_{29})`.
    N_HE3_L29 = 779

    #: Production of a helion, leaving the residual nucleus in the 30th excited state,
    #: :math:`(n,({}^3\mathrm{He})_{30})`.
    N_HE3_L30 = 780

    #: Production of a helion, leaving the residual nucleus in the 31st excited state,
    #: :math:`(n,({}^3\mathrm{He})_{31})`.
    N_HE3_L31 = 781

    #: Production of a helion, leaving the residual nucleus in the 32nd excited state,
    #: :math:`(n,({}^3\mathrm{He})_{32})`.
    N_HE3_L32 = 782

    #: Production of a helion, leaving the residual nucleus in the 33rd excited state,
    #: :math:`(n,({}^3\mathrm{He})_{33})`.
    N_HE3_L33 = 783

    #: Production of a helion, leaving the residual nucleus in the 34th excited state,
    #: :math:`(n,({}^3\mathrm{He})_{34})`.
    N_HE3_L34 = 784

    #: Production of a helion, leaving the residual nucleus in the 35th excited state,
    #: :math:`(n,({}^3\mathrm{He})_{35})`.
    N_HE3_L35 = 785

    #: Production of a helion, leaving the residual nucleus in the 36th excited state,
    #: :math:`(n,({}^3\mathrm{He})_{36})`.
    N_HE3_L36 = 786

    #: Production of a helion, leaving the residual nucleus in the 37th excited state,
    #: :math:`(n,({}^3\mathrm{He})_{37})`.
    N_HE3_L37 = 787

    #: Production of a helion, leaving the residual nucleus in the 38th excited state,
    #: :math:`(n,({}^3\mathrm{He})_{38})`.
    N_HE3_L38 = 788

    #: Production of a helion, leaving the residual nucleus in the 39th excited state,
    #: :math:`(n,({}^3\mathrm{He})_{39})`.
    N_HE3_L39 = 789

    #: Production of a helion, leaving the residual nucleus in the 40th excited state,
    #: :math:`(n,({}^3\mathrm{He})_{40})`.
    N_HE3_L40 = 790

    #: Production of a helion, leaving the residual nucleus in the 41st excited state,
    #: :math:`(n,({}^3\mathrm{He})_{41})`.
    N_HE3_L41 = 791

    #: Production of a helion, leaving the residual nucleus in the 42nd excited state,
    #: :math:`(n,({}^3\mathrm{He})_{42})`.
    N_HE3_L42 = 792

    #: Production of a helion, leaving the residual nucleus in the 43rd excited state,
    #: :math:`(n,({}^3\mathrm{He})_{43})`.
    N_HE3_L43 = 793

    #: Production of a helion, leaving the residual nucleus in the 44th excited state,
    #: :math:`(n,({}^3\mathrm{He})_{44})`.
    N_HE3_L44 = 794

    #: Production of a helion, leaving the residual nucleus in the 45th excited state,
    #: :math:`(n,({}^3\mathrm{He})_{45})`.
    N_HE3_L45 = 795

    #: Production of a helion, leaving the residual nucleus in the 46th excited state,
    #: :math:`(n,({}^3\mathrm{He})_{46})`.
    N_HE3_L46 = 796

    #: Production of a helion, leaving the residual nucleus in the 47th excited state,
    #: :math:`(n,({}^3\mathrm{He})_{47})`.
    N_HE3_L47 = 797

    #: Production of a helion, leaving the residual nucleus in the 48th excited state,
    #: :math:`(n,({}^3\mathrm{He})_{48})`.
    N_HE3_L48 = 798

    #: Production of a helion in the continuum, not included in the discrete levels,
    #: :math:`(n,({}^3\mathrm{He})_c)`.
    N_HE3_CONTINUUM = 799

    # (n,alpha) to individual discrete levels (L00 = ground state) and the
    # continuum remainder; sum to Reaction.N_ALPHA (MT 107).
    #: Production of an alpha particle, leaving the residual nucleus in the ground
    #: state, :math:`(z,\alpha_0)`.
    N_ALPHA_L00 = 800

    #: Production of an alpha particle, leaving the residual nucleus in the 1st excited
    #: state, :math:`(z,\alpha_{1})`.
    N_ALPHA_L01 = 801

    #: Production of an alpha particle, leaving the residual nucleus in the 2nd excited
    #: state, :math:`(z,\alpha_{2})`.
    N_ALPHA_L02 = 802

    #: Production of an alpha particle, leaving the residual nucleus in the 3rd excited
    #: state, :math:`(z,\alpha_{3})`.
    N_ALPHA_L03 = 803

    #: Production of an alpha particle, leaving the residual nucleus in the 4th excited
    #: state, :math:`(z,\alpha_{4})`.
    N_ALPHA_L04 = 804

    #: Production of an alpha particle, leaving the residual nucleus in the 5th excited
    #: state, :math:`(z,\alpha_{5})`.
    N_ALPHA_L05 = 805

    #: Production of an alpha particle, leaving the residual nucleus in the 6th excited
    #: state, :math:`(z,\alpha_{6})`.
    N_ALPHA_L06 = 806

    #: Production of an alpha particle, leaving the residual nucleus in the 7th excited
    #: state, :math:`(z,\alpha_{7})`.
    N_ALPHA_L07 = 807

    #: Production of an alpha particle, leaving the residual nucleus in the 8th excited
    #: state, :math:`(z,\alpha_{8})`.
    N_ALPHA_L08 = 808

    #: Production of an alpha particle, leaving the residual nucleus in the 9th excited
    #: state, :math:`(z,\alpha_{9})`.
    N_ALPHA_L09 = 809

    #: Production of an alpha particle, leaving the residual nucleus in the 10th excited
    #: state, :math:`(z,\alpha_{10})`.
    N_ALPHA_L10 = 810

    #: Production of an alpha particle, leaving the residual nucleus in the 11th excited
    #: state, :math:`(z,\alpha_{11})`.
    N_ALPHA_L11 = 811

    #: Production of an alpha particle, leaving the residual nucleus in the 12th excited
    #: state, :math:`(z,\alpha_{12})`.
    N_ALPHA_L12 = 812

    #: Production of an alpha particle, leaving the residual nucleus in the 13th excited
    #: state, :math:`(z,\alpha_{13})`.
    N_ALPHA_L13 = 813

    #: Production of an alpha particle, leaving the residual nucleus in the 14th excited
    #: state, :math:`(z,\alpha_{14})`.
    N_ALPHA_L14 = 814

    #: Production of an alpha particle, leaving the residual nucleus in the 15th excited
    #: state, :math:`(z,\alpha_{15})`.
    N_ALPHA_L15 = 815

    #: Production of an alpha particle, leaving the residual nucleus in the 16th excited
    #: state, :math:`(z,\alpha_{16})`.
    N_ALPHA_L16 = 816

    #: Production of an alpha particle, leaving the residual nucleus in the 17th excited
    #: state, :math:`(z,\alpha_{17})`.
    N_ALPHA_L17 = 817

    #: Production of an alpha particle, leaving the residual nucleus in the 18th excited
    #: state, :math:`(z,\alpha_{18})`.
    N_ALPHA_L18 = 818

    #: Production of an alpha particle, leaving the residual nucleus in the 19th excited
    #: state, :math:`(z,\alpha_{19})`.
    N_ALPHA_L19 = 819

    #: Production of an alpha particle, leaving the residual nucleus in the 20th excited
    #: state, :math:`(z,\alpha_{20})`.
    N_ALPHA_L20 = 820

    #: Production of an alpha particle, leaving the residual nucleus in the 21st excited
    #: state, :math:`(z,\alpha_{21})`.
    N_ALPHA_L21 = 821

    #: Production of an alpha particle, leaving the residual nucleus in the 22nd excited
    #: state, :math:`(z,\alpha_{22})`.
    N_ALPHA_L22 = 822

    #: Production of an alpha particle, leaving the residual nucleus in the 23rd excited
    #: state, :math:`(z,\alpha_{23})`.
    N_ALPHA_L23 = 823

    #: Production of an alpha particle, leaving the residual nucleus in the 24th excited
    #: state, :math:`(z,\alpha_{24})`.
    N_ALPHA_L24 = 824

    #: Production of an alpha particle, leaving the residual nucleus in the 25th excited
    #: state, :math:`(z,\alpha_{25})`.
    N_ALPHA_L25 = 825

    #: Production of an alpha particle, leaving the residual nucleus in the 26th excited
    #: state, :math:`(z,\alpha_{26})`.
    N_ALPHA_L26 = 826

    #: Production of an alpha particle, leaving the residual nucleus in the 27th excited
    #: state, :math:`(z,\alpha_{27})`.
    N_ALPHA_L27 = 827

    #: Production of an alpha particle, leaving the residual nucleus in the 28th excited
    #: state, :math:`(z,\alpha_{28})`.
    N_ALPHA_L28 = 828

    #: Production of an alpha particle, leaving the residual nucleus in the 29th excited
    #: state, :math:`(z,\alpha_{29})`.
    N_ALPHA_L29 = 829

    #: Production of an alpha particle, leaving the residual nucleus in the 30th excited
    #: state, :math:`(z,\alpha_{30})`.
    N_ALPHA_L30 = 830

    #: Production of an alpha particle, leaving the residual nucleus in the 31st excited
    #: state, :math:`(z,\alpha_{31})`.
    N_ALPHA_L31 = 831

    #: Production of an alpha particle, leaving the residual nucleus in the 32nd excited
    #: state, :math:`(z,\alpha_{32})`.
    N_ALPHA_L32 = 832

    #: Production of an alpha particle, leaving the residual nucleus in the 33rd excited
    #: state, :math:`(z,\alpha_{33})`.
    N_ALPHA_L33 = 833

    #: Production of an alpha particle, leaving the residual nucleus in the 34th excited
    #: state, :math:`(z,\alpha_{34})`.
    N_ALPHA_L34 = 834

    #: Production of an alpha particle, leaving the residual nucleus in the 35th excited
    #: state, :math:`(z,\alpha_{35})`.
    N_ALPHA_L35 = 835

    #: Production of an alpha particle, leaving the residual nucleus in the 36th excited
    #: state, :math:`(z,\alpha_{36})`.
    N_ALPHA_L36 = 836

    #: Production of an alpha particle, leaving the residual nucleus in the 37th excited
    #: state, :math:`(z,\alpha_{37})`.
    N_ALPHA_L37 = 837

    #: Production of an alpha particle, leaving the residual nucleus in the 38th excited
    #: state, :math:`(z,\alpha_{38})`.
    N_ALPHA_L38 = 838

    #: Production of an alpha particle, leaving the residual nucleus in the 39th excited
    #: state, :math:`(z,\alpha_{39})`.
    N_ALPHA_L39 = 839

    #: Production of an alpha particle, leaving the residual nucleus in the 40th excited
    #: state, :math:`(z,\alpha_{40})`.
    N_ALPHA_L40 = 840

    #: Production of an alpha particle, leaving the residual nucleus in the 41st excited
    #: state, :math:`(z,\alpha_{41})`.
    N_ALPHA_L41 = 841

    #: Production of an alpha particle, leaving the residual nucleus in the 42nd excited
    #: state, :math:`(z,\alpha_{42})`.
    N_ALPHA_L42 = 842

    #: Production of an alpha particle, leaving the residual nucleus in the 43rd excited
    #: state, :math:`(z,\alpha_{43})`.
    N_ALPHA_L43 = 843

    #: Production of an alpha particle, leaving the residual nucleus in the 44th excited
    #: state, :math:`(z,\alpha_{44})`.
    N_ALPHA_L44 = 844

    #: Production of an alpha particle, leaving the residual nucleus in the 45th excited
    #: state, :math:`(z,\alpha_{45})`.
    N_ALPHA_L45 = 845

    #: Production of an alpha particle, leaving the residual nucleus in the 46th excited
    #: state, :math:`(z,\alpha_{46})`.
    N_ALPHA_L46 = 846

    #: Production of an alpha particle, leaving the residual nucleus in the 47th excited
    #: state, :math:`(z,\alpha_{47})`.
    N_ALPHA_L47 = 847

    #: Production of an alpha particle, leaving the residual nucleus in the 48th excited
    #: state, :math:`(z,\alpha_{48})`.
    N_ALPHA_L48 = 848

    #: Production of an alpha particle in the continuum, not included in the discrete
    #: levels, :math:`(z,\alpha_c)`.
    N_ALPHA_CONTINUUM = 849

    # (n,2n) to individual discrete levels (L00 = ground state) and the
    # continuum remainder; sum to Reaction.N_2N (MT 16).
    #: Production of two neutrons, leaving the residual nucleus in the ground state,
    #: :math:`(z,2n_0)`.
    N_2N_L00 = 875

    #: Production of two neutrons, leaving the residual nucleus in the 1st excited
    #: state, :math:`(z,2n_{1})`.
    N_2N_L01 = 876

    #: Production of two neutrons, leaving the residual nucleus in the 2nd excited
    #: state, :math:`(z,2n_{2})`.
    N_2N_L02 = 877

    #: Production of two neutrons, leaving the residual nucleus in the 3rd excited
    #: state, :math:`(z,2n_{3})`.
    N_2N_L03 = 878

    #: Production of two neutrons, leaving the residual nucleus in the 4th excited
    #: state, :math:`(z,2n_{4})`.
    N_2N_L04 = 879

    #: Production of two neutrons, leaving the residual nucleus in the 5th excited
    #: state, :math:`(z,2n_{5})`.
    N_2N_L05 = 880

    #: Production of two neutrons, leaving the residual nucleus in the 6th excited
    #: state, :math:`(z,2n_{6})`.
    N_2N_L06 = 881

    #: Production of two neutrons, leaving the residual nucleus in the 7th excited
    #: state, :math:`(z,2n_{7})`.
    N_2N_L07 = 882

    #: Production of two neutrons, leaving the residual nucleus in the 8th excited
    #: state, :math:`(z,2n_{8})`.
    N_2N_L08 = 883

    #: Production of two neutrons, leaving the residual nucleus in the 9th excited
    #: state, :math:`(z,2n_{9})`.
    N_2N_L09 = 884

    #: Production of two neutrons, leaving the residual nucleus in the 10th excited
    #: state, :math:`(z,2n_{10})`.
    N_2N_L10 = 885

    #: Production of two neutrons, leaving the residual nucleus in the 11th excited
    #: state, :math:`(z,2n_{11})`.
    N_2N_L11 = 886

    #: Production of two neutrons, leaving the residual nucleus in the 12th excited
    #: state, :math:`(z,2n_{12})`.
    N_2N_L12 = 887

    #: Production of two neutrons, leaving the residual nucleus in the 13th excited
    #: state, :math:`(z,2n_{13})`.
    N_2N_L13 = 888

    #: Production of two neutrons, leaving the residual nucleus in the 14th excited
    #: state, :math:`(z,2n_{14})`.
    N_2N_L14 = 889

    #: Production of two neutrons, leaving the residual nucleus in the 15th excited
    #: state, :math:`(z,2n_{15})`.
    N_2N_L15 = 890

    #: Production of two neutrons in the continuum, not included in the discrete levels,
    #: :math:`(z,2n_c)`.
    N_2N_CONTINUUM = 891


for _name, _value in list(vars(Reaction).items()):
    if _name.isupper() and isinstance(_value, int):
        setattr(Reaction, _name, Reaction(_value))
del _name, _value


class AttenuatorLayer:
    """One layer of an FM attenuator set: ``m px``.

    .. versionadded:: 1.6.0b2

    Parameters
    ----------
    material : int
        Material number identified on an ``Mm`` card.
    areal_density : float
        Density times thickness of the attenuating layer. Always stored
        positive (like :attr:`montepy.Material.is_atom_fraction`'s
        convention) — the atom-vs-mass distinction is carried separately in
        ``is_atom_density``, not via sign.
    is_atom_density : bool
        ``True`` if ``areal_density`` is an atom density (atoms/barn-cm),
        ``False`` if it's a mass density (g/cm3). Corresponds to the sign
        of the raw MCNP ``px`` value (positive = atom, negative = mass).
    """

    __slots__ = ("_material", "_areal_density", "_is_atom_density")

    @args_checked
    def __init__(
        self,
        material: ty.Integral,
        areal_density: ty.Real,
        is_atom_density: bool = True,
    ):
        self._material = material
        self._areal_density = abs(areal_density)
        self._is_atom_density = is_atom_density

    @property
    def material(self) -> int:
        """The material number for this layer, from an ``Mm`` card."""
        return self._material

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
            self._material == other._material
            and self._areal_density == other._areal_density
            and self._is_atom_density == other._is_atom_density
        )

    def __str__(self):
        kind = "atom" if self._is_atom_density else "mass"
        return f"σ(m{self._material}) × {self._areal_density} ({kind})"

    def __repr__(self):
        return f"AttenuatorLayer({self._material}, {self._areal_density}, is_atom_density={self._is_atom_density})"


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

    .. versionadded:: 1.6.0b2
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

        .. versionadded:: 1.6.0b2
        """
        self._ensure_has_node()
        return self._node

    def _ensure_has_node(self):
        if self._node is not None:
            return
        node = syntax_node.ListNode("attenuator set")
        node.append(_make_value_node(float, self._constant))
        node.append(_make_value_node(int, -1))
        for layer in self._layers:
            node.append(_make_value_node(int, layer.material))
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


class MultiplierSet:
    """An FM multiplier set: ``c m (reaction list 1) (reaction list 2) ...``.

    .. versionadded:: 1.6.0b2

    Parameters
    ----------
    constant : float
        The scalar constant ``c``. If negative (type-4 tallies only), MCNP
        replaces ``|c|`` with ``|c|`` times the tallying cell's atom density.
    material : int, optional
        Material number from an ``Mm`` card. ``None``/``0`` means "the
        material of the current cell."
    reactions : list[montepy.data_inputs.tally_multiplier.ReactionExpression]
        One entry per output bin this set creates (MCNP creates one bin per
        reaction list, per FM spec footnote 4).
    """

    __slots__ = ("_constant", "_material", "_reactions", "_node", "_material_node")

    @args_checked
    def __init__(
        self,
        constant: ty.Real,
        material: Union[ty.Integral, "montepy.Material", None],
        reactions: list[ReactionExpression],
    ):
        self._constant = constant
        self._material = material
        self._reactions = list(reactions)
        self._node = None
        self._material_node = None

    @property
    def constant(self) -> float:
        """The scalar constant ``c`` for this multiplier set."""
        return self._constant

    @property
    def material(self) -> int | None:
        """The material number, or ``None`` for "current cell's material".

        Resolved live from the linked :class:`~montepy.Material` if this set
        was built from one (e.g. ``mat & Reaction.CAPTURE``), so a later
        renumber of that material is reflected here too.
        """
        if isinstance(self._material, montepy.Material):
            return self._material.number
        return self._material

    @property
    def reactions(self) -> list[ReactionExpression]:
        """One :class:`~montepy.data_inputs.tally_multiplier.ReactionExpression` per output bin this set creates."""
        return list(self._reactions)

    @property
    def node(self) -> syntax_node.ListNode:
        """The syntax node for this multiplier set.

        .. versionadded:: 1.6.0b2
        """
        self._ensure_has_node()
        if (
            self._material_node is not None
            and self._material_node.value != self.material
        ):
            self._material_node.value = self.material
        return self._node

    def _ensure_has_node(self):
        if self._node is not None:
            return
        node = syntax_node.ListNode("multiplier set")
        node.append(_make_value_node(float, self._constant))
        if self.material is not None:
            self._material_node = _make_value_node(int, self.material)
            node.append(self._material_node)
        if len(self._reactions) == 1:
            node.append(self._reactions[0].node)
        else:
            for reaction in self._reactions:
                group = syntax_node.ListNode("tally group")
                group.append(syntax_node.PaddingNode("("))
                for n in reaction.node.nodes:
                    group.append(n)
                group.append(syntax_node.PaddingNode(")"))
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
        return MultiplierSet(constant, self._material, self._reactions)

    def __eq__(self, other):
        if not isinstance(other, MultiplierSet):
            return NotImplemented
        return (
            self._constant == other._constant
            and self.material == other.material
            and self._reactions == other._reactions
        )

    def mcnp_str(self) -> str:
        """The MCNP input text for this multiplier set.

        A set read from an input keeps its original formatting, including
        comments.

        .. versionadded:: 1.6.0b2

        Returns
        -------
        str
            The text of this set, as it would be written in an ``FM`` card.
        """
        return self.node.format().rstrip()

    def __str__(self):
        parts = [str(self._constant)]
        if self.material is not None:
            parts.append(f"m{self.material}")
        if len(self._reactions) == 1:
            parts.append(str(self._reactions[0]))
        elif self._reactions:
            parts.append(f"[{', '.join(str(r) for r in self._reactions)}]")
        return " × ".join(parts)

    def __repr__(self):
        return f"MultiplierSet({self._constant}, {self.material}, {self._reactions!r})"


class SpecialMultiplierSet:
    """An FM special multiplier set: ``c k``.

    .. versionadded:: 1.6.0b2

    Parameters
    ----------
    constant : float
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

        .. versionadded:: 1.6.0b2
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

    .. versionadded:: 1.6.0b2
    """

    __slots__ = ("_constant", "_material", "_reaction", "_kind", "_attenuator")

    def __init__(
        self,
        constant: ty.Real,
        material: ty.Integral | None,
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
    def material(self) -> int | None:
        """The material number, or ``None``."""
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
            and self._material == other._material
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
            parts.append(f"m{self._material}")
        if self._reaction is not None:
            parts.append(str(self._reaction))
        if self._kind is not None:
            parts.append(self._kind.name)
        if self._attenuator is not None:
            parts.append(str(self._attenuator))
        return " × ".join(parts)

    def __repr__(self):
        return (
            f"MultiplierScore({self._constant}, {self._material}, "
            f"{self._reaction!r}, {self._kind!s}, {self._attenuator!r})"
        )


class MultiplierBin:
    """One top-level ``(bin set k)`` group of an FM card.

    .. versionadded:: 1.6.0b2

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

        .. versionadded:: 1.6.0b2
        """
        self._ensure_has_node()
        items = list(self._terms)
        if self._attenuator is not None:
            items.append(self._attenuator)
        for item in items:
            if item._node is not None:
                item.node
        return self._node

    def _own_item_count(self):
        return len(self._terms) + (1 if self._attenuator is not None else 0)

    def _ensure_has_node(self):
        if self._node is not None:
            return
        items = list(self._terms)
        if self._attenuator is not None:
            items.append(self._attenuator)
        node = syntax_node.ListNode("bin body")
        wrap_each = len(items) > 1
        for item in items:
            item_node = item.node
            if wrap_each:
                group = syntax_node.ListNode("tally group")
                group.append(syntax_node.PaddingNode("("))
                for n in item_node.nodes:
                    group.append(n)
                group.append(syntax_node.PaddingNode(")"))
                node.append(group)
            else:
                for n in item_node.nodes:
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
                if not term.reactions:
                    result.append(
                        MultiplierScore(
                            term.constant, term.material, None, None, self._attenuator
                        )
                    )
                for reaction in term.reactions:
                    result.append(
                        MultiplierScore(
                            term.constant,
                            term.material,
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
            layers.append(AttenuatorLayer(mat, abs(px), px >= 0))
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
    return MultiplierSet(constant, material, reactions)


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
    """Parse a full FM card's ``tally numbers`` CST node into its bin sets."""
    raw = list(tally_numbers_node)
    _mark_never_pad(raw)
    items = _non_padding(raw)
    top_groups = [n for n in items if _is_group(n)]
    if not top_groups or len(top_groups) != len(items):
        # FM parenthesization rule 3: the whole card is one bin set with one
        # term, written without outer parens. Any groups are its reaction
        # lists, e.g. ``FM4 1.0 5 (16) (102)``.
        return [MultiplierBin.from_items(items)]
    return [MultiplierBin.from_items(_group_body(g)) for g in top_groups]


class TallyMultiplier(Numbered_MCNP_Object, DataInputAbstract):
    """An ``FMn`` tally multiplier card.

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

    .. versionadded:: 1.6.0b2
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

    @make_prop_val_node("_old_number")
    def old_number(self):
        """The FM number as read from the input file."""
        pass

    @property
    @needs_full_ast
    def bins(self) -> list[MultiplierBin]:
        """The bin sets (top-level parenthesized groups) of this FM card.

        This returns a copy; changing it doesn't change the card. To change
        the bin sets, set this, or use :meth:`add_bin` and :meth:`remove_bin`.
        A :class:`MultiplierSet` is set as a bin set of that one set, so
        ``fm.bins = [mat & Reaction.N_2N]`` works.
        """
        return list(self._bins)

    @bins.setter
    @args_checked
    @needs_full_cst
    def bins(self, bin_sets: ty.Iterable[MultiplierBin | MultiplierSet]):
        self._bins = [_as_bin_set(bin_set) for bin_set in bin_sets]

    @args_checked
    @needs_full_cst
    def add_bin(self, bin_set: MultiplierBin | MultiplierSet) -> None:
        """Add a bin set to this FM card.

        A :class:`MultiplierSet` is added as a bin set of that one set, so
        ``fm.add_bin(mat & Reaction.N_2N)`` works.

        Parameters
        ----------
        bin_set : MultiplierBin | MultiplierSet
            The bin set to add.
        """
        self._bins.append(_as_bin_set(bin_set))

    @args_checked
    @needs_full_cst
    def remove_bin(self, bin_set: MultiplierBin) -> None:
        """Remove a bin set from this FM card.

        Parameters
        ----------
        bin_set : MultiplierBin
            The bin set to remove.
        """
        self._bins.remove(bin_set)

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

    def link_to_problem(self, problem, *, deepcopy=False):
        super().link_to_problem(problem)

    @args_checked
    @needs_full_cst
    def clone(
        self, tally: "montepy.data_inputs.tally.Tally" = None
    ) -> "TallyMultiplier":
        """Create an independent copy of this ``FM`` card.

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
            The cloned ``FM`` card.
        """
        ret = copy.deepcopy(self)
        ret._parent_tally = None
        if tally is not None:
            ret.number = tally.number
            ret._old_number.value = tally.number
            tally.multiplier = ret
        return ret

    def _update_values(self):
        if self._bins != self._parsed_bins:
            tally_numbers_node = self._tree["data"]["tally"]
            tally_numbers_node.nodes.clear()
            wrap_each = len(self._bins) > 1
            for bin_ in self._bins:
                bin_node = bin_.node
                if wrap_each or bin_._own_item_count() > 1:
                    group = syntax_node.ListNode("tally group")
                    group.append(syntax_node.PaddingNode("("))
                    for n in bin_node.nodes:
                        group.append(n)
                    group.append(syntax_node.PaddingNode(")"))
                    tally_numbers_node.nodes.append(group)
                else:
                    for n in bin_node.nodes:
                        tally_numbers_node.nodes.append(n)
            self._parsed_bins = list(self._bins)
        else:
            for bin_ in self._bins:
                if bin_._node is not None:
                    bin_.node
        # Only rewrite the flag when it changed, so an untouched lowercase
        # "t" or "c" is kept as written.
        if self._flag != self._parsed_flag:
            tally_parser._set_end_flag(self._tree["data"], self._flag)
            self._parsed_flag = self._flag

    @property
    def _flag(self) -> str | None:
        """The end flag for the current settings: ``"T"``, ``"C"``, or ``None``."""
        if self._include_total:
            return "T"
        if self._cumulative:
            return "C"
        return None
