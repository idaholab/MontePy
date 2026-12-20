# Copyright 2024-2026, Battelle Energy Alliance, LLC All Rights Reserved.
import copy
import io
import pickle
import warnings
import weakref

import pytest

import montepy
from montepy.data_inputs.data_parser import parse_data
from montepy.data_inputs.tally_multiplier import (
    AttenuatorLayer,
    AttenuatorSet,
    MultiplierBin,
    MultiplierScore,
    MultiplierSet,
    Reaction,
    SpecialReaction,
    ReactionExpression,
    ReactionOperation,
    SpecialMultiplierSet,
    TallyMultiplier,
)
from montepy.data_inputs.tally_multiplier_type import (
    ReactionOperator,
    SpecialMultiplier,
)
from montepy.data_inputs.tally_type import Score
from montepy.input_parser.block_type import BlockType
from montepy.input_parser.mcnp_input import Input


def _mat(number):
    """A material with this number, for building FM sets."""
    return montepy.Material(number=number)


@pytest.fixture
def tally_problem():
    return montepy.read_input("tests/inputs/test_tally.imcnp")


@pytest.fixture
def problem_with_cells():
    """A minimal problem with cells 1-6 defined, but no tallies/multipliers
    of its own -- for tests that construct a CellTally referencing one or
    more of those cells and need it to resolve/link correctly (linking a FlatGroup
    raises BrokenObjectLinkError for a genuinely missing cell), without pulling in the full test_tally.imcnp fixture's own
    pre-existing tallies/multipliers.
    """
    cells = "".join(f"{number} 0 -1\n" for number in range(1, 7))
    return montepy.read_input(io.StringIO(f"cells 1-6\n{cells}\n1 SO 1\n\nmode n\n"))


def verify_export(fm):
    """Format ``fm`` to MCNP text, re-parse it standalone, and confirm the
    result is equivalent. Mirrors the ``verify_export`` convention in
    ``tests/test_surfaces.py``/``tests/test_cell_problem.py``."""
    output = fm.format_for_mcnp_input((6, 3, 0))
    joined = "\n".join(output)
    assert joined == fm.mcnp_str((6, 3, 0))
    new_fm = type(fm)(joined)
    assert new_fm.number == fm.number
    assert new_fm.include_total == fm.include_total
    assert new_fm.cumulative == fm.cumulative
    assert len(new_fm.bins) == len(fm.bins)
    return new_fm


def verify_prob_export(problem, fm):
    """Write the whole ``problem`` out and re-read it, returning the
    equivalent multiplier from the new problem. The only test shape that
    can catch bugs in problem/collection-level registration, since a
    per-object :func:`verify_export` check never sees the problem at all."""
    with io.StringIO() as fh:
        problem.write_problem(fh)
        fh.seek(0)
        new_problem = montepy.read_input(fh)
    return new_problem.tallies[fm.number].multiplier


# Every "fm" line currently in tests/inputs/test_tally.imcnp, kept in sync
# with that fixture so the grammar round-trip test below actually exercises
# what's on disk.
FM_FIXTURE_LINES = [
    "fm4 (1.0)",
    "fm14 (1.0 1 -6)",
    "fm44 (1.0 1 444)",
    "fm54 (1.0 26 (16) (103))",
    "fm64 ((1.0 26 16) (2.0 27 102))",
    "fm74 (1.0 26 16 103)",
    "fm84 (1.0 26 16:103)",
    "fm94 (1.0 26 16#103)",
    "fm104 (1.0 26 16 103 : 104)",
    "fm204 (1.0 26 16 : 103 104)",
    "fm214 (1.0 26 16 103 : 104 105)",
    "fm224 (1.0 26 16 # 103 104)",
    "fm234 (1.0 26 16 103 # 104)",
    "fm244 (1.0 26 16 : 103 # 104 105)",
    "fm254 (1.0 26 16 103 : 104 # 105 106)",
    "fm264 (1.0 26 16 # 103 : 104 105)",
    "fm114 (1.0 -1 26 0.5)",
    "fm124 (1.0 -1 26 0.5 27 -0.3)",
    "fm134 ((1.0 26 16) (2.0 27 102) (3.0 -1 28 0.1))",
    "fm144 (-1.0 26 103)",
    "fm154 1 -1",
    "fm164 (1 -2)",
    "fm174 (1 -3)",
    "fm184 (1.0 26 16) (2.0 27 102) T",
    "fm194 (1.0 26 16) (2.0 27 102) C",
    # Shortcuts inside an FM input.
    "fm314 (1.0 26 16 2r)",
    "fm324 (1.0 26 101 1i 103)",
    "fm334 ((1.0 26 51 2m) (2.0 -1 3 0.5))",
    # FM parenthesization rule 3: a single bin set of one term needs no
    # outer parens, even with operators or several reaction lists.
    "fm274 1.0 26 (16) (103)",
    "fm284 1.0 26 16:103",
    "fm294 1.0 26 16 # 103 104",
    "fm304 1.0 26 16 : 103 # 104 T",
]


class TestUnparenthesizedSingleBin:
    """FM parenthesization rule 3: an input that is a single bin set of a
    single multiplier set may omit the outer parentheses."""

    @pytest.mark.parametrize(
        "line, expected",
        [
            (
                "fm4 1.0 5 (16)(102)",
                MultiplierSet(1.0, _mat(5), [Reaction(16), Reaction(102)]),
            ),
            (
                "fm4 1.0 5 (16 103) (16 : 102)",
                MultiplierSet(
                    1.0,
                    _mat(5),
                    [Reaction(16) * Reaction(103), Reaction(16) + Reaction(102)],
                ),
            ),
            (
                "fm4 1.0 5 16 # 102",
                MultiplierSet(1.0, _mat(5), [Reaction(16) - Reaction(102)]),
            ),
            (
                "fm4 1.0 5 16:102",
                MultiplierSet(1.0, _mat(5), [Reaction(16) + Reaction(102)]),
            ),
            (
                "fm4 1.0 5 16 103 : 102",
                MultiplierSet(
                    1.0, _mat(5), [Reaction(16) * Reaction(103) + Reaction(102)]
                ),
            ),
        ],
    )
    def test_parses_as_one_bin(self, line, expected):
        fm = TallyMultiplier(line)
        assert fm.bins == [MultiplierBin([expected])]

    def test_parenthesized_bins_still_split(self):
        fm = TallyMultiplier("fm4 (1.0 5 16) (2.0 6 102)")
        assert fm.bins == [
            MultiplierBin([MultiplierSet(1.0, _mat(5), [Reaction(16)])]),
            MultiplierBin([MultiplierSet(2.0, _mat(6), [Reaction(102)])]),
        ]

    @pytest.mark.parametrize(
        "multiplier_set",
        [
            MultiplierSet(1.0, _mat(5), [Reaction(16), Reaction(16) - Reaction(102)]),
            MultiplierSet(1.0, _mat(5), [Reaction(16) - Reaction(102)]),
            MultiplierSet(1.0, _mat(5), [Reaction(16) * Reaction(103) + Reaction(102)]),
        ],
    )
    def test_built_card_round_trips(self, multiplier_set):
        fm = TallyMultiplier()
        fm.number = 4
        fm.add_bin(MultiplierBin([multiplier_set]))
        assert TallyMultiplier(fm.mcnp_str()).bins == fm.bins


class TestGrammar:
    """Locks in the tally_parser.py grammar fix: reaction-list operators
    (space/colon/COMPLEMENT) and the C (cumulative) end flag must parse
    outside of lattice-index brackets.
    """

    @pytest.mark.parametrize("line", FM_FIXTURE_LINES)
    def test_fm_line_full_parses(self, line):
        data = parse_data(Input([line], BlockType.DATA))
        data.full_parse()  # must not raise ParsingError
        assert isinstance(data, TallyMultiplier)

    def test_no_particle_designator(self):
        # MCNP 6.3.1 section 5.9.7: the input is FMn; the particles are on the
        # Fn tally.
        data = parse_data(Input(["fm4 (1.0 26 (16) (103))"], BlockType.DATA))
        data.full_parse()
        assert isinstance(data, TallyMultiplier)

    @pytest.mark.parametrize("line", ["fm4:n (1.0)", "fm54:p (1.0 26 (16) (103))"])
    def test_particle_designator_rejected(self, line):
        with pytest.raises(montepy.exceptions.MalformedInputError):
            TallyMultiplier(line, jit_parse=False)


class TestReactionExpressionPrecedence:
    @pytest.mark.parametrize(
        "number, expected",
        [
            (104, Reaction(16) * Reaction(103) + Reaction(104)),
            (204, Reaction(16) + Reaction(103) * Reaction(104)),
            (214, Reaction(16) * Reaction(103) + Reaction(104) * Reaction(105)),
            (224, Reaction(16) - Reaction(103) * Reaction(104)),
            (234, Reaction(16) * Reaction(103) - Reaction(104)),
            (244, Reaction(16) + Reaction(103) - Reaction(104) * Reaction(105)),
            (
                254,
                Reaction(16) * Reaction(103)
                + Reaction(104)
                - Reaction(105) * Reaction(106),
            ),
            (264, Reaction(16) - Reaction(103) + Reaction(104) * Reaction(105)),
        ],
    )
    def test_precedence_matches_hand_built_expression(
        self, tally_problem, number, expected
    ):
        fm = tally_problem.tallies[number].multiplier
        [reaction] = fm.bins[0].terms[0].reactions
        assert reaction == expected


class TestReactionExpansion:
    """An MCNP reaction list can't contain parentheses, so expressions that
    need them are expanded into a sum of products."""

    R16, R103, R104, R105 = Reaction(16), Reaction(103), Reaction(104), Reaction(105)

    @pytest.mark.parametrize(
        "build, expected, mcnp",
        [
            (
                lambda a, b, c, d: a * (b + c),
                "MT16 * MT103 + MT16 * MT104",
                "16 103 : 16 104",
            ),
            (
                lambda a, b, c, d: (a + b) * c,
                "MT16 * MT104 + MT103 * MT104",
                "16 104 : 103 104",
            ),
            (
                lambda a, b, c, d: a - (b + c),
                "MT16 - MT103 - MT104",
                "16 # 103 # 104",
            ),
            (
                lambda a, b, c, d: a - (b - c),
                "MT16 - MT103 + MT104",
                "16 # 103 : 104",
            ),
            (
                lambda a, b, c, d: (a - b) * (c - d),
                "MT16 * MT104 - MT16 * MT105 - MT103 * MT104 + MT103 * MT105",
                "16 104 # 16 105 # 103 104 : 103 105",
            ),
            (
                lambda a, b, c, d: a * (b * c + d),
                "MT16 * MT103 * MT104 + MT16 * MT105",
                "16 103 104 : 16 105",
            ),
            (
                lambda a, b, c, d: 16 * (b + c),
                "MT16 * MT103 + MT16 * MT104",
                "16 103 : 16 104",
            ),
        ],
    )
    def test_expands_with_warning(self, build, expected, mcnp):
        with pytest.warns(montepy.exceptions.ReactionExpansionWarning):
            expr = build(self.R16, self.R103, self.R104, self.R105)
        assert str(expr) == expected
        ms = MultiplierSet(1.0, _mat(5), [expr])
        assert ms.mcnp_str() == f"1.0 5 {mcnp}"
        assert TallyMultiplier(f"fm4 {ms.mcnp_str()}").bins[0].terms[0] == ms

    def test_direct_construction_expands(self):
        with pytest.warns(montepy.exceptions.ReactionExpansionWarning):
            expr = ReactionOperation(
                self.R16, ReactionOperator.MULTIPLY, self.R103 + self.R104
            )
        assert expr == self.R16 * self.R103 + self.R16 * self.R104

    def test_equal_to_expanded_form(self):
        with pytest.warns(montepy.exceptions.ReactionExpansionWarning):
            expr = self.R16 * (self.R103 + self.R104)
        assert expr == self.R16 * self.R103 + self.R16 * self.R104

    def test_regrouped_add_does_not_warn(self):
        # a + (b - c) has the same meaning and text as (a + b) - c.
        expr = self.R16 + (self.R103 - self.R104)
        assert expr == self.R16 + self.R103 - self.R104
        assert expr.left == self.R16 + self.R103
        assert MultiplierSet(1.0, _mat(5), [expr]).mcnp_str() == "1.0 5 16 : 103 # 104"

    @pytest.mark.parametrize(
        "build",
        [
            lambda a, b, c: a * b + c,
            lambda a, b, c: a + b * c,
            lambda a, b, c: a - b * c,
            lambda a, b, c: a * b * c,
            lambda a, b, c: a - b + c,
        ],
    )
    def test_sum_of_products_does_not_warn(self, build):
        build(self.R16, self.R103, self.R104)


class TestOperatorOverloading:
    def test_multiply_binds_tighter_than_add(self):
        expr = Reaction(16) * Reaction(103) + Reaction(104)
        assert expr.left == Reaction(16) * Reaction(103)
        assert expr.operator == ReactionOperator.ADD
        assert expr.right == Reaction(104)

    def test_int_first_forms(self):
        assert 16 * Reaction(103) == Reaction(16) * Reaction(103)
        assert 16 + Reaction(103) == Reaction(16) + Reaction(103)

    def test_rsub_swaps_operand_order(self):
        # 16 - Reaction(103) must be Reaction(16) - Reaction(103), not the reverse.
        expr = 16 - Reaction(103)
        assert expr.left == Reaction(16)
        assert expr.right == Reaction(103)

    @pytest.mark.parametrize(
        "reaction",
        [Reaction.CAPTURE, Reaction.CAPTURE - Reaction.INELASTIC_SCATTER],
    )
    def test_and_material_builds_multiplier_set(self, reaction):
        mat = montepy.Material(number=26)
        expected = MultiplierSet(1.0, _mat(26), [reaction])
        assert mat & reaction == expected
        assert reaction & mat == expected
        assert (reaction & mat)._material is mat

    @pytest.mark.parametrize("other", [26, 26.0, "26", Reaction(16)])
    def test_and_requires_material(self, other):
        with pytest.raises(TypeError):
            other & Reaction.CAPTURE
        with pytest.raises(TypeError):
            Reaction.CAPTURE & other

    def test_rmul_scales_constant(self):
        mat = montepy.Material(number=26)
        built = 1.5 * (mat & Reaction.CAPTURE)
        assert built == MultiplierSet(1.5, _mat(26), [Reaction.CAPTURE])

    def test_named_reaction_constants_compose(self):
        expr = Reaction.TOTAL - Reaction.CAPTURE - Reaction.INELASTIC_SCATTER
        assert expr.left == Reaction.TOTAL - Reaction.CAPTURE
        assert expr.right == Reaction.INELASTIC_SCATTER
        assert expr.operator == ReactionOperator.SUBTRACT

    def test_reaction_is_a_leaf(self):
        leaf = Reaction.CAPTURE
        assert isinstance(leaf, ReactionExpression)
        assert not hasattr(leaf, "left")
        assert not hasattr(leaf, "operator")
        assert not hasattr(leaf, "right")
        combined = Reaction.N_2N + Reaction.CAPTURE
        assert type(combined) is ReactionOperation
        assert isinstance(combined, ReactionExpression)
        assert leaf != combined and combined != leaf

    def test_reaction_expression_is_abstract(self):
        with pytest.raises(TypeError):
            ReactionExpression()

    def test_special_reactions_are_separate(self):
        assert not hasattr(Reaction, "INELASTIC_SCATTER_L01")
        special = SpecialReaction.INELASTIC_SCATTER_L01
        assert type(special) is Reaction
        assert special == Reaction(51)
        assert repr(special) == "Reaction(51)"
        # The common names are reachable from SpecialReaction too.
        assert SpecialReaction.CAPTURE is Reaction.CAPTURE

    def test_named_reaction_constants_are_reactions(self):
        for name, value in vars(Reaction).items():
            if name.isupper():
                assert type(value) is Reaction, name

    def test_named_reaction_constants_are_unique(self):
        constants = {
            name: obj
            for cls in (Reaction, SpecialReaction)
            for name, obj in vars(cls).items()
            if isinstance(obj, Reaction)
        }
        # sanity: this should have picked up more than just a handful,
        # confirming the Appendix B transcription actually landed.
        assert len(constants) > 400
        numbers_seen = {}
        for name, reaction in constants.items():
            if reaction.number in numbers_seen:
                pytest.fail(
                    f"Reaction.{name} (MT {reaction.number}) collides with "
                    f"Reaction.{numbers_seen[reaction.number]}"
                )
            numbers_seen[reaction.number] = name


class TestAttenuator:
    def test_and_chains_layers(self):
        att = AttenuatorSet(1.0, [AttenuatorLayer(_mat(3), 0.05)])
        att = att & AttenuatorLayer(_mat(4), 0.1, is_atom_density=False)
        assert att.layers == [
            AttenuatorLayer(_mat(3), 0.05),
            AttenuatorLayer(_mat(4), 0.1, is_atom_density=False),
        ]

    def test_and_chains_attenuator_sets(self):
        left = AttenuatorSet(1.0, [AttenuatorLayer(_mat(3), 0.05)])
        right = AttenuatorSet(1.0, [AttenuatorLayer(_mat(4), 0.1)])
        combined = left & right
        assert combined.layers == [
            AttenuatorLayer(_mat(3), 0.05),
            AttenuatorLayer(_mat(4), 0.1),
        ]

    def test_single_layer_from_fixture(self, tally_problem):
        fm = tally_problem.tallies[114].multiplier
        assert fm.bins[0].attenuator == AttenuatorSet(
            1.0, [AttenuatorLayer(_mat(26), 0.5)]
        )

    def test_multi_layer_from_fixture_normalizes_sign(self, tally_problem):
        fm = tally_problem.tallies[124].multiplier
        attenuator = fm.bins[0].attenuator
        assert attenuator.layers[0] == AttenuatorLayer(
            _mat(26), 0.5, is_atom_density=True
        )
        assert attenuator.layers[1] == AttenuatorLayer(
            _mat(27), 0.3, is_atom_density=False
        )
        # sign is normalized away -- area_density is always positive
        assert attenuator.layers[1].area_density == 0.3


class TestCompanionCardLinking:
    def test_multiplier_is_linked(self, tally_problem):
        assert tally_problem.tallies[4].multiplier is not None
        assert (
            tally_problem.tallies[4].multiplier.parent_tally is tally_problem.tallies[4]
        )

    def test_multiplier_is_none_without_fm(self, tally_problem):
        assert tally_problem.tallies[1].multiplier is None
        assert tally_problem.tallies[2].multiplier is None
        assert tally_problem.tallies[6].multiplier is None

    def test_orphaned_fm_raises(self):
        problem = montepy.MCNP_Problem(None)
        fm = TallyMultiplier(Input(["fm999 (1.0)"], BlockType.DATA), jit_parse=False)
        problem.tallies.append(fm)
        with pytest.raises(montepy.exceptions.MalformedInputError):
            problem.tallies.finalize_init()

    def test_appended_fm_registers_in_data_inputs(self):
        problem = montepy.MCNP_Problem(None)
        tally = parse_data(Input(["f4:n 1 2 3"], BlockType.DATA))
        problem.tallies.append(tally)
        fm = TallyMultiplier(
            Input(["fm4 (1.0 26 16)"], BlockType.DATA), jit_parse=False
        )
        problem.tallies.append(fm)
        assert fm in problem.data_inputs
        assert fm in problem.tallies.multipliers
        assert tally.multiplier is fm
        assert fm.parent_tally is tally

    def test_multiplier_setter_registers_in_data_inputs(self, problem_with_cells):
        problem = problem_with_cells
        tally = parse_data(Input(["f4:n 1 2 3"], BlockType.DATA))
        problem.tallies.append(tally)
        fm = TallyMultiplier(
            Input(["fm4 (1.0 26 16)"], BlockType.DATA), jit_parse=False
        )
        tally.multiplier = fm
        assert fm in problem.data_inputs
        assert fm.parent_tally is tally

    def test_appended_fm_survives_full_problem_export(self):
        problem = montepy.MCNP_Problem(None)
        problem.title = "test problem"
        iron = montepy.Material(number=26)
        iron.add_nuclide("Fe-56.80c", 1.0)
        problem.materials.append(iron)
        tally = parse_data(Input(["f4:n 1 2 3"], BlockType.DATA))
        problem.tallies.append(tally)
        fm = TallyMultiplier(
            Input(["fm4 (1.0 26 16)"], BlockType.DATA), jit_parse=False
        )
        problem.tallies.append(fm)
        with io.StringIO() as fh:
            problem.write_problem(fh)
            fh.seek(0)
            new_problem = montepy.read_input(fh)
        new_fm = new_problem.tallies[4].multiplier
        assert new_fm is not None
        assert new_fm.bins[0].terms[0].material is new_problem.materials[26]


class TestScoresIntegration:
    def test_scores_reflects_multiplier_as_first_touch(self, tally_problem):
        # This must be the *first* @needs_full_ast touch on this object --
        # regression test for the _KEYS_TO_PRESERVE bug where the FM link
        # vanished the moment full_parse() ran.
        f4 = tally_problem.tallies[4]
        assert not f4.fully_parsed
        scores = f4.scores
        assert scores == [MultiplierScore(1.0, None, None, None, None)]

    def test_scores_without_problem_keep_material(self):
        mat = _mat(5)
        tally = montepy.CellFluxTally()
        tally.add_cell(montepy.Cell(number=1))
        tally.multiplier = TallyMultiplier()
        tally.multiplier.add_bin(mat & Reaction.FISSION)
        assert tally.scores[0].material is mat

    def test_scores_falls_back_to_default_without_multiplier(self, tally_problem):
        assert tally_problem.tallies[2].scores == [Score.FLUX]

    def test_scores_for_multi_bin_multiplier(self, tally_problem):
        f64 = tally_problem.tallies[64]
        scores = f64.scores
        assert scores == [
            MultiplierScore(1.0, 26, Reaction(16), None, None),
            MultiplierScore(2.0, 27, Reaction(102), None, None),
        ]

    def test_scores_for_special_multiplier(self, tally_problem):
        f154 = tally_problem.tallies[154]
        assert f154.scores == [
            MultiplierScore(1.0, None, None, SpecialMultiplier.INVERSE_WEIGHT, None)
        ]

    def test_scores_carry_attenuator(self, tally_problem):
        f134 = tally_problem.tallies[134]
        attenuator = f134.multiplier.bins[0].attenuator
        assert f134.scores == [
            MultiplierScore(1.0, 26, Reaction(16), None, attenuator),
            MultiplierScore(2.0, 27, Reaction(102), None, attenuator),
        ]

    def test_clone_as_does_not_carry_multiplier(self, tally_problem):
        from montepy.data_inputs.tally import F6Tally

        f4 = tally_problem.tallies[4]
        assert f4.multiplier is not None
        new = f4.clone_as(F6Tally)
        assert new.multiplier is None
        assert new.scores == [Score.ENERGY_DEPOSITION]

    def test_clone_carries_over_multiplier(self, tally_problem):
        # Review feedback (PR #1005): "clone is like for like: F4 in; F4
        # out. clone_as should be the only route to change F4 to F6. I
        # don't see why multipliers should be dropped then." clone() keeps
        # the same tally type, so a linked FM's scoring relationship still
        # applies to the clone -- clone_as (a real type change) still drops
        # it, tested separately above.
        f4 = tally_problem.tallies[4]
        original_multiplier = f4.multiplier
        assert original_multiplier is not None
        clone = f4.clone()
        assert clone.multiplier is not None
        assert clone.multiplier is not original_multiplier
        assert clone.multiplier.number == clone.number
        assert clone.multiplier.parent_tally is clone
        assert clone.multiplier in tally_problem.tallies.multipliers
        assert clone.multiplier in tally_problem.data_inputs
        # The original tally/multiplier pairing is untouched.
        assert f4.multiplier is original_multiplier
        assert original_multiplier.parent_tally is f4

    def test_clone_without_multiplier_stays_none(self, tally_problem):
        f2 = tally_problem.tallies[2]
        assert f2.multiplier is None
        clone = f2.clone()
        assert clone.multiplier is None

    def test_clone_can_skip_multiplier(self, tally_problem):
        # Review feedback (PR #1005): carrying the multiplier over should be
        # controlled by a flag.
        f4 = tally_problem.tallies[4]
        original_multiplier = f4.multiplier
        n_multipliers = len(list(tally_problem.tallies.multipliers))
        clone = f4.clone(clone_multiplier=False)
        assert clone.multiplier is None
        assert len(list(tally_problem.tallies.multipliers)) == n_multipliers
        assert f4.multiplier is original_multiplier

    def test_clone_as_can_carry_multiplier(self, tally_problem):
        from montepy.data_inputs.tally import F6Tally

        f4 = tally_problem.tallies[4]
        original_multiplier = f4.multiplier
        new = f4.clone_as(F6Tally, clone_multiplier=True)
        assert new.multiplier is not None
        assert new.multiplier is not original_multiplier
        assert new.multiplier.number == new.number
        assert new.multiplier.parent_tally is new
        assert new.multiplier in tally_problem.tallies.multipliers
        assert f4.multiplier is original_multiplier

    @pytest.mark.parametrize("clone_multiplier", [False, True])
    def test_clone_as_same_type_follows_flag(self, tally_problem, clone_multiplier):
        # clone_as to the same type delegates to clone, but must keep
        # clone_as's own default of not carrying the multiplier over.
        f4 = tally_problem.tallies[4]
        new = f4.clone_as(type(f4), clone_multiplier=clone_multiplier)
        assert (new.multiplier is not None) is clone_multiplier

    def test_clone_carries_over_multiplier_when_unlinked(self):
        t = parse_data(Input(["f4:n 1 2 3"], BlockType.DATA))
        fm = TallyMultiplier(
            Input(["fm4 (1.0 26 16)"], BlockType.DATA), jit_parse=False
        )
        t.multiplier = fm
        clone = t.clone()
        assert clone.multiplier is not None
        assert clone.multiplier is not fm
        assert clone.multiplier.number == clone.number
        assert clone.multiplier.parent_tally is clone


class TestFlags:
    def test_include_total_and_cumulative_flags(self, tally_problem):
        assert tally_problem.tallies[184].multiplier.include_total is True
        assert tally_problem.tallies[184].multiplier.cumulative is False
        assert tally_problem.tallies[194].multiplier.include_total is False
        assert tally_problem.tallies[194].multiplier.cumulative is True

    def test_include_total_settable(self):
        fm = TallyMultiplier(
            Input(["fm4 (1.0 26 16)"], BlockType.DATA), jit_parse=False
        )
        assert not fm.include_total
        fm.include_total = True
        assert fm.include_total
        assert not fm.cumulative
        assert fm.mcnp_str().strip().endswith("T")

    @pytest.mark.parametrize(
        "line, include_total, cumulative",
        [
            ("fm4 (1 2 3) T C", True, True),
            ("fm4 (1 2 3) t c $ both", True, True),
            ("fm4 (1 2 3) T\n     C", True, True),
            ("fm4 (1 2 3) T", True, False),
            ("fm4 (1 2 3) C", False, True),
            ("fm4 (1 2 3)", False, False),
        ],
    )
    def test_parses_both_flags(self, line, include_total, cumulative):
        # Regression test: "T C" used to be a parse error, as only one flag
        # was allowed.
        fm = TallyMultiplier(Input([line], BlockType.DATA), jit_parse=False)
        assert fm.include_total is include_total
        assert fm.cumulative is cumulative
        assert fm.format_for_mcnp_input((6, 3, 0)) == line.split("\n")

    @pytest.mark.parametrize("line", ["fm4 (1 2 3) C T", "fm4 (1 2 3) T T"])
    def test_misordered_flags_raise(self, line):
        with pytest.raises(montepy.exceptions.ParsingError, match="T C"):
            TallyMultiplier(Input([line], BlockType.DATA), jit_parse=False)

    @pytest.mark.parametrize(
        "line, include_total, cumulative, expected",
        [
            ("fm4 (1 2 3)", True, True, "fm4 (1 2 3) T C"),
            ("fm4 (1 2 3) C", True, True, "fm4 (1 2 3) T C"),
            ("fm4 (1 2 3) T", True, True, "fm4 (1 2 3) T C"),
            ("fm4 (1 2 3) T C", False, True, "fm4 (1 2 3)   C"),
            ("fm4 (1 2 3) T C", True, False, "fm4 (1 2 3) T"),
            ("fm4 (1 2 3) T C", False, False, "fm4 (1 2 3)"),
            ("fm4 (1 2 3) t c $ hi", False, False, "fm4 (1 2 3)     $ hi"),
            ("fm4 (1 2 3) t c $ hi", True, False, "fm4 (1 2 3) t   $ hi"),
            ("fm4 (1 2 3)T C", True, False, "fm4 (1 2 3)T"),
        ],
    )
    def test_set_flags_independently(self, line, include_total, cumulative, expected):
        fm = TallyMultiplier(Input([line], BlockType.DATA), jit_parse=False)
        fm.include_total = include_total
        fm.cumulative = cumulative
        assert fm.include_total is include_total
        assert fm.cumulative is cumulative
        assert fm.mcnp_str() == expected
        reread = TallyMultiplier(Input([expected], BlockType.DATA), jit_parse=False)
        assert reread.include_total is include_total
        assert reread.cumulative is cumulative

    def test_new_multiplier_writes_both_flags(self):
        fm = TallyMultiplier()
        fm.number = 4
        fm.cumulative = True
        fm.include_total = True
        assert fm.mcnp_str() == "FM4 T C"

    def test_cumulative_settable(self):
        fm = TallyMultiplier(
            Input(["fm4 (1.0 26 16)"], BlockType.DATA), jit_parse=False
        )
        fm.cumulative = True
        assert fm.cumulative
        assert not fm.include_total
        assert fm.mcnp_str().strip().endswith("C")

    @pytest.mark.parametrize(
        "attr, expected",
        [("include_total", "fm4 (1 2 3) T"), ("cumulative", "fm4 (1 2 3) C")],
    )
    def test_added_flag_not_glued_to_last_bin(self, attr, expected):
        # Regression test: with no padding after the last bin, the flag was
        # written as "(1 2 3)T".
        fm = TallyMultiplier(Input(["fm4 (1 2 3)"], BlockType.DATA), jit_parse=False)
        setattr(fm, attr, True)
        assert fm.mcnp_str().strip() == expected

    def test_removed_flag_keeps_trailing_comment(self):
        # Regression test: removing the flag also dropped the comment after it.
        fm = TallyMultiplier(
            Input(["fm4 (1 2 3) t $ hi"], BlockType.DATA), jit_parse=False
        )
        fm.include_total = False
        assert fm.mcnp_str().rstrip().endswith("(1 2 3)   $ hi")
        assert not TallyMultiplier(fm.mcnp_str()).include_total

    @pytest.mark.parametrize(
        "line",
        ["fm4 (1 2 3) t", "fm4 (1 2 3) c", "fm4 (1 2 3) t $ hi", "fm4 (1 2 3) t c"],
    )
    def test_untouched_lowercase_flag_round_trips_exactly(self, line):
        # Regression test: _update_values rewrote the flag on every write,
        # so an untouched lowercase "t" or "c" came out uppercase.
        fm = TallyMultiplier(Input([line], BlockType.DATA), jit_parse=False)
        assert fm.mcnp_str() == line
        fm.include_total = fm.include_total
        fm.cumulative = fm.cumulative
        assert fm.mcnp_str() == line

    def test_changed_flag_writes_uppercase(self):
        # The untouched "t" keeps its case; the added flag is uppercase.
        fm = TallyMultiplier(Input(["fm4 (1 2 3) t"], BlockType.DATA), jit_parse=False)
        fm.cumulative = True
        assert fm.mcnp_str() == "fm4 (1 2 3) t C"

    def test_include_total_and_cumulative_are_independent(self):
        # Regression test: setting one used to clear the other, though
        # 6.3.1 5.9.7 allows both ("FMn ... [T] [C]").
        fm = TallyMultiplier(
            Input(["fm4 (1.0 26 16)"], BlockType.DATA), jit_parse=False
        )
        fm.include_total = True
        fm.cumulative = True
        assert fm.cumulative
        assert fm.include_total
        fm.include_total = False
        assert fm.cumulative
        assert not fm.include_total

    def test_attenuator_only_bin_scores(self, tally_problem):
        fm = tally_problem.tallies[114].multiplier
        attenuator = fm.bins[0].attenuator
        assert tally_problem.tallies[114].scores == [
            MultiplierScore(1.0, None, None, None, attenuator)
        ]


class TestParseTermEdgeCases:
    def test_material_with_no_reaction_list(self):
        fm = TallyMultiplier(Input(["fm999 (1.0 26)"], BlockType.DATA), jit_parse=False)
        assert fm.bins[0].terms[0] == MultiplierSet(1.0, _mat(26), [])

    def test_add_rejects_other_types(self):
        with pytest.raises(TypeError):
            Reaction(16) + "not a reaction"


class TestDuplicateFmCards:
    def test_duplicate_fm_cards_warn(self):
        problem = montepy.MCNP_Problem(None)
        tally = parse_data(Input(["f4:n 1 2 3"], BlockType.DATA))
        problem.tallies.append(tally)
        fm1 = TallyMultiplier(Input(["fm4 (1.0)"], BlockType.DATA), jit_parse=False)
        fm2 = TallyMultiplier(Input(["fm4 (2.0)"], BlockType.DATA), jit_parse=False)
        problem.tallies.append(fm1)
        with pytest.warns(montepy.exceptions.MalformedInputWarning):
            problem.tallies.append(fm2)

    def test_deleting_tally_cascades_to_multiplier(self):
        problem = montepy.MCNP_Problem(None)
        tally = parse_data(Input(["f4:n 1 2 3"], BlockType.DATA))
        problem.tallies.append(tally)
        fm = TallyMultiplier(
            Input(["fm4 (1.0 26 16)"], BlockType.DATA), jit_parse=False
        )
        problem.tallies.append(fm)
        with pytest.warns(montepy.exceptions.MalformedInputWarning):
            del problem.tallies[4]
        assert fm not in problem.data_inputs
        assert fm not in problem.tallies.multipliers
        assert fm.parent_tally is None

    def test_deleting_tally_without_multiplier_does_not_warn(self):
        problem = montepy.MCNP_Problem(None)
        tally = parse_data(Input(["f4:n 1 2 3"], BlockType.DATA))
        problem.tallies.append(tally)
        with warnings.catch_warnings():
            warnings.simplefilter("error")
            del problem.tallies[4]
        assert tally not in problem.data_inputs

    def test_renumbering_tally_syncs_multiplier_number(self, problem_with_cells):
        problem = problem_with_cells
        tally = parse_data(Input(["f4:n 1 2 3"], BlockType.DATA))
        problem.tallies.append(tally)
        fm = TallyMultiplier(
            Input(["fm4 (1.0 26 16)"], BlockType.DATA), jit_parse=False
        )
        problem.tallies.append(fm)
        tally.number = 14
        assert fm.number == 14

    def test_deleting_tally_removes_fm_from_full_problem_export(self):
        # Regression test for the collection/problem-level cascade: a
        # per-object mcnp_str() check can't see whether the FM actually made
        # it out of the *problem's* data_inputs on a full write.
        problem = montepy.MCNP_Problem(None)
        problem.title = "test problem"
        tally = parse_data(Input(["f4:n 1 2 3"], BlockType.DATA))
        problem.tallies.append(tally)
        fm = TallyMultiplier(
            Input(["fm4 (1.0 26 16)"], BlockType.DATA), jit_parse=False
        )
        problem.tallies.append(fm)
        with pytest.warns(montepy.exceptions.MalformedInputWarning):
            del problem.tallies[4]
        with io.StringIO() as fh:
            problem.write_problem(fh)
            fh.seek(0)
            written = fh.read()
            fh.seek(0)
            new_problem = montepy.read_input(fh)
        assert "fm4" not in written.lower()
        assert 4 not in new_problem.tallies.numbers
        assert new_problem.tallies.multipliers == []

    def test_renumbering_tally_syncs_multiplier_across_full_problem_export(
        self, problem_with_cells
    ):
        problem = problem_with_cells
        problem.title = "test problem"
        iron = montepy.Material(number=26)
        iron.add_nuclide("Fe-56.80c", 1.0)
        problem.materials.append(iron)
        tally = parse_data(Input(["f4:n 1 2 3"], BlockType.DATA))
        problem.tallies.append(tally)
        fm = TallyMultiplier(
            Input(["fm4 (1.0 26 16)"], BlockType.DATA), jit_parse=False
        )
        problem.tallies.append(fm)
        tally.number = 14
        # 4 -> 14 widens the field; MCNP's historically column-based format
        # warns on that regardless of this plan's changes (see test_integration.py).
        with pytest.warns(montepy.exceptions.LineExpansionWarning):
            new_fm = verify_prob_export(problem, fm)
        assert new_fm is not None
        assert new_fm.number == 14
        assert new_fm.parent_tally.number == 14


class TestClone:
    def test_clone_to_new_tally_registers_and_links(self, problem_with_cells):
        problem = problem_with_cells
        tally4 = parse_data(Input(["f4:n 1 2 3"], BlockType.DATA))
        tally14 = parse_data(Input(["f14:n 4 5 6"], BlockType.DATA))
        problem.tallies.append(tally4)
        problem.tallies.append(tally14)
        fm = TallyMultiplier(
            Input(["fm4 (1.0 26 16)"], BlockType.DATA), jit_parse=False
        )
        problem.tallies.append(fm)

        new_fm = fm.number
        clone = fm.clone(tally14)

        assert clone is not fm
        assert clone.number == 14
        assert clone.parent_tally is tally14
        assert tally14.multiplier is clone
        assert clone in problem.data_inputs
        assert clone in problem.tallies.multipliers
        # the original is untouched
        assert fm.number == new_fm
        assert fm.parent_tally.number == 4

    def test_clone_without_tally_is_detached(self):
        fm = TallyMultiplier(
            Input(["fm4 (1.0 26 16)"], BlockType.DATA), jit_parse=False
        )
        clone = fm.clone()
        assert clone is not fm
        assert clone.parent_tally is None
        assert clone.bins[0].terms[0].material is None
        assert clone.bins[0].terms[0].old_mat_number == 26

    def test_clone_to_tally_with_existing_multiplier_warns(self, problem_with_cells):
        problem = problem_with_cells
        tally4 = parse_data(Input(["f4:n 1 2 3"], BlockType.DATA))
        tally14 = parse_data(Input(["f14:n 4 5 6"], BlockType.DATA))
        problem.tallies.append(tally4)
        problem.tallies.append(tally14)
        fm4 = TallyMultiplier(
            Input(["fm4 (1.0 26 16)"], BlockType.DATA), jit_parse=False
        )
        fm14 = TallyMultiplier(
            Input(["fm14 (2.0 27 102)"], BlockType.DATA), jit_parse=False
        )
        problem.tallies.append(fm4)
        problem.tallies.append(fm14)
        with pytest.warns(montepy.exceptions.MalformedInputWarning):
            fm4.clone(tally14)


class TestBlankConstruction:
    def test_blank_tally_multiplier_construction(self):
        fm = TallyMultiplier()
        assert fm.bins == []
        assert str(fm)
        assert repr(fm)

    def test_str_and_repr(self):
        fm = TallyMultiplier("fm4 1.0 5 16")
        assert str(fm) == "TallyMultiplier: 4"
        assert repr(fm) == "TallyMultiplier('fm4 1.0 5 16', number=4, jit_parse=True)"


class TestReprAndEquality:
    """Smoke tests for __repr__, __eq__-against-wrong-type, and otherwise
    unexercised property getters across the tally_multiplier.py value
    objects. Coverage only counts a line as hit if it executes, and pytest
    only reprs on assertion *failure*, so these branches need explicit
    exercising; likewise the existing tests only ever compare MultiplierScore
    via == (which reads the private attributes directly), never through its
    public properties."""

    def test_reaction_expression_eq_wrong_type_and_repr(self):
        expr = Reaction(16) * Reaction(103)
        assert expr != "not an expression"
        assert (
            repr(expr)
            == "ReactionOperation(Reaction(16), ReactionOperator.MULTIPLY, Reaction(103))"
        )

    def test_reaction_number_and_eq_wrong_type_and_repr(self):
        r = Reaction(16)
        assert r.number == 16
        assert r != "not a reaction"
        assert repr(r) == "Reaction(16)"

    def test_attenuator_layer_material_and_eq_wrong_type_and_repr(self):
        material = _mat(26)
        layer = AttenuatorLayer(material, 0.5)
        assert layer.material is material
        assert layer.old_mat_number == 26
        assert layer.is_atom_density is True
        assert layer != "not a layer"
        assert repr(layer) == "AttenuatorLayer(26, 0.5, is_atom_density=True)"

    def test_attenuator_set_constant_and_eq_wrong_type_and_repr(self):
        att = AttenuatorSet(1.0, [AttenuatorLayer(_mat(26), 0.5)])
        assert att.constant == 1.0
        assert att != "not an attenuator set"
        assert (
            repr(att)
            == "AttenuatorSet(1.0, [AttenuatorLayer(26, 0.5, is_atom_density=True)])"
        )

    def test_multiplier_set_eq_wrong_type_and_repr(self):
        ms = MultiplierSet(1.0, _mat(26), [Reaction(16)])
        assert ms != "not a multiplier set"
        assert repr(ms) == "MultiplierSet(1.0, 26, [Reaction(16)])"

    def test_special_multiplier_set_eq_wrong_type_and_repr(self):
        sms = SpecialMultiplierSet(1.0, SpecialMultiplier.INVERSE_WEIGHT)
        assert sms == SpecialMultiplierSet(1.0, SpecialMultiplier.INVERSE_WEIGHT)
        assert sms != "not a special multiplier set"
        assert (
            repr(sms) == "SpecialMultiplierSet(1.0, SpecialMultiplier.INVERSE_WEIGHT)"
        )

    def test_multiplier_score_properties_eq_wrong_type_and_repr(self):
        attenuator = AttenuatorSet(1.0, [AttenuatorLayer(_mat(26), 0.5)])
        score = MultiplierScore(
            1.0, 26, Reaction(16), SpecialMultiplier.INVERSE_WEIGHT, attenuator
        )
        assert score.constant == 1.0
        assert score.material == 26
        assert score.reaction == Reaction(16)
        assert score.kind == SpecialMultiplier.INVERSE_WEIGHT
        assert score.attenuator == attenuator
        assert score != "not a score"
        assert repr(score) == (
            "MultiplierScore(1.0, 26, Reaction(16), SpecialMultiplier.INVERSE_WEIGHT, "
            "AttenuatorSet(1.0, [AttenuatorLayer(26, 0.5, is_atom_density=True)]))"
        )

    def test_multiplier_bin_eq_wrong_type_and_repr(self):
        mb = MultiplierBin([MultiplierSet(1.0, _mat(26), [Reaction(16)])])
        assert mb == MultiplierBin([MultiplierSet(1.0, _mat(26), [Reaction(16)])])
        assert mb != "not a bin"
        assert (
            repr(mb)
            == "MultiplierBin([MultiplierSet(1.0, 26, [Reaction(16)])], attenuator=None)"
        )

    def test_parent_collections(self):
        assert TallyMultiplier._parent_collections() == ()


_ATTENUATOR = AttenuatorSet(
    1.0,
    [
        AttenuatorLayer(_mat(3), 0.05),
        AttenuatorLayer(_mat(4), 0.1, is_atom_density=False),
    ],
)


class TestStr:
    """``str()`` of the FM value objects is a short, readable formula."""

    @pytest.mark.parametrize(
        "obj, expected",
        [
            (Reaction(16), "MT16"),
            (Reaction(-6), "MT-6"),
            (Reaction(16) * Reaction(103), "MT16 * MT103"),
            (Reaction(16) + Reaction(103), "MT16 + MT103"),
            (Reaction(16) - Reaction(103), "MT16 - MT103"),
            (Reaction(16) * Reaction(103) + Reaction(104), "MT16 * MT103 + MT104"),
            (AttenuatorLayer(_mat(26), 0.5), "σ(m26) * 0.5 (atom)"),
            (
                AttenuatorLayer(_mat(26), 0.5, is_atom_density=False),
                "σ(m26) * 0.5 (mass)",
            ),
            (
                _ATTENUATOR,
                "1.0 * exp(-σ(m3) * 0.05 (atom) - σ(m4) * 0.1 (mass))",
            ),
            (MultiplierSet(1.0, _mat(26), [Reaction(16)]), "1.0 * m26 * MT16"),
            (MultiplierSet(2.5, None, [Reaction(16)]), "2.5 * MT16"),
            (MultiplierSet(2.5, None, []), "2.5"),
            (
                MultiplierSet(1.0, _mat(26), [Reaction(16) + Reaction(102)]),
                "1.0 * m26 * (MT16 + MT102)",
            ),
            (
                MultiplierSet(
                    1.0, _mat(26), [Reaction(16), Reaction(16) + Reaction(102)]
                ),
                "1.0 * m26 * [MT16, MT16 + MT102]",
            ),
            (
                SpecialMultiplierSet(1.0, SpecialMultiplier.INVERSE_WEIGHT),
                "1.0 * INVERSE_WEIGHT",
            ),
            (
                MultiplierBin([MultiplierSet(1.0, _mat(26), [Reaction(16)])]),
                "1.0 * m26 * MT16",
            ),
            (MultiplierBin([], _ATTENUATOR), str(_ATTENUATOR)),
            (
                MultiplierBin(
                    [
                        MultiplierSet(1.0, _mat(26), [Reaction(16)]),
                        SpecialMultiplierSet(1.0, SpecialMultiplier.INVERSE_WEIGHT),
                    ],
                    _ATTENUATOR,
                ),
                f"[1.0 * m26 * MT16, 1.0 * INVERSE_WEIGHT] * {_ATTENUATOR}",
            ),
            (
                MultiplierScore(2.0, 26, Reaction(16), None, _ATTENUATOR),
                f"2.0 * m26 * MT16 * {_ATTENUATOR}",
            ),
            (
                MultiplierScore(
                    2.0, None, None, SpecialMultiplier.INVERSE_WEIGHT, None
                ),
                "2.0 * INVERSE_WEIGHT",
            ),
            (MultiplierScore(1.0, None, None, None, _ATTENUATOR), str(_ATTENUATOR)),
        ],
    )
    def test_str(self, obj, expected):
        assert str(obj) == expected

    def test_scores_str(self):
        fm = TallyMultiplier("fm4 ((2.0 5 16 102) (1.0 -1 3 0.05))")
        assert [str(score) for score in fm.bins[0].scores] == [
            "2.0 * m5 * MT16 * MT102 * 1.0 * exp(-σ(m3) * 0.05 (atom))"
        ]

    def test_multiplier_set_str_follows_material_renumber(self):
        mat = montepy.Material(number=5)
        ms = mat & Reaction.N_2N
        mat.number = 50
        assert str(ms) == "1.0 * m50 * MT16"


class TestMultiplierSetMcnpStr:
    @pytest.mark.parametrize(
        "ms, expected",
        [
            (MultiplierSet(1.0, _mat(5), [Reaction(16)]), "1.0 5 16"),
            # Without the 0, MCNP would read 16 as the material.
            (MultiplierSet(1.0, None, [Reaction(16) * Reaction(102)]), "1.0 0 16 102"),
            (
                MultiplierSet(1.0, _mat(5), [Reaction(16) + Reaction(102)]),
                "1.0 5 16 : 102",
            ),
        ],
    )
    def test_built(self, ms, expected):
        assert ms.mcnp_str() == expected

    def test_round_trips(self):
        ms = MultiplierSet(1.0, _mat(5), [Reaction(16), Reaction(16) - Reaction(102)])
        fm = TallyMultiplier(f"fm4 {ms.mcnp_str()}")
        assert fm.bins[0].terms[0] == ms

    def test_parsed_keeps_formatting(self):
        fm = TallyMultiplier("fm4 2.0 5 16 $ comment\n     102")
        assert fm.bins[0].terms[0].mcnp_str() == "2.0 5 16 $ comment\n     102"

    def test_follows_material_renumber(self):
        mat = montepy.Material(number=5)
        ms = mat & Reaction.N_2N
        mat.number = 50
        assert ms.mcnp_str() == "1.0 50 16"


class TestBinRoundTrip:
    """Mutating a TallyMultiplier's bins through the public API must be
    reflected in mcnp_str(), not just in the in-memory Python state."""

    @pytest.mark.parametrize("line", FM_FIXTURE_LINES)
    def test_unmodified_fm_round_trips_exactly(self, line):
        fm = TallyMultiplier(Input([line], BlockType.DATA), jit_parse=False)
        assert fm.mcnp_str() == line
        fm.full_parse()
        assert fm.mcnp_str() == line
        verify_export(fm)

    def test_add_bin_reflected_in_mcnp_str(self):
        fm = TallyMultiplier(
            Input(["fm4 (1.0 26 16)"], BlockType.DATA), jit_parse=False
        )
        fm.add_bin(MultiplierBin([MultiplierSet(2.0, _mat(27), [Reaction(102)])]))
        text = fm.mcnp_str()
        assert "27" in text and "102" in text and "2.0" in text
        # two bins now -- MCNP requires each parenthesized separately.
        assert text.count("(") == 2 and text.count(")") == 2
        verify_export(fm)

    def test_add_single_bin_from_scratch_has_no_extra_parens(self):
        fm = TallyMultiplier()
        fm.number = 4
        fm.add_bin(MultiplierBin([MultiplierSet(1.0, _mat(26), [Reaction(16)])]))
        text = fm.mcnp_str()
        assert "(" not in text and ")" not in text
        verify_export(fm)

    def test_add_attenuator_only_bin(self):
        fm = TallyMultiplier(
            Input(["fm4 (1.0 26 16)"], BlockType.DATA), jit_parse=False
        )
        att_bin = MultiplierBin(
            [], attenuator=AttenuatorSet(1.0, [AttenuatorLayer(_mat(28), 0.2)])
        )
        fm.add_bin(att_bin)
        text = fm.mcnp_str()
        assert "28" in text and "0.2" in text
        new_fm = verify_export(fm)
        assert new_fm.bins[-1].attenuator == att_bin.attenuator
        assert new_fm.bins[-1].terms == []

    def test_blank_fm_add_bin_writes_valid_card(self):
        fm = TallyMultiplier()
        fm.number = 4
        fm.add_bin(MultiplierBin([MultiplierSet(1.0, _mat(26), [Reaction(16)])]))
        text = fm.mcnp_str()
        assert "26" in text and "16" in text
        verify_export(fm)

    def test_remove_bin(self):
        fm = TallyMultiplier(
            Input(["fm4 (1.0 26 16)"], BlockType.DATA), jit_parse=False
        )
        bin_set = MultiplierBin([MultiplierSet(2.0, _mat(27), [Reaction(102)])])
        fm.add_bin(bin_set=bin_set)
        fm.remove_bin(bin_set=bin_set)
        assert bin_set not in fm.bins
        text = fm.mcnp_str()
        assert "27" not in text
        verify_export(fm)

    def test_add_bin_multiplier_set(self):
        fm = TallyMultiplier(
            Input(["fm4 (1.0 26 16)"], BlockType.DATA), jit_parse=False
        )
        mat = montepy.Material(number=27)
        fm.add_bin(mat & Reaction.N_2N)
        assert fm.bins[1] == MultiplierBin(
            [MultiplierSet(1.0, _mat(27), [Reaction(16)])]
        )
        assert TallyMultiplier(fm.mcnp_str()).bins == fm.bins
        verify_export(fm)

    def test_add_bin_multiplier_set_to_blank(self):
        fm = TallyMultiplier()
        fm.number = 4
        mat = montepy.Material(number=27)
        fm.add_bin(bin_set=mat & Reaction.N_2N)
        assert fm.bins == [
            MultiplierBin([MultiplierSet(1.0, _mat(27), [Reaction(16)])])
        ]
        assert TallyMultiplier(fm.mcnp_str()).bins == fm.bins

    def test_add_bin_rejects_other_types(self):
        fm = TallyMultiplier()
        with pytest.raises(TypeError):
            fm.add_bin(Reaction.N_2N)

    def test_set_bins(self):
        fm = TallyMultiplier(
            Input(["fm4 (1.0 26 16) (2.0 27 102)"], BlockType.DATA), jit_parse=False
        )
        mat = montepy.Material(number=28)
        new_bin = MultiplierBin([MultiplierSet(3.0, _mat(29), [Reaction(103)])])
        fm.bins = [mat & Reaction.N_2N, new_bin]
        assert fm.bins == [
            MultiplierBin([MultiplierSet(1.0, _mat(28), [Reaction(16)])]),
            new_bin,
        ]
        assert TallyMultiplier(fm.mcnp_str()).bins == fm.bins
        verify_export(fm)

    def test_set_bins_from_generator(self):
        fm = TallyMultiplier("fm4 (1.0 26 16)")
        sets = [MultiplierSet(1.0, _mat(n), [Reaction(16)]) for n in (5, 6)]
        fm.bins = (s for s in sets)
        assert fm.bins == [MultiplierBin([s]) for s in sets]

    def test_set_bins_returns_copy(self):
        fm = TallyMultiplier("fm4 (1.0 26 16)")
        bins = fm.bins
        bins.append(MultiplierBin([MultiplierSet(1.0, _mat(5), [Reaction(16)])]))
        assert len(fm.bins) == 1

    @pytest.mark.parametrize("value", [[Reaction.N_2N], Reaction.N_2N, "fm4 1 2 3"])
    def test_set_bins_rejects_other_types(self, value):
        fm = TallyMultiplier("fm4 (1.0 26 16)")
        before = fm.bins
        with pytest.raises(TypeError):
            fm.bins = value
        assert fm.bins == before

    def test_multiplier_set_material_object_resolves_live(self):
        mat = montepy.Material()
        mat.number = 26
        built = mat & Reaction.N_2N
        fm = TallyMultiplier()
        fm.number = 4
        fm.add_bin(MultiplierBin([built]))
        assert "26" in fm.mcnp_str()
        mat.number = 99
        text = fm.mcnp_str()
        assert "99" in text
        assert "26" not in text
        assert built.material is mat


@pytest.mark.parametrize("number", [4, 104, 12344])
def test_from_scratch_number_formatting(number):
    with warnings.catch_warnings():
        warnings.simplefilter("error")
        fm = TallyMultiplier(number=number)
        assert fm.format_for_mcnp_input((6, 3, 0))[0].startswith(f"FM{number}")


class TestMaterialLinking:
    """FM sets look their materials up from the problem, like Cell.material."""

    @pytest.mark.parametrize("jit_parse", [True, False])
    def test_parsed_set_links_material(self, jit_parse):
        problem = montepy.read_input(
            "tests/inputs/test_tally.imcnp", jit_parse=jit_parse
        )
        bin_set = problem.tallies[134].multiplier.bins[0]
        term = bin_set.terms[0]
        assert term.old_mat_number == 26
        assert term.material is problem.materials[26]
        layer = bin_set.attenuator.layers[0]
        assert layer.old_mat_number == 28
        assert layer.material is problem.materials[28]

    def test_unlinked_set_has_only_old_number(self):
        fm = TallyMultiplier("fm4 (1.0 26 16)")
        term = fm.bins[0].terms[0]
        assert term.old_mat_number == 26
        assert term.material is None
        assert fm.bins[0].scores[0].material == 26

    @pytest.mark.parametrize("jit_parse", [True, False])
    @pytest.mark.parametrize("touch", [True, False])
    def test_follows_material_renumber(self, jit_parse, touch):
        # Regression test: the FM input kept the old material numbers.
        problem = montepy.read_input(
            "tests/inputs/test_tally.imcnp", jit_parse=jit_parse
        )
        fm = problem.tallies[134].multiplier
        if touch:
            fm.bins
        problem.materials[26].number = 260
        problem.materials[28].number = 280
        text = fm.mcnp_str().splitlines()[-1]
        assert text == "fm134 ((1.0 260 16) (2.0 27 102) (3.0 -1 280 0.1))"
        new_fm = TallyMultiplier(text)
        assert new_fm.bins[0].terms[0].old_mat_number == 260
        assert new_fm.bins[0].attenuator.layers[0].old_mat_number == 280

    def test_missing_material_raises(self):
        problem = montepy.read_input("tests/inputs/test_tally.imcnp")
        fm = problem.tallies[54].multiplier
        del problem.materials[26]
        # Regression test: the message said "MultiplierSet None".
        with pytest.raises(
            montepy.exceptions.BrokenObjectLinkError,
            match="material 26 .* MultiplierSet 54",
        ):
            fm.bins[0].terms[0].material

    def test_set_material(self):
        problem = montepy.read_input("tests/inputs/test_tally.imcnp")
        fm = problem.tallies[54].multiplier
        term = fm.bins[0].terms[0]
        term.material = problem.materials[27]
        assert term.old_mat_number == 27
        assert fm.mcnp_str().splitlines()[-1] == "fm54 (1.0 27 (16) (103))"
        with pytest.raises(TypeError):
            term.material = 27

    def test_set_material_none_writes_zero(self):
        # Without the 0, MCNP would read the first reaction as the material.
        problem = montepy.read_input("tests/inputs/test_tally.imcnp")
        fm = problem.tallies[54].multiplier
        term = fm.bins[0].terms[0]
        term.material = None
        assert term.material is None
        new_fm = TallyMultiplier(fm.mcnp_str().splitlines()[-1])
        new_term = new_fm.bins[0].terms[0]
        assert new_term.old_mat_number == 0
        assert new_term.reactions == [Reaction(16), Reaction(103)]

    def test_problem_clone_links_own_materials(self):
        problem = montepy.read_input("tests/inputs/test_tally.imcnp")
        problem.tallies[134].multiplier.bins
        clone = problem.clone()
        term = clone.tallies[134].multiplier.bins[0].terms[0]
        assert term.material is clone.materials[26]
        clone.materials[26].number = 2600
        assert "2600" in clone.tallies[134].multiplier.mcnp_str()
        assert "2600" not in problem.tallies[134].multiplier.mcnp_str()

    def test_fm_clone_links_problem_materials(self):
        problem = montepy.read_input("tests/inputs/test_tally.imcnp")
        fm = problem.tallies[54].multiplier
        clone = fm.clone()
        assert clone.bins[0].terms[0].material is problem.materials[26]

    def test_pickle_relinks(self):
        problem = montepy.read_input("tests/inputs/test_tally.imcnp")
        problem.tallies[134].multiplier.bins
        new = pickle.loads(pickle.dumps(problem))
        term = new.tallies[134].multiplier.bins[0].terms[0]
        assert term.material is new.materials[26]

    def test_parsed_equals_built(self):
        problem = montepy.read_input("tests/inputs/test_tally.imcnp")
        term = problem.tallies[54].multiplier.bins[0].terms[0]
        built = problem.materials[26] & Reaction(16)
        assert MultiplierSet(1.0, _mat(26), [Reaction(16), Reaction(103)]) == term
        assert built == MultiplierSet(1.0, _mat(26), [Reaction(16)])

    def test_appended_fm_links_material(self):
        # Regression test: an FM input appended to problem.tallies wasn't linked.
        problem = montepy.read_input("tests/inputs/test.imcnp")
        fm = TallyMultiplier("fm1 (1.0 2 103:107)")
        problem.tallies.append(fm)
        assert fm.bins[0].terms[0].material is problem.materials[2]


class TestAppendFromScratch:
    """Regression tests: an FM input built from scratch wasn't attached to its tally."""

    @pytest.mark.parametrize("fm_first", [False, True])
    def test_append_attaches_to_tally(self, fm_first):
        problem = montepy.read_input("tests/inputs/test.imcnp")
        flux = montepy.CellFluxTally(number=14)
        flux.add_cell(problem.cells[1])
        fm = TallyMultiplier(number=14)
        fm.add_bin(problem.materials[2] & Reaction.CAPTURE)
        for obj in (fm, flux) if fm_first else (flux, fm):
            problem.tallies.append(obj)
        assert fm.parent_tally is flux
        assert flux.multiplier is fm
        assert flux.scores == fm.bins[0].scores


class TestWrittenSpacing:
    """Regression tests: rebuilt FM bins were written as "(a b )(c d )"."""

    @pytest.fixture
    def iron(self):
        problem = montepy.read_input("tests/inputs/test.imcnp")
        return problem.materials[2]

    def test_bins(self, iron):
        fm = TallyMultiplier(number=14)
        fm.add_bin(iron & (Reaction.N_P + Reaction.N_ALPHA))
        fm.add_bin(2.0 * (iron & Reaction.CAPTURE))
        assert fm.mcnp_str() == "FM14 (1.0 2 103 : 107) (2.0 2 102)"

    def test_one_bin(self, iron):
        fm = TallyMultiplier(number=14)
        fm.add_bin(iron & Reaction.N_P)
        assert fm.mcnp_str() == "FM14 1.0 2 103"

    def test_reaction_lists(self, iron):
        ms = MultiplierSet(1.0, iron, [Reaction(16), Reaction(102)])
        assert ms.mcnp_str() == "1.0 2 (16) (102)"
        fm = TallyMultiplier(number=14)
        fm.add_bin(ms)
        fm.add_bin(iron & Reaction.CAPTURE)
        assert fm.mcnp_str() == "FM14 (1.0 2 (16) (102)) (1.0 2 102)"

    def test_bin_with_attenuator(self, iron):
        attenuator = AttenuatorSet(1.0, [AttenuatorLayer(iron, 0.5)])
        fm = TallyMultiplier(number=14)
        fm.add_bin(MultiplierBin([iron & Reaction.CAPTURE], attenuator))
        assert fm.mcnp_str() == "FM14 ((1.0 2 102) (1.0 -1 2 0.5))"

    def test_parsed_trailing_space_kept(self):
        # Fully parsed, so it isn't just written from its input lines.
        fm = TallyMultiplier("fm14 (1.0 2 102)  ", jit_parse=False)
        assert fm.mcnp_str() == "fm14 (1.0 2 102)  "

    def test_round_trip(self, iron):
        fm = TallyMultiplier(number=14)
        fm.add_bin(iron & (Reaction.N_P + Reaction.N_ALPHA))
        fm.add_bin(2.0 * (iron & Reaction.CAPTURE))
        new = TallyMultiplier(fm.mcnp_str())
        assert new.bins == fm.bins


class TestMultiplierBacklink:
    """Multiplier sets and attenuator layers keep a weakref to their FM input."""

    @pytest.fixture
    def problem(self):
        return montepy.read_input("tests/inputs/test_tally.imcnp")

    def test_number_is_the_cards(self, problem):
        fm = problem.tallies[134].multiplier
        fm.bins
        pointers = list(fm._material_pointers())
        # Sets and an attenuator layer.
        assert {type(p) for p in pointers} == {MultiplierSet, AttenuatorLayer}
        for pointer in pointers:
            assert pointer._multiplier is fm
            assert pointer.number == 134

    def test_number_follows_tally_renumber(self, problem):
        tally = problem.tallies[134]
        term = tally.multiplier.bins[0].terms[0]
        tally.number = 144
        assert term.number == 144

    def test_unlinked_set_has_no_number(self, problem):
        term = problem.materials[26] & Reaction.CAPTURE
        assert term.number is None
        assert (2.0 * term).number is None

    def test_added_and_removed(self, problem):
        term = problem.materials[26] & Reaction.CAPTURE
        fm = problem.tallies[134].multiplier
        fm.add_bin(term)
        assert term.number == 134
        fm.remove_bin(fm.bins[-1])
        assert term.number is None

    def test_bins_setter_relinks(self, problem):
        fm = problem.tallies[134].multiplier
        old = fm.bins[0].terms[0]
        new = problem.materials[26] & Reaction.CAPTURE
        fm.bins = [new]
        assert new.number == 134
        assert old.number is None

    def test_is_a_weakref(self, problem):
        term = problem.tallies[134].multiplier.bins[0].terms[0]
        assert isinstance(term._multiplier_ref, weakref.ref)

    @pytest.mark.parametrize(
        "copier",
        [
            lambda fm: fm.clone(),
            copy.deepcopy,
            lambda fm: pickle.loads(pickle.dumps(fm)),
        ],
        ids=["clone", "deepcopy", "pickle"],
    )
    def test_copies_link_to_the_copy(self, problem, copier):
        fm = problem.tallies[134].multiplier
        fm.bins
        new = copier(fm)
        pointers = list(new._material_pointers())
        assert pointers
        for pointer in pointers:
            assert pointer._multiplier is new

    def test_problem_clone_links_to_new_card(self, problem):
        problem.tallies[134].multiplier.bins
        new = problem.clone()
        fm = new.tallies[134].multiplier
        term = fm.bins[0].terms[0]
        assert term._multiplier is fm
        assert term.material is new.materials[26]


class TestShortcuts:
    """MCNP's data shortcuts (nR, nI, xM) can be used in an FM input."""

    @pytest.mark.parametrize(
        "line, expected",
        [
            (
                "fm4 (1.0 26 16 2r)",
                Reaction(16) * Reaction(16) * Reaction(16),
            ),
            (
                "fm4 (1.0 26 101 1i 103)",
                Reaction(101) * Reaction(102) * Reaction(103),
            ),
            ("fm4 ((1.0 26 51 2m) (2.0 -1 3 0.5))", Reaction(51) * Reaction(102)),
            ("fm4 1.0 26 16 2r", Reaction(16) * Reaction(16) * Reaction(16)),
            # Regression test: two shortcuts in a row in parentheses were kept
            # as one node, and reading the set raised AttributeError.
            ("fm4 (1.0 26 16 1r 1r)", Reaction(16) * Reaction(16) * Reaction(16)),
            ("fm4 1.0 26 16 1r 1r", Reaction(16) * Reaction(16) * Reaction(16)),
        ],
    )
    def test_reaction_list(self, line, expected):
        fm = TallyMultiplier(line)
        term = fm.bins[0].terms[0]
        assert term.constant == 1.0
        assert term.old_mat_number == 26
        assert term.reactions == [expected]

    @pytest.mark.parametrize(
        "line",
        [
            "fm4 (1.0 26 2j)",
            "fm4 (1.0 26 16 1j 102)",
            "fm4 1.0 26 16 j 102",
            "fm4 (1.0 26 102) (2j 26 102)",
        ],
    )
    def test_jump_rejected(self, line):
        # nJ takes an entry's default (6.3.1 4.4.5.1), and FM entries have none.
        with pytest.raises(montepy.exceptions.MalformedInputError, match="nJ"):
            TallyMultiplier(line, jit_parse=False)

    def test_interpolate_across_constant_and_material(self):
        fm = TallyMultiplier("fm4 1 2i 4")
        assert fm.bins[0].terms[0] == MultiplierSet(
            1.0, _mat(2), [Reaction(3) * Reaction(4)]
        )

    def test_kept_when_a_bin_is_added(self):
        fm = TallyMultiplier("fm4 (1.0 26 16 2r)")
        fm.add_bin(_mat(5) & Reaction.CAPTURE)
        assert fm.mcnp_str() == "fm4 (1.0 26 16 2r) (1.0 5 102)"
        new_fm = verify_export(fm)
        assert new_fm.bins[0] == fm.bins[0]


class TestReactionByNumber:
    def test_named_number_gives_the_constant(self):
        assert Reaction(102) is Reaction.CAPTURE
        assert Reaction(-6) is Reaction.FISSION_MCNP
        assert Reaction(51) is SpecialReaction.INELASTIC_SCATTER_L01

    def test_numpy_int(self):
        np = pytest.importorskip("numpy")
        assert Reaction(np.int64(102)) is Reaction.CAPTURE

    def test_unnamed_number(self):
        reaction = Reaction(11102)
        assert reaction.number == 11102
        assert reaction == Reaction(11102)
        assert repr(reaction) == "Reaction(11102)"

    def test_parsed_reaction_is_the_constant(self):
        fm = TallyMultiplier("fm4 (1.0 26 102)")
        assert fm.bins[0].terms[0].reactions[0] is Reaction.CAPTURE

    @pytest.mark.parametrize(
        "copier",
        [copy.copy, copy.deepcopy, lambda r: pickle.loads(pickle.dumps(r))],
        ids=["copy", "deepcopy", "pickle"],
    )
    def test_copies_are_the_constant(self, copier):
        assert copier(Reaction.CAPTURE) is Reaction.CAPTURE
        assert copier(Reaction(11102)) == Reaction(11102)

    def test_hashable(self):
        assert {Reaction(102), Reaction.CAPTURE, Reaction(11102)} == {
            Reaction.CAPTURE,
            Reaction(11102),
        }
        assert hash(Reaction.N_2N + Reaction.N_P) == hash(Reaction(16) + Reaction(103))

    @pytest.mark.parametrize("number", ["102", 102.0, None])
    def test_not_an_integer(self, number):
        with pytest.raises(TypeError):
            Reaction(number)


class TestTypeChecking:
    @pytest.mark.parametrize("other", [1.5, "16", None, _mat(26)])
    @pytest.mark.parametrize(
        "operation",
        [
            lambda r, o: r * o,
            lambda r, o: r + o,
            lambda r, o: r - o,
            lambda r, o: o * r,
            lambda r, o: o + r,
            lambda r, o: o - r,
        ],
    )
    def test_reaction_operators(self, operation, other):
        with pytest.raises(TypeError):
            operation(Reaction.N_2N, other)

    def test_reaction_operation(self):
        with pytest.raises(TypeError):
            ReactionOperation(16, ReactionOperator.ADD, Reaction(103))
        with pytest.raises(TypeError):
            ReactionOperation(Reaction(16), ":", Reaction(103))

    def test_product(self):
        with pytest.raises(TypeError):
            ReactionOperation._product([16, 103])

    @pytest.mark.parametrize(
        "args",
        [
            ("1.0", None, Reaction(16), None, None),
            (1.0, "m26", Reaction(16), None, None),
            (1.0, None, 16, None, None),
            (1.0, None, None, -1, None),
            (1.0, None, None, None, "attenuator"),
        ],
    )
    def test_multiplier_score(self, args):
        with pytest.raises(TypeError):
            MultiplierScore(*args)

    @pytest.mark.parametrize(
        "args",
        [
            (["not a set"],),
            ([_mat(26) & Reaction(16)], "not an attenuator"),
            (_mat(26) & Reaction(16),),
        ],
    )
    def test_multiplier_bin(self, args):
        with pytest.raises(TypeError):
            MultiplierBin(*args)

    def test_rmul_constant(self):
        with pytest.raises(TypeError):
            "2" * (_mat(26) & Reaction(16))


class TestMaterialIsAnObject:
    """A material is only kept as a number while an FM input is read."""

    @pytest.mark.parametrize(
        "build",
        [
            lambda: MultiplierSet(1.0, 26, [Reaction(16)]),
            lambda: AttenuatorLayer(26, 0.5),
        ],
    )
    def test_number_rejected(self, build):
        with pytest.raises(TypeError):
            build()

    @pytest.mark.parametrize("density", [0, -0.5])
    def test_area_density_positive(self, density):
        with pytest.raises(ValueError):
            AttenuatorLayer(_mat(26), density)

    def test_rmul_keeps_material_object(self):
        material = _mat(26)
        scaled = 2.0 * (material & Reaction(16))
        assert scaled._material is material

    def test_rmul_of_parsed_set_keeps_number(self):
        term = TallyMultiplier("fm4 (1.0 26 16)").bins[0].terms[0]
        scaled = 2.0 * term
        assert scaled.material is None
        assert scaled.old_mat_number == 26
        assert scaled.mcnp_str() == "2.0 26 16"


class TestNodes:
    """Parsed FM sets keep the syntax nodes they were read from."""

    def test_parsed_bins_link_to_tree_groups(self):
        fm = TallyMultiplier(
            "fm4 (1.0 26 16) ((2.0 27 102) (3.0 -1 28 0.1))", jit_parse=False
        )
        groups = fm._tree["data"]["tally"].nodes
        assert fm.bins[0].node is groups[0]
        assert fm.bins[1].node is groups[1]
        inner = [n for n in groups[1].nodes if MultiplierBin._is_group(n)]
        assert fm.bins[1].terms[0].node is inner[0]
        assert fm.bins[1].attenuator.node is inner[1]

    def test_node_is_the_same_every_call(self):
        ms = _mat(26) & Reaction(16)
        assert ms.node is ms.node
        fm = TallyMultiplier("fm4 (1.0 26 16)")
        bin_set = fm.bins[0]
        assert bin_set.node is bin_set.node

    def test_modified_input_keeps_comments_and_spacing(self):
        line = (
            "fm4 ( 1.0  26 16 $ capture\n     102 )  ((2.0 27 102) ( 3.0 -1 28 0.1 ))"
        )
        fm = TallyMultiplier(line, jit_parse=False)
        fm.add_bin(_mat(5) & Reaction.N_2N)
        text = fm.mcnp_str()
        assert text.startswith(
            "fm4 ( 1.0  26 16 $ capture\n     102 )  ((2.0 27 102) ( 3.0 -1 28 0.1 ))"
        )
        assert text.endswith("(1.0 5 16)")
        new_fm = verify_export(fm)
        assert new_fm.bins == fm.bins

    def test_removed_bin_keeps_other_comments(self):
        line = "fm4 (1.0 26 16 $ keep\n     102) (2.0 27 102)"
        fm = TallyMultiplier(line, jit_parse=False)
        fm.remove_bin(fm.bins[1])
        assert fm.mcnp_str() == "fm4 1.0 26 16 $ keep\n     102"

    def test_attenuator_renumber_keeps_constant_text(self):
        problem = montepy.read_input(
            io.StringIO(
                "renumber\n1 0 -1\n\n1 SO 1\n\nm28 1001.80c 1\nf4:n 1\n"
                "fm4 (1.000 -1 28 0.1)\n"
            )
        )
        fm = problem.tallies[4].multiplier
        problem.materials[28].number = 30
        assert fm.mcnp_str() == "fm4 (1.000 -1 30 0.1)"

    def test_built_bin_reuses_parsed_set_nodes(self):
        fm = TallyMultiplier("fm4 (1.0 26 16 $ c\n     102)", jit_parse=False)
        term = fm.bins[0].terms[0]
        new_bin = MultiplierBin([term, _mat(5) & Reaction(16)])
        text = "".join(n.format() for n in new_bin.node.nodes)
        assert "$ c" in text
