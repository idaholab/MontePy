# Copyright 2024-2026, Battelle Energy Alliance, LLC All Rights Reserved.
import io
import warnings

import pytest

import montepy
from montepy.data_inputs.data_parser import parse_data
from montepy.data_inputs.tally import (
    CellFluxTally,
    ChargeDepositionTally,
    CollisionHeatingTally,
    EnergyDepositionTally,
    EnergyDetectorPulseTally,
    FlatGroup,
    LatticeIndex,
    ParticleFilter,
    PathGroup,
    SpatialFilter,
    SurfaceCurrentTally,
    Tally,
    TallyGroup,
)
from montepy.data_inputs.tally_type import Score, TallyType
from montepy.input_parser.block_type import BlockType
from montepy.input_parser.mcnp_input import Input
from montepy.input_parser import syntax_node
from montepy.input_parser.tally_parser import TallyMultiplierParser, TallyParser
from montepy.input_parser.tokens import TallyLexer


class TestTallyParser:
    @pytest.mark.parametrize(
        "line",
        [
            "F4:n (1 3i 5) T",
            "F4:n (1 2 3 4 5) T",
            "F4:n 1 2 3",
            "F4:n (1 3i 5) (7 8 9) T",
            "f4:n (1 3i 5) (7 8 9)",
            "F7 (1 3i 5) (7 8 9)",
            "F7 (1 3i 5) (7 8 9) ",
        ],
    )
    def test_parsing_tally_groups(_, line):
        data = parse_data(line)
        assert data.prefix == "f"

    @staticmethod
    def _parse(parser_class, line):
        tokens = Input([line], BlockType.DATA).tokenize(lexer_class=TallyLexer)
        return parser_class().parse(tokens)

    @staticmethod
    def _children(node):
        if isinstance(node, syntax_node.SyntaxNode):
            return list(node.nodes.values())
        return list(node.nodes)

    @staticmethod
    def _value_nodes(node):
        # Every numeric ValueNode, including the values a shortcut expands to.
        for n in TestTallyParser._children(node):
            if isinstance(n, syntax_node.ShortcutNode):
                yield from (v for v in n.nodes if v.value is not None)
            elif isinstance(n, syntax_node.ValueNode):
                if isinstance(n.value, (int, float)):
                    yield n
            elif isinstance(n, (syntax_node.ListNode, syntax_node.SyntaxNode)):
                yield from TestTallyParser._value_nodes(n)

    @pytest.mark.parametrize(
        "line",
        [
            "f4:n 1 3i 5",
            "f4:n 1 2r",
            "f4:n (1 3i 5) (6 7)",
            "f4:n (1 < 2[-1:1 0:1 0] < 3)",
            "f104:n ((u=1) < 2[0 0 0] < 5)",
        ],
    )
    def test_f_numbers_are_int(_, line):
        tree = TestTallyParser._parse(TallyParser, line)
        values = list(TestTallyParser._value_nodes(tree["data"]["tally"]))
        assert values
        for v in values:
            assert v.type is int
            # A shortcut's virtual values need int tokens, not "2.0".
            assert "." not in str(v._token)

    @staticmethod
    def _runs(node):
        for n in TestTallyParser._children(node):
            if type(n) is syntax_node.ListNode and n.name == "tally number run":
                yield n
            elif isinstance(n, syntax_node.SyntaxNode):
                yield from TestTallyParser._runs(n)

    @pytest.mark.parametrize(
        "line, runs",
        [
            ("f4:n 1 3i 5 (6 7) 8", [[1, 2, 3, 4, 5], [6, 7], [8]]),
            ("f4:n (1 < 2 3i 6[0 0 0] < u=3)", [[1], [2, 3, 4, 5, 6]]),
            ("f4:n 1 2r 3i 5", [[1, 1, 1, 2, 3, 4, 5]]),
            ("f4:n 1 1r 1r 1r", [[1, 1, 1, 1]]),
        ],
    )
    def test_f_numbers_grouped_into_runs(_, line, runs):
        # Each run holds only numbers and shortcuts, and owns its shortcuts,
        # so update_with_new_values can re-zip it without touching the
        # parens, "<", lattice, or u= around it.
        tree = TestTallyParser._parse(TallyParser, line)
        found = list(TestTallyParser._runs(tree["data"]["tally"]))
        assert [[v.value for v in run] for run in found] == runs
        for run in found:
            for n in run.nodes:
                assert isinstance(n, (syntax_node.ValueNode, syntax_node.ShortcutNode))
            assert run._shortcuts == [
                n for n in run.nodes if isinstance(n, syntax_node.ShortcutNode)
            ]
        assert tree["data"].format() == line[len("f4:n ") :]

    def test_f_bins_and_groups_are_keyed_syntax_nodes(_):
        # ListNodes only at the leaves; structure is keyed SyntaxNodes.
        tree = TestTallyParser._parse(TallyParser, "f4:n 1 3i 5 (6 < 7[0 0 0]) 8")
        bins = tree["data"]["tally"]
        assert isinstance(bins, syntax_node.SyntaxNode)
        assert list(bins.nodes) == [("run", 0), ("group", 0), ("run", 1)]
        group = bins[("group", 0)]
        assert isinstance(group, syntax_node.SyntaxNode)
        # The grammar gives a path its levels, and a lattice index its cell.
        assert list(group.nodes) == [
            "start_pad",
            ("level", 0),
            ("sep", 0),
            ("level", 1),
            "end_pad",
        ]
        assert list(group[("level", 0)].nodes) == [("run", 0)]
        assert list(group[("level", 1)].nodes) == [("cell", 0)]
        cell = group[("level", 1)][("cell", 0)]
        assert list(cell.nodes) == [("run", 0), "lattice"]
        assert cell["lattice"].format() == "[0 0 0]"

    def test_next_key_never_reuses_a_number(_):
        from montepy.input_parser.tally_parser import _next_key

        parent = syntax_node.SyntaxNode("tally bins", {})
        for _i in range(3):
            parent.nodes[_next_key(parent, "run")] = syntax_node.ListNode("r")
        del parent.nodes[("run", 0)]
        # One past the highest in use, not the count of children.
        assert _next_key(parent, "run") == ("run", 3)
        assert _next_key(parent, "group") == ("group", 0)

    def test_fm_numbers_stay_float(_):
        tree = TestTallyParser._parse(TallyMultiplierParser, "fm14 (1.0 1 -6)")
        values = list(TestTallyParser._value_nodes(tree["data"]["tally"]))
        assert values and all(v.type is float for v in values)

    @pytest.mark.parametrize(
        "line, numbers",
        [
            ("f4:n 1 2m", [1, 2]),
            ("f4:n 1 1ilog 100", [1, 10, 100]),
            ("f4:n 1 2ilog 1000", [1, 10, 100, 1000]),
            ("f4:n 1 3i 5", [1, 2, 3, 4, 5]),
        ],
    )
    def test_f_shortcuts_with_integral_values(_, line, numbers):
        t = Tally.from_input(line, jit_parse=False)
        assert [g.old_numbers[0] for g in t.groups] == numbers
        assert t.mcnp_str() == line

    @pytest.mark.parametrize("line", ["f4:n 1 2i 5", "f4:n 1 2ilog 10"])
    def test_f_shortcut_with_non_integral_values_raises(_, line):
        with pytest.raises(montepy.exceptions.MalformedInputError, match="non-integer"):
            Tally.from_input(line, jit_parse=False)

    @pytest.mark.parametrize(
        "line",
        [
            # FM reaction-list operators aren't valid in F groups.
            "f4:n (1:2)",
            "f4:n (1 # 2)",
        ],
    )
    def test_f_parser_rejects(_, line):
        assert TestTallyParser._parse(TallyParser, line) is None

    @pytest.mark.parametrize(
        "line", ["fm4 (1.0 1 < 2)", "fm4 (1.0 1[0 0 0])", "fm4 (1.0 u=1)"]
    )
    def test_fm_parser_rejects_path_syntax(_, line):
        assert TestTallyParser._parse(TallyMultiplierParser, line) is None

    def test_parsing_tally_print(_):
        input = Input(["Fq4 f p e"], BlockType.DATA)
        data = parse_data(input)
        assert data.prefix == "fq"

    @pytest.mark.parametrize(
        "test",
        [
            "fm904   (1.0) (1.0 961 103)",
            "fm3064 (1.0 361001 444) $ 1.0=mult",
        ],
    )
    def test_parsing_tally_multiplier(_, test):
        test_lines = {
            "fm904   (1.0) (1.0 961 103)",
            "fm3064 (1.0 361001 444) $ 1.0=mult",
        }
        for test in test_lines:
            print(test)
            input = Input([test], BlockType.DATA)
            data = parse_data(input)

    @pytest.mark.parametrize(
        "line",
        [
            "fs14 -123",
            "fs12 -456 t",
            "fs11 -1 -2",
            "fs16 +1 +2 c",
            "fs17 -1 -2 t c",
        ],
    )
    def test_tally_segment_init(_, line):
        input = Input([line], BlockType.DATA)
        data = parse_data(input)

    @pytest.mark.parametrize("line", ["de4 log 1 2 3 4"])
    def test_de_parsing_jail(_, line):
        data = parse_data(line)
        assert data.mcnp_str() == line
        with pytest.raises(montepy.exceptions.UnsupportedFeature):
            data.data


class TestTallyPathSyntax:
    """Tests for complex MCNP tally path syntax (universe paths, lattice elements)."""

    _parser = TallyParser()
    _lexer = TallyLexer()

    @pytest.mark.parametrize(
        "line",
        [
            "f64:n (1<1)",
            "f74:n (1<1< 2)",
            "f84:n (1<2[0 0 0])",
            "f94:n (1<2[0 0 0]<3)",
            "F154:n,p  (1 < (2[0 0 0] 2[0 1 0]) < 5)",
            "F1464:n  (1 < 2[0:1 0:1 0:0] < 5)",
            "F174:n  (1 < (2[0:1 0:1 0:0]) < 5)",
            "F184:n  (1 < 2[0 0 0, 0 1 0] < 5)",
            "F184:n  (1 < 2[0 0 0,0 1 0] < 5)",  # comma with no trailing padding
            "F194:n  (1 < 2 < 5)",
            "F104:n  ((u=1) < 2[0 0 0] < 5)",
            "F114:n  (u=1 < 2[0 0 0] < 5)",
        ],
    )
    def test_tally_path_parsing(self, line):
        result = self._parser.parse(self._lexer.tokenize(line))
        assert result is not None, f"TallyParser failed to parse: {line}"


class TestFmesh:
    # this is hacky; just makes sure it doesn't crash
    @pytest.mark.parametrize("line", ["fmesh14:n vec=0 0 0", "fmesh14:n vec=0, 0, 0"])
    def test_fmesh_parse(_, line):
        parse_data(line)


class TestTallyTypeShape:
    """TallyType's value is (mnemonic, modulo, modifier), not a bare digit,
    so it can represent +Fn variants (and eventually FMESH/TMESH) without
    another redesign."""

    @pytest.mark.parametrize(
        "member, mnemonic, modulo, modifier",
        [
            (TallyType.CELL_FLUX, "F", 4, None),
            (TallyType.ENERGY_DEPOSITION, "F", 6, None),
            (TallyType.COLLISION_HEATING, "F", 6, "+"),
            (TallyType.ENERGY_DETECTOR_PULSE, "F", 8, None),
            (TallyType.CHARGE_DEPOSITION, "F", 8, "+"),
            (TallyType.CELL_ENERGY_FLUX, "F", 4, "*"),
            (TallyType.ENERGY_DEPOSITION_JERKS, "F", 6, "*"),
            (TallyType.DETECTOR_ENERGY_DEPOSITION, "F", 8, "*"),
        ],
    )
    def test_mnemonic_modulo_modifier(self, member, mnemonic, modulo, modifier):
        assert member.mnemonic == mnemonic
        assert member.modulo == modulo
        assert member.modifier == modifier

    def test_plain_and_modifier_variants_are_distinct_members(self):
        assert TallyType.ENERGY_DEPOSITION != TallyType.COLLISION_HEATING
        assert TallyType.ENERGY_DETECTOR_PULSE != TallyType.CHARGE_DEPOSITION

    def test_repr_is_friendly(self):
        assert repr(TallyType.CELL_FLUX) == "<TallyType.CELL_FLUX: 4>"
        assert repr(TallyType.COLLISION_HEATING) == "<TallyType.COLLISION_HEATING: +6>"

    def test_score_new_members(self):
        assert Score.COLLISION_HEATING != Score.ENERGY_DEPOSITION
        assert Score.CHARGE_DEPOSITION != Score.PULSE_HEIGHT


@pytest.fixture
def tally_problem():
    return montepy.read_input("tests/inputs/test_tally.imcnp")


class TestTallyObject:
    """Tests for the Tally object model: clone, clone_as, scores, filters."""

    def test_clone_same_type(self, tally_problem):
        flux_tally = tally_problem.tallies[4]
        clone = flux_tally.clone()
        assert clone.number != flux_tally.number
        assert clone.number % 10 == 4
        assert clone in tally_problem.tallies
        assert list(clone.cells.numbers) == list(flux_tally.cells.numbers)

    def test_clone_as_class(self, tally_problem):
        flux_tally = tally_problem.tallies[4]
        new = flux_tally.clone_as(EnergyDepositionTally)
        assert isinstance(new, EnergyDepositionTally)
        assert new.number % 10 == 6
        assert new in tally_problem.tallies
        assert list(new.cells.numbers) == list(flux_tally.cells.numbers)
        assert new.scores == [Score.ENERGY_DEPOSITION]

    def test_clone_as_enum(self, tally_problem):
        flux_tally = tally_problem.tallies[4]
        new = flux_tally.clone_as(TallyType.ENERGY_DEPOSITION)
        assert isinstance(new, EnergyDepositionTally)
        assert new.number % 10 == 6
        assert new in tally_problem.tallies

    def test_clone_as_incompatible_category(self, tally_problem):
        surface_tally = tally_problem.tallies[1]
        with pytest.raises(ValueError):
            surface_tally.clone_as(CellFluxTally)

    def test_clone_as_bad_type(self, tally_problem):
        flux_tally = tally_problem.tallies[4]
        with pytest.raises(TypeError):
            flux_tally.clone_as("f6")

    @pytest.mark.parametrize(
        "number, expected",
        [
            (1, [Score.CURRENT]),
            (2, [Score.FLUX]),
            # not 4: it has a linked fm4 input, tested in test_tally_multiplier.py
            (34, [Score.FLUX]),
            (6, [Score.ENERGY_DEPOSITION]),
            (7, [Score.FISSION_ENERGY_DEPOSITION]),
            (8, [Score.PULSE_HEIGHT]),
        ],
    )
    def test_scores_default(self, tally_problem, number, expected):
        assert tally_problem.tallies[number].scores == expected

    def test_filters_default(self, tally_problem):
        surface_tally = tally_problem.tallies[1]  # f1:n,p 1000
        filters = surface_tally.filters
        assert len(filters) == 2
        particle_filter, spatial_filter = filters
        assert isinstance(particle_filter, ParticleFilter)
        assert isinstance(spatial_filter, SpatialFilter)
        assert set(particle_filter.particles) == set(surface_tally.particle_classifiers)
        assert spatial_filter.groups == surface_tally.groups

    def test_add_cell_before_full_parse_preserves_existing_groups(self, tally_problem):
        # Regression test: add_cell/add_group/add_path_group must trigger a
        # full parse *before* mutating _groups, or the mutation is silently
        # lost the next time a @needs_full_ast getter forces a full parse.
        flux_tally = tally_problem.tallies[4]  # f4:n 1 2 3
        assert not flux_tally.fully_parsed
        new_cell = tally_problem.cells[1].clone()
        flux_tally.add_cell(new_cell)
        assert flux_tally.fully_parsed
        numbers = list(flux_tally.cells.numbers)
        assert {1, 2, 3}.issubset(set(numbers))
        assert new_cell.number in numbers

    def test_from_input_invalid_tally_type_digit(self):
        with pytest.raises(montepy.exceptions.MalformedInputError):
            parse_data(Input(["f3:n 1 2 3"], BlockType.DATA))

    def test_direct_tally_construction_invalid_digit(self):
        # Tally() bypasses from_input's dispatch-time digit check, so
        # _parse_tally_body must catch it too, once fully parsed.
        from montepy.data_inputs.tally import Tally

        t = Tally(Input(["f3:n 1 2 3"], BlockType.DATA), jit_parse=True)
        with pytest.raises(montepy.exceptions.MalformedInputError):
            t.groups

    @pytest.mark.parametrize(
        "line",
        [
            "f5:n 0 0 0 0.5",
            "F15:p 1 2 3 -0.5 4 5 6 0.1",
            "*f25:p 0 0 0 1",
            "fm5 (1 10 -2)",
        ],
    )
    def test_detector_tally_read_as_plain_data_input(self, line):
        # Review feedback (PR #1005): F5 detector tallies have their own
        # syntax and aren't supported yet (see #1024), so they, and FM inputs
        # for them, are parsed like any unimplemented data input.
        data = parse_data(Input([line], BlockType.DATA))
        assert type(data) is montepy.data_inputs.data_input.DataInput
        assert data.mcnp_str() == line
        # A full parse must work too, e.g. for read_input(jit_parse=False):
        # the tally parser read detector coordinates as integers.
        data.full_parse()
        assert data.mcnp_str() == line

    def test_detector_tally_from_input_unsupported(self):
        with pytest.raises(montepy.exceptions.UnsupportedFeature):
            Tally.from_input("f5:n 0 0 0 0.5")

    def test_detector_tally_and_multiplier_round_trip_in_problem(self, tmp_path):
        tally_lines = ["F4:n 1", "F5:n 0 0 0 0.5", "FM5 (1 10 -2)"]
        path = tmp_path / "f5.imcnp"
        path.write_text(
            "\n".join(
                ["F5 test", "1 0 -1 imp:n=1", "2 0 1 imp:n=0", "", "1 so 5", ""]
                + ["m10 1001.80c 1"]
                + tally_lines
            )
            + "\n"
        )
        problem = montepy.read_input(path)
        assert [t.number for t in problem.tallies] == [4]
        assert list(montepy.read_input(path, jit_parse=False).tallies.numbers) == [4]
        assert [d.mcnp_str() for d in problem.data_inputs][1:] == tally_lines
        out = tmp_path / "out.imcnp"
        problem.write_problem(out)
        assert out.read_text().splitlines()[7:10] == tally_lines

    def test_dispatch_class_uses_actual_mnemonic_not_hardcoded_f(self):
        # Regression test: _dispatch_class used to hard-bake the "F"
        # mnemonic internally, so it could never distinguish a real F input
        # digit/modifier combination from the same combination under a
        # different (currently hypothetical) mnemonic.
        with pytest.raises(montepy.exceptions.MalformedInputError):
            Tally._dispatch_class("f4:n 1", 4, mnemonic="G")
        assert Tally._dispatch_class("f4:n 1", 4, mnemonic="F") is CellFluxTally

    @pytest.mark.parametrize(
        "line", ["f4:n 1 J 3", "f4:n 1 2j 3", "f4:n j", "f4:n (1 j 3)", "f4:n (1 < j)"]
    )
    def test_jump_in_tally_numbers_raises(self, line):
        # A jump used to be dropped silently: "f4:n 1 J 3" read as cells 1 and 3.
        with pytest.raises(montepy.exceptions.MalformedInputError, match="jump"):
            CellFluxTally(Input([line], BlockType.DATA), jit_parse=False)

    def test_universe_spec_nested_in_bare_group(self):
        # A universe designator wrapped in its own parens, inside a group
        # with no `<` path separator at all, is a nested union: of any cell
        # in universe 2.
        t = CellFluxTally(Input(["f4:n (5 (u=2) 7)"], BlockType.DATA))
        nested = t.groups[0].members[1]
        assert nested.universe_spec == 2
        assert nested.is_grouped
        assert t.groups[0].universe_spec is None

    @pytest.mark.parametrize("line", ["f", "f4:n( 1", "f4:n,1 1"])
    def test_from_input_malformed_classifier_raises_parsing_error(self, line):
        # The light parser fails on these with a bare exception (or, for
        # "f", returns no number); from_input must surface the full
        # parser's ParsingError instead.
        with pytest.raises(montepy.exceptions.ParsingError):
            parse_data(Input([line], BlockType.DATA))

    def test_from_input_two_particle_lists_raises_parsing_error(self):
        with pytest.raises(montepy.exceptions.ParsingError):
            Tally.from_input(Input(["f4:n:p 1"], BlockType.DATA))

    @pytest.mark.parametrize(
        "line, tally_type",
        [
            ("f6:n 1", "ENERGY_DEPOSITION"),
            ("*f6:n 1", "ENERGY_DEPOSITION_JERKS"),
            ("+f6:n 1", "COLLISION_HEATING"),
        ],
    )
    def test_tally_type_without_full_parse(self, line, tally_type):
        # tally_type and tally_units come from the classifier, so they don't
        # need a full parse, but must still be right for a "*" or "+" tally.
        tally = Tally.from_input(line)
        assert tally.tally_type is TallyType[tally_type]
        assert tally.tally_units is TallyType[tally_type].units
        assert not tally.fully_parsed

    def test_scores_fully_parses_multiplier(self, tally_problem):
        tally = tally_problem.tallies[4]
        multiplier = tally.multiplier
        assert not multiplier.fully_parsed
        assert tally.scores == [score for b in multiplier.bins for score in b.scores]
        assert multiplier.fully_parsed

    def test_from_input_rejects_two_particle_lists(self):
        # Regression test: the full parser accepted "f4:n:p" by silently
        # dropping the "n".
        with pytest.raises(montepy.exceptions.ParsingError):
            parse_data(Input(["f4:n:p 1"], BlockType.DATA))

    def test_clone_as_non_tally_type_raises_type_error(self, tally_problem):
        interpolated_tally = tally_problem.tallies[34]
        with pytest.raises(TypeError):
            interpolated_tally.clone_as(str)

    def test_clone_as_custom_subclass_outside_category_raises(self, tally_problem):
        from montepy.data_inputs.tally import Tally

        class CustomTally(Tally):
            _TALLY_TYPE = TallyType.CELL_FLUX

        interpolated_tally = tally_problem.tallies[34]
        with pytest.raises(ValueError):
            interpolated_tally.clone_as(CustomTally)

    def test_str_and_repr(self):
        from montepy.data_inputs.tally import Tally

        t = Tally.from_input("f4:n 1 2")
        assert str(t) == "CellFluxTally: 4"
        assert repr(t) == "CellFluxTally('f4:n 1 2', number=4, jit_parse=True)"

    def test_all_fixture_tallies_fully_parse(self, tally_problem):
        # Force a full parse of every tally in the fixture, including the
        # path/lattice/universe forms (104, 114, 154, 1464, 174, 184, 194)
        # that no other test touches directly.
        for t in tally_problem.tallies:
            groups = t.groups
            assert groups is not None
            assert len(groups) > 0
            _ = t.include_total

    def test_include_total(self, tally_problem):
        assert tally_problem.tallies[24].include_total is True
        assert tally_problem.tallies[34].include_total is True
        assert tally_problem.tallies[1].include_total is False

    def test_contains_linked_flat_group(self, tally_problem):
        interpolated_tally = tally_problem.tallies[34]
        assert tally_problem.cells[1] in interpolated_tally
        assert tally_problem.cells[99] not in interpolated_tally

    def test_contains_linked_path_group(self, tally_problem):
        path_tally = tally_problem.tallies[64]
        assert tally_problem.cells[1] in path_tally

    def test_contains_forces_full_parse(self, tally_problem):
        # __contains__ is @needs_full_ast: membership must be checked
        # against real data, not silently read as False while still JIT.
        interpolated_tally = tally_problem.tallies[34]
        assert not interpolated_tally.fully_parsed
        assert tally_problem.cells[1] in interpolated_tally
        assert interpolated_tally.fully_parsed

    def test_contains_unlinked_flat_group_by_number_only(self):
        t = CellFluxTally(Input(["f4:n 1 2 3"], BlockType.DATA))

        class FakeCellByNumber:
            number = 2

        assert FakeCellByNumber() in t

    def test_contains_unlinked_flat_group_by_old_number(self):
        t = CellFluxTally(Input(["f4:n 1 2 3"], BlockType.DATA))

        class FakeCellByOldNumber:
            old_number = 2

        assert FakeCellByOldNumber() in t

    def test_number_validator_rejects_wrong_digit(self, tally_problem):
        interpolated_tally = tally_problem.tallies[34]
        with pytest.raises(ValueError):
            interpolated_tally.number = 16

    def test_clone_unlinked_tally(self):
        t = CellFluxTally(Input(["f4:n 1 2 3"], BlockType.DATA))
        clone = t.clone()
        assert clone.number != t.number
        assert clone.number % 10 == 4

    def test_clone_as_unlinked_tally(self):
        t = CellFluxTally(Input(["f4:n 1 2 3"], BlockType.DATA))
        new = t.clone_as(EnergyDepositionTally)
        assert isinstance(new, EnergyDepositionTally)
        assert new.number % 10 == 6

    def test_clone_as_same_type_delegates_to_clone(self, tally_problem):
        interpolated_tally = tally_problem.tallies[34]
        new = interpolated_tally.clone_as(type(interpolated_tally))
        assert new.number % 10 == 4
        assert new in tally_problem.tallies

    def test_clone_starting_number_needs_alignment(self, tally_problem):
        # starting_number's digit (9) doesn't match the tally type's digit
        # (4), forcing _align_to_type's "aligned < start" +10 branch.
        interpolated_tally = tally_problem.tallies[34]
        new = interpolated_tally.clone(starting_number=9)
        assert new.number % 10 == 4
        assert new.number >= 14

    def test_tallies_step_defaults_to_10(self, tally_problem):
        # Review feedback (PR #1005): Tallies.step should default to 10,
        # since _next_number_for_type's candidates must always be spaced by
        # a multiple of 10 to preserve the trailing type digit.
        assert tally_problem.tallies.step == 10

    def test_tallies_step_rejects_non_multiple_of_10(self, tally_problem):
        with pytest.raises(ValueError):
            tally_problem.tallies.step = 3

    def test_next_number_for_type_honors_explicit_step(self, tally_problem):
        # Regression test: _next_number_for_type used to multiply the
        # collection's step by 10 internally (candidate += step * 10),
        # silently doubling the effective spacing whenever step was set to
        # anything other than its old default of 1. Now that step's
        # docstring-promised meaning ("the gap between successive
        # candidates") is literal, setting step=20 should space candidates
        # by 20, not 200. Every multiple-of-20 candidate from 14 up through
        # 254 is already taken in the fixture; 274 is the first free one.
        tally_problem.tallies.step = 20
        interpolated_tally = tally_problem.tallies[34]
        new = interpolated_tally.clone(starting_number=14)
        assert new.number == 274

    def test_blank_tally_construction(self):
        t = CellFluxTally()
        assert t.groups == []

    def test_cell_tallies_skips_full_parse_of_non_referencing_tallies(
        self, tally_problem
    ):
        # Cell.tallies used to scan every tally in the problem and force a
        # full parse of each one (via `self in t`) just to check
        # membership -- catastrophic for a problem with many still-JIT
        # tallies. It should now pre-filter with a cheap raw-text search
        # first, and only fully parse tallies that could plausibly match.
        cell = tally_problem.cells[1]
        non_referencing = tally_problem.tallies[2]  # f2:p 1005 -- no cell 1
        referencing = tally_problem.tallies[4]  # f4:n 1 2 3
        assert not non_referencing.fully_parsed
        assert not referencing.fully_parsed

        found = {t.number for t in cell.tallies}

        assert not non_referencing.fully_parsed
        assert referencing.fully_parsed
        assert 4 in found
        assert 2 not in found


class TestTallyBuilders:
    """Tests for the from-scratch tally-building API: add_surface, add_group,
    add_path_group, and PathGroup.inside chaining."""

    @pytest.mark.parametrize("hundreds", [0, 10, 123])
    @pytest.mark.parametrize(
        "cls",
        [
            montepy.SurfaceCurrentTally,
            montepy.SurfaceFluxTally,
            montepy.CellFluxTally,
            montepy.EnergyDepositionTally,
            montepy.FissionEnergyDepositionTally,
            montepy.EnergyDetectorPulseTally,
            montepy.data_inputs.tally.CollisionHeatingTally,
            montepy.data_inputs.tally.ChargeDepositionTally,
            montepy.SurfaceEnergyCurrentTally,
            montepy.SurfaceEnergyFluxTally,
            montepy.CellEnergyFluxTally,
            montepy.DetectorEnergyDepositionTally,
        ],
    )
    def test_from_scratch_classifier_formatting(self, cls, hundreds):
        # The default number placeholder must not leave stray padding once
        # a real number of any width is assigned.
        tally_type = cls._TALLY_TYPE
        number = hundreds * 10 + tally_type.modulo
        t = cls()
        t.number = number
        if issubclass(cls, montepy.data_inputs.tally.CellTally):
            t.add_cell(montepy.Cell(number=5))
        else:
            surf = montepy.surfaces.Surface()
            surf.number = 5
            t.add_surface(surf)
        assert t.mcnp_str().startswith(f"{tally_type.modifier or ''}F{number} 5")

    def test_surface_tally_add_surface_and_group(self, tally_problem):
        # f1:n,p 1000 -- only surface 1000 so far
        surface_tally = tally_problem.tallies[1]
        s = tally_problem.surfaces[1005]
        surface_tally.add_surface(s)
        assert s in surface_tally.surfaces
        assert surface_tally.groups[-1].old_numbers == [s.number]

        s_already_present = tally_problem.surfaces[1000]
        s_new = tally_problem.surfaces[1010]
        surface_tally.add_group(s_already_present, s_new)
        assert surface_tally.groups[-1].is_grouped
        assert set(surface_tally.groups[-1].old_numbers) == {
            s_already_present.number,
            s_new.number,
        }
        assert s_new in surface_tally.surfaces

    def test_surface_tally_add_path_group_and_inside_chaining(self, tally_problem):
        surface_tally = tally_problem.tallies[1]
        inner_surface = tally_problem.surfaces[1000]
        outer_surface = tally_problem.surfaces[1005]
        pg = surface_tally.add_path_group(inner_surface)
        assert isinstance(pg, PathGroup)
        pg.inside(outer_surface, lattice=[0, 0, 0])
        assert pg in surface_tally.groups
        assert len(pg.levels) == 2

        # Re-linking must resolve the newly added PathGroup too -- but only
        # its innermost (scored) level; s2 is a containment level (per the
        # MCNP manual's Si/Ci distinction), never itself "in" .surfaces.
        surface_tally.link_to_problem(tally_problem)
        assert inner_surface in surface_tally.surfaces
        assert outer_surface not in surface_tally.surfaces

    def test_link_group_surfaces_raises_on_missing_surface(self, tally_problem):
        # Regression test: linking groups used to silently skip a number
        # with no matching surface (continue past the KeyError). It should
        # now raise a clear BrokenObjectLinkError instead, matching
        # UnitHalfSpace.update_pointers' error handling.
        surface_tally = tally_problem.tallies[1]
        _ = surface_tally.surfaces  # force full parse
        surface_tally._groups.append(FlatGroup([99999], is_grouped=False))
        with pytest.raises(montepy.exceptions.BrokenObjectLinkError):
            surface_tally.link_to_problem(tally_problem)

    def test_link_group_cells_raises_on_missing_cell(self, tally_problem):
        interpolated_tally = tally_problem.tallies[34]
        _ = interpolated_tally.cells  # force full parse
        interpolated_tally._groups.append(FlatGroup([99999], is_grouped=False))
        with pytest.raises(montepy.exceptions.BrokenObjectLinkError):
            interpolated_tally.link_to_problem(tally_problem)

    def test_add_cell_adds_each_as_its_own_bin(self, tally_problem):
        tally = tally_problem.tallies[34]
        cells = [tally_problem.cells[n] for n in (7, 8, 99)]
        groups_before = len(tally.groups)
        tally.add_cell(*cells)
        new_groups = tally.groups[groups_before:]
        assert [g.old_numbers for g in new_groups] == [[7], [8], [99]]
        assert not any(g.is_grouped for g in new_groups)
        assert all(c in tally.cells for c in cells)

    def test_add_surface_adds_each_as_its_own_bin(self, tally_problem):
        tally = tally_problem.tallies[1]
        surfaces = [tally_problem.surfaces[n] for n in (1005, 1010)]
        tally.add_surface(*surfaces)
        assert [g.old_numbers for g in tally.groups[-2:]] == [[1005], [1010]]

    @pytest.mark.parametrize("method", ["add_cell", "add_group"])
    def test_cell_builders_need_a_cell(self, method):
        tally = CellFluxTally()
        with pytest.raises(ValueError):
            getattr(tally, method)()
        assert tally.groups == []

    def test_add_surface_needs_a_surface(self):
        tally = montepy.SurfaceFluxTally()
        with pytest.raises(ValueError):
            tally.add_surface()
        assert tally.groups == []

    def test_base_tally_has_no_units(self):
        assert Tally().tally_units is None

    def test_parse_tally_into_problem(self, tally_problem):
        tally = tally_problem.parse("f994:n 1 2")
        assert tally in tally_problem.tallies
        assert tally in tally_problem.data_inputs
        multiplier = tally_problem.parse("fm994 (1.0 1 18)")
        assert tally.multiplier is multiplier

    def test_add_particle(self):
        tally = Tally.from_input("f4:n 1 2", jit_parse=False)
        assert tally.particles == {montepy.Particle.NEUTRON}
        tally.particles = tally.particles | {montepy.Particle.PHOTON}
        assert tally.mcnp_str() == "f4:n,p 1 2"
        expected = {montepy.Particle.NEUTRON, montepy.Particle.PHOTON}
        assert set(tally.particle_classifiers) == expected
        assert tally.filters[0].particles == expected

    def test_set_particles_keeps_list_order(self):
        tally = Tally.from_input("f4:n 1 2", jit_parse=False)
        tally.particles = [montepy.Particle.PHOTON, montepy.Particle.ELECTRON]
        assert tally.mcnp_str() == "f4:p,e 1 2"

    def test_set_particles_on_tally_from_scratch(self):
        tally = CellFluxTally(number=14)
        tally.add_cell(montepy.Cell(number=1))
        assert tally.particles == set()
        tally.particles = {montepy.Particle.NEUTRON}
        assert tally.mcnp_str().rstrip() == "F14:n 1"

    def test_set_no_particles_raises(self):
        tally = Tally.from_input("f4:n 1 2", jit_parse=False)
        with pytest.raises(ValueError):
            tally.particles = set()

    def test_collision_heating_has_no_particles(self):
        tally = Tally.from_input("+f6 1", jit_parse=False)
        assert tally.particles == set()
        with pytest.raises(ValueError):
            tally.particles = {montepy.Particle.NEUTRON}

    def test_cell_tally_add_group(self, tally_problem):
        interpolated_tally = tally_problem.tallies[34]  # cells 1,2,3,5 -- 99 is new
        c_already_present = tally_problem.cells[1]
        c_new = tally_problem.cells[99]
        interpolated_tally.add_group(c_already_present, c_new)
        assert interpolated_tally.groups[-1].is_grouped
        assert set(interpolated_tally.groups[-1].old_numbers) == {
            c_already_present.number,
            c_new.number,
        }
        assert c_new in interpolated_tally.cells

    def test_cell_tally_add_path_group_and_inside_chaining(self, tally_problem):
        interpolated_tally = tally_problem.tallies[34]
        inner_cell, outer_cell = tally_problem.cells[1], tally_problem.cells[2]
        pg = interpolated_tally.add_path_group(inner_cell)
        assert isinstance(pg, PathGroup)
        pg.inside(outer_cell)
        assert pg in interpolated_tally.groups
        assert len(pg.levels) == 2


def verify_export(tally):
    """Format ``tally`` to MCNP text, re-parse it standalone, and confirm
    the result is equivalent. Mirrors the ``verify_export`` convention in
    ``tests/test_surfaces.py``/``tests/test_cell_problem.py``."""
    output = tally.format_for_mcnp_input((6, 3, 0))
    joined = "\n".join(output)
    assert joined == tally.mcnp_str((6, 3, 0))
    new_tally = type(tally)(joined)
    assert new_tally.number == tally.number
    assert new_tally.tally_type == tally.tally_type
    assert new_tally.include_total == tally.include_total
    assert len(new_tally.groups) == len(tally.groups)
    for old_group, new_group in zip(tally.groups, new_tally.groups):
        assert isinstance(new_group, type(old_group))
        if isinstance(old_group, FlatGroup):
            assert old_group.is_grouped == new_group.is_grouped
    return new_tally


def verify_prob_export(problem, tally):
    """Write the whole ``problem`` out and re-read it, returning the
    equivalent tally from the new problem. The only test shape that can
    catch bugs in problem/collection-level registration (e.g. an FM input
    silently missing from ``data_inputs``), since a per-object
    :func:`verify_export` check never sees the problem at all."""
    with io.StringIO() as fh:
        problem.write_problem(fh)
        fh.seek(0)
        new_problem = montepy.read_input(fh)
    return new_problem.tallies[tally.number]


class TestPlusModifierTallies:
    """+F6 (collision heating) and +F8 (charge deposition) are distinct
    Tally subclasses from plain F6/F8, distinguished only by a leading
    ``+`` in the classifier -- not by tally-type digit."""

    @pytest.mark.parametrize("jit_parse", [True, False])
    @pytest.mark.parametrize(
        "line, expected_class, expected_score",
        [
            ("+F6:n 1 2 3", CollisionHeatingTally, Score.COLLISION_HEATING),
            ("+F8:p 1", ChargeDepositionTally, Score.CHARGE_DEPOSITION),
        ],
    )
    def test_dispatch(self, jit_parse, line, expected_class, expected_score):
        t = Tally.from_input(line, jit_parse=jit_parse)
        assert isinstance(t, expected_class)
        assert t.scores == [expected_score]

    def test_invalid_modifier_digit_combination_raises(self):
        with pytest.raises(montepy.exceptions.MalformedInputError):
            Tally.from_input("+F4:n 1 2 3", jit_parse=False)

    @pytest.mark.parametrize("line", ["+f6:n 1 2 3", "+f8:p 1"])
    def test_round_trip(self, line):
        t = Tally.from_input(line, jit_parse=False)
        assert t.mcnp_str() == line
        verify_export(t)

    def test_from_scratch_construction_writes_modifier(self):
        t = CollisionHeatingTally(number=16)
        t.add_cell(montepy.Cell(number=1))
        with warnings.catch_warnings():
            warnings.simplefilter("error")
            text = t.mcnp_str()
        assert text.strip().startswith("+F16")

    def test_clone_as_adds_modifier(self):
        flux = CellFluxTally(Input(["f4:n 1 2 3"], BlockType.DATA), jit_parse=False)
        heat = flux.clone_as(CollisionHeatingTally)
        assert isinstance(heat, CollisionHeatingTally)
        assert "+" in heat.mcnp_str()

    def test_clone_as_removes_modifier(self):
        heat = Tally.from_input("+F6:n 1 2 3", jit_parse=False)
        back = heat.clone_as(EnergyDepositionTally)
        assert isinstance(back, EnergyDepositionTally)
        # The empty modifier isn't padded to the width of the old "+".
        assert back.mcnp_str().startswith("F")

    @pytest.mark.parametrize(
        "cls, prefix", [(CellFluxTally, "F"), (CollisionHeatingTally, "+F")]
    )
    @pytest.mark.parametrize("number", [None, 104, 12344])
    def test_from_scratch_number_formatting(self, cls, prefix, number):
        if number is not None:
            number = number - number % 10 + cls._TALLY_TYPE.modulo
        with warnings.catch_warnings():
            warnings.simplefilter("error")
            tally = cls() if number is None else cls(number=number)
            # An unnumbered tally is the smallest number of its type.
            expected = cls._TALLY_TYPE.modulo if number is None else number
            assert tally.number == expected
            assert tally.mcnp_str().rstrip() == f"{prefix}{expected}"

    @pytest.mark.parametrize("jit_parse", [True, False])
    def test_parsed_tally_without_modifier_writes(self, jit_parse):
        tally = Tally.from_input("F4:n 1", jit_parse=jit_parse)
        tally.add_cell(montepy.Cell(number=5))
        assert tally.mcnp_str().startswith("F4:n 1 5")

    @pytest.mark.parametrize(
        "cls", [CellFluxTally, CollisionHeatingTally, montepy.CellEnergyFluxTally]
    )
    def test_from_scratch_tally_has_modifier_node(self, cls):
        tally = cls(number=cls._TALLY_TYPE.modulo)
        assert tally._classifier.modifier.value == (cls._TALLY_TYPE.modifier or "")

    def test_clone_as_bare_tally_type_works(self):
        flux = CellFluxTally(Input(["f4:n 1 2 3"], BlockType.DATA), jit_parse=False)
        heat = flux.clone_as(TallyType.COLLISION_HEATING)
        assert isinstance(heat, CollisionHeatingTally)

    def test_fixture_file_dispatch(self, tally_problem):
        assert isinstance(tally_problem.tallies[16], CollisionHeatingTally)
        assert isinstance(tally_problem.tallies[18], ChargeDepositionTally)


class TestGroupRoundTrip:
    """Mutating a Tally's groups through the public API must be reflected in
    mcnp_str(), not just in the in-memory Python state. These lock in the
    Tally._update_values / FlatGroup/PathGroup node-generation layer."""

    def test_unmodified_tally_round_trips_exactly(self, tally_problem):
        for number in (4, 14, 24, 34, 44, 54, 64, 74, 84, 94):
            tally = tally_problem.tallies[number]
            before = tally.mcnp_str()
            tally.full_parse()
            assert tally.mcnp_str() == before
            verify_export(tally)

    def test_add_cell_reflected_in_mcnp_str(self):
        t = CellFluxTally(Input(["f4:n 1 2 3"], BlockType.DATA), jit_parse=False)
        cell = montepy.Cell()
        cell.number = 99
        t.add_cell(cell)
        assert "99" in t.mcnp_str()
        assert "1" in t.mcnp_str() and "2" in t.mcnp_str() and "3" in t.mcnp_str()
        verify_export(t)

    def test_blank_tally_add_cell_writes_valid_card(self):
        t = CellFluxTally()
        t.number = 4
        cell = montepy.Cell()
        cell.number = 1
        t.add_cell(cell)
        text = t.mcnp_str()
        assert "1" in text
        # the unfixed bug wrote out only 'F 4 ', with no cell number at all
        assert text.strip() != "F 4"

    def test_add_group_reflected_in_mcnp_str(self):
        t = CellFluxTally(Input(["f4:n 1 2 3"], BlockType.DATA), jit_parse=False)
        first_cell, second_cell = montepy.Cell(), montepy.Cell()
        first_cell.number = 10
        second_cell.number = 11
        t.add_group(first_cell, second_cell)
        text = t.mcnp_str()
        assert "10" in text and "11" in text
        assert "(" in text and ")" in text
        verify_export(t)

    def test_renumbered_cell_reflected_in_mcnp_str(self):
        t = CellFluxTally(Input(["f4:n 1 2 3"], BlockType.DATA), jit_parse=False)
        cell = montepy.Cell()
        cell.number = 99
        t.add_cell(cell)
        cell.number = 199
        text = t.mcnp_str()
        assert "199" in text
        assert "99" not in text.replace("199", "")
        verify_export(t)

    @pytest.mark.parametrize(
        "collection, old, new, tally_number, expected",
        [
            ("cells", 3, 300, 4, "f4:n 1 2 300"),
            ("cells", 3, 300, 8, "f8:p 300"),
            ("surfaces", 1005, 1500, 2, "f2:p 1500"),
        ],
    )
    def test_renumber_reaches_still_jit_tally(
        self, tally_problem, collection, old, new, tally_number, expected
    ):
        # Regression test: a still-JIT tally writes its raw input lines, so
        # renumbering a cell/surface it references must force it to fully
        # parse first (via _parent_collections), or it writes the old number.
        t = tally_problem.tallies[tally_number]
        assert not t.fully_parsed
        getattr(tally_problem, collection)[old].number = new
        assert t.mcnp_str() == expected

    @pytest.mark.parametrize("jit_parse", [True, False])
    def test_renumber_follows_path_outer_levels(self, jit_parse):
        # Regression test: a path's outer levels and its U=N weren't linked,
        # so they kept the numbers they were read with after a renumber.
        problem = montepy.read_input(
            "tests/inputs/test_tally.imcnp", jit_parse=jit_parse
        )
        problem.cells[2].number = 22
        problem.cells[5].number = 55
        problem.universes[1].number = 11
        assert problem.tallies[104].mcnp_str() == "F104:n  ((u=11) < 22[0 0 0] < 55)"
        assert problem.tallies[114].mcnp_str() == "F114:n  (u=11 < 22[0 0 0] < 55)"
        group = problem.tallies[114].groups[0]
        assert group.levels[0].universe_spec is problem.universes[11]

    def test_renumber_universe_reaches_still_jit_tally(self, tally_problem):
        tally = tally_problem.tallies[114]
        assert not tally.fully_parsed
        tally_problem.universes[1].number = 11
        assert tally.mcnp_str() == "F114:n  (u=11 < 2[0 0 0] < 5)"

    def test_renumber_reaches_still_jit_tally_through_shortcut(self, tally_problem):
        # Regression test: "1 3i 5" scores cell 2 without "2" in its text, so
        # the text search didn't parse it before cell 2 was renumbered, and
        # it then couldn't find cell 2.
        tally = tally_problem.tallies[34]  # f34:n (1 3i 5) T
        assert not tally.fully_parsed
        tally_problem.cells[2].number = 20
        numbers = [c.number for c in tally.groups[0].cells_or_surfaces]
        assert numbers == [1, 20, 3, 4, 5]

    def test_cell_tallies_finds_tally_through_shortcut(self):
        jit = montepy.read_input("tests/inputs/test_tally.imcnp")
        full = montepy.read_input("tests/inputs/test_tally.imcnp", jit_parse=False)
        found = {t.number for t in jit.cells[2].tallies}
        assert found == {t.number for t in full.cells[2].tallies}
        assert {34, 44, 54} <= found

    def test_include_total_settable(self):
        t = CellFluxTally(Input(["f4:n 1 2 3"], BlockType.DATA), jit_parse=False)
        assert not t.include_total
        t.include_total = True
        assert t.include_total
        assert t.mcnp_str().strip().endswith("T")
        t.include_total = False
        assert not t.include_total
        assert not t.mcnp_str().strip().endswith("T")

    def test_include_total_parses_lazily(self):
        # include_total's backing attribute is set before parsing, so the
        # getter must still force a full parse rather than return it as is.
        t = CellFluxTally(Input(["f4:n 1 2 t"], BlockType.DATA))
        assert not t.fully_parsed
        assert t.include_total is True

    def test_include_total_rejects_non_bool(self):
        t = CellFluxTally(Input(["f4:n 1 2"], BlockType.DATA))
        with pytest.raises(TypeError):
            t.include_total = 1

    def test_untouched_lowercase_total_flag_round_trips_exactly(self):
        # Regression test: _update_values used to unconditionally rewrite
        # the total-bin flag as uppercase "T" on every write, silently
        # clobbering a parsed lowercase "t" even when include_total was
        # never touched.
        line = "f24:n (1 2) (3) t"
        t = CellFluxTally(Input([line], BlockType.DATA), jit_parse=False)
        assert t.include_total
        assert t.mcnp_str() == line

    def test_changed_include_total_writes_uppercase(self):
        # A genuine value change (not merely touching the setter) always
        # writes a fresh, normalized-uppercase node.
        t = CellFluxTally(Input(["f24:n (1 2) (3) t"], BlockType.DATA), jit_parse=False)
        t.include_total = False
        assert t.mcnp_str().strip() == "f24:n (1 2) (3)"
        t.include_total = True
        assert t.mcnp_str().strip().endswith(" T")

    @pytest.mark.parametrize(
        "line, expected",
        [
            ("f4:n 1 2", "f4:n 1 2 T"),
            ("f4:n (1 2)", "f4:n (1 2) T"),
            ("f4:n 1 3i 5", "f4:n 1 3i 5 T"),
            ("f4:n (1 < 2)", "f4:n (1 < 2) T"),
        ],
    )
    def test_added_total_flag_not_glued_to_last_bin(self, line, expected):
        # Regression test: with no padding after the last bin, setting
        # include_total wrote "f4:n 1 2T".
        t = CellFluxTally(Input([line], BlockType.DATA), jit_parse=False)
        t.include_total = True
        assert t.mcnp_str().strip() == expected
        assert Tally.from_input(t.mcnp_str()).include_total

    def test_removed_total_flag_keeps_trailing_comment(self):
        # Regression test: removing the "t" also dropped the comment after it.
        t = CellFluxTally(Input(["f4:n 1 2 t $ hi"], BlockType.DATA), jit_parse=False)
        t.include_total = False
        assert t.mcnp_str() == "f4:n 1 2   $ hi"
        assert not Tally.from_input(t.mcnp_str()).include_total
        t.include_total = True
        assert t.mcnp_str() == "f4:n 1 2 T $ hi"

    def test_added_total_flag_after_trailing_comment(self):
        # The padding added so "T" isn't glued to the last bin must not go
        # after a comment, which would put the "T" inside it.
        t = CellFluxTally(Input(["f4:n 1 2 $ c"], BlockType.DATA), jit_parse=False)
        t.include_total = True
        assert Tally.from_input(t.mcnp_str()).include_total

    @pytest.mark.parametrize("number", [1, 4])
    def test_link_to_problem_forwards_deepcopy(self, tally_problem, number):
        # Regression test: SurfaceTally/CellTally's link_to_problem
        # overrides accepted a deepcopy kwarg but never forwarded it to
        # super().link_to_problem(), silently dropping it. Every concrete
        # Tally eventually bottoms out at MCNP_Object.link_to_problem
        # regardless of how many CellTally/SurfaceTally levels sit between
        # them, so spying there catches all of them.
        import unittest.mock

        t = tally_problem.tallies[number]
        with unittest.mock.patch.object(
            montepy.mcnp_object.MCNP_Object, "link_to_problem", autospec=True
        ) as spy:
            t.link_to_problem(tally_problem, deepcopy=True)
        spy.assert_called_once_with(t, tally_problem, deepcopy=True)

    def test_renumbering_cell_in_shortcut_group(self, tally_problem):
        # Renumbering a cell inside a shortcut used to raise IllegalState;
        # the shortcut is now re-zipped around the new value.
        t = tally_problem.tallies[44]  # f44:n (1 3i 5) (7 8 9)
        t.full_parse()
        assert t.mcnp_str() == "f44:n (1 3i 5) (7 8 9)"
        tally_problem.cells[5].number = 50
        assert t.mcnp_str() == "f44:n (1 2i 4 50) (7 8 9)"

    def test_untouched_shortcut_group_still_round_trips(self, tally_problem):
        t = tally_problem.tallies[44]
        t.full_parse()
        assert t.mcnp_str() == "f44:n (1 3i 5) (7 8 9)"
        # Renumbering a cell that this tally doesn't reference leaves it alone.
        tally_problem.cells[99].number = 990
        assert t.mcnp_str() == "f44:n (1 3i 5) (7 8 9)"

    @pytest.mark.parametrize(
        "number, line",
        [
            (404, "f404:n 1 3i 5"),
            (424, "f424:n 1 2r"),
            (444, "f444:n (1 3i 5) (6 7)"),
            (464, "f464:n (1 2r 5)"),
        ],
    )
    def test_untouched_shortcut_round_trips(self, tally_problem, number, line):
        t = tally_problem.tallies[number]
        t.full_parse()
        assert t.mcnp_str() == line
        tally_problem.cells[8].number = 80
        assert t.mcnp_str() == line

    @pytest.mark.parametrize(
        "line",
        [
            # Re-zipping an unchanged run would absorb the 6 ("1 4i 6").
            "f4:n 1 3i 5 6",
            "f4:n (1 3i 5 6)",
            "f4:n 1 2r 3i 5",
        ],
    )
    def test_unchanged_run_keeps_its_text(self, line):
        assert Tally.from_input(line, jit_parse=False).mcnp_str() == line

    @pytest.mark.parametrize(
        "old, new, number, expected",
        [
            (3, 30, 404, "f404:n 1 2 30 4 5"),
            (3, 30, 444, "f444:n (1 2 30 4 5) (6 7)"),
            (5, 50, 404, "f404:n 1 2i 4 50"),
            (1, 100, 424, "f424:n 100 2r"),
            (1, 100, 464, "f464:n (100 2r 5)"),
            # Only the part of the shortcut that no longer fits changes.
            (5, 50, 464, "f464:n (1 2r 50)"),
        ],
    )
    def test_renumber_inside_shortcut(self, tally_problem, old, new, number, expected):
        t = tally_problem.tallies[number]
        tally_problem.cells[old].number = new
        assert t.mcnp_str() == expected

    @staticmethod
    def _levels(tally):
        """Each group's numbers; a path's as a list per level."""
        return [
            (
                [level.old_numbers for level in g.levels]
                if hasattr(g, "levels")
                else g.old_numbers
            )
            for g in tally.groups
        ]

    @pytest.mark.parametrize(
        "line, numbers",
        [
            ("f994:n 1 2m", [[1], [2]]),
            ("f994:n 2 2m 2m", [[2], [4], [8]]),
            ("f994:n (1 2m) 5", [[1, 2], [5]]),
            ("f994:n (1 2m < 5)", [[[1, 2], [5]]]),
            ("f994:n (5 < 1 2m)", [[[5], [1, 2]]]),
        ],
    )
    @pytest.mark.parametrize("jit_parse", [True, False])
    def test_multiply_shortcut(self, line, numbers, jit_parse):
        t = Tally.from_input(line, jit_parse=jit_parse)
        assert self._levels(t) == numbers
        assert t.mcnp_str() == line

    @pytest.mark.parametrize(
        "line, expected, numbers",
        [
            ("f994:n 1 2m", "f994:n 1 20m", [[1], [20]]),
            ("f994:n (1 2m) 5", "f994:n (1 20m) 5", [[1, 20], [5]]),
            ("f994:n (1 2m < 5)", "f994:n (1 20m < 5)", [[[1, 20], [5]]]),
            ("f994:n (5 < 1 2m)", "f994:n (5 < 1 20m)", [[[5], [1, 20]]]),
        ],
    )
    def test_renumber_cell_hidden_in_multiply(
        self, tally_problem, line, expected, numbers
    ):
        # Cell 2 is only in the text as the result of "2m".
        t = Tally.from_input(line, jit_parse=False)
        tally_problem.tallies.append(t)
        tally_problem.cells[2].number = 20
        assert t.mcnp_str() == expected
        assert self._levels(Tally.from_input(t.mcnp_str(), jit_parse=False)) == numbers

    @pytest.mark.parametrize(
        "line, numbers",
        [("f994:n 1 2m", [[10], [2]]), ("f994:n (5 < 1 2m)", [[[5], [10, 2]]])],
    )
    def test_renumber_multiply_start(self, tally_problem, line, numbers):
        t = Tally.from_input(line, jit_parse=False)
        tally_problem.tallies.append(t)
        tally_problem.cells[1].number = 10
        # 2 isn't a whole multiple of 10, so it can't stay a multiply: MCNP
        # needs integers for cell numbers, and "10 0.2m" isn't one.
        assert "m" not in t.mcnp_str().split(":", 1)[1]
        assert "." not in t.mcnp_str()
        assert self._levels(Tally.from_input(t.mcnp_str(), jit_parse=False)) == numbers

    def test_renumber_inside_shortcut_twice(self, tally_problem):
        t = tally_problem.tallies[444]
        tally_problem.cells[3].number = 30
        assert t.mcnp_str() == "f444:n (1 2 30 4 5) (6 7)"
        tally_problem.cells[30].number = 300
        assert t.mcnp_str() == "f444:n (1 2 300 4 5) (6 7)"

    def test_add_cell_after_top_level_shortcut_rezips(self, tally_problem):
        t = tally_problem.tallies[404]
        t.add_cell(tally_problem.cells[6])
        assert t.mcnp_str().rstrip() == "f404:n 1 4i 6"

    def test_add_cell_keeps_grouped_shortcut(self, tally_problem):
        t = tally_problem.tallies[444]
        t.add_cell(tally_problem.cells[8])
        assert t.mcnp_str().startswith("f444:n (1 3i 5) (6 7)")

    def test_remove_from_top_level_shortcut_rezips(self, tally_problem):
        t = tally_problem.tallies[404]
        t.full_parse()
        t.remove_group(t.groups[-1])
        assert t.mcnp_str() == "f404:n 1 2i 4"

    def test_remove_group_leaves_other_run_alone(self):
        t = Tally.from_input("f4:n 1 3i 5 6 (7 8)", jit_parse=False)
        t.remove_group(t.groups[-1])
        assert t.mcnp_str().rstrip() == "f4:n 1 3i 5 6"

    @pytest.mark.parametrize(
        "lattice, written",
        [
            ([0, 0, 0], "(1 < (2[0 0 0] 3))"),
            ([range(0, 2), 0, 0], "(1 < (2[0:1 0 0] 3))"),
        ],
    )
    def test_lattice_written_right_after_its_cell(self, lattice, written):
        # Regression test: a path built from scratch wrote "2 [0 0 0]3",
        # but MCNP requires the brackets to immediately follow the cell.
        tally = montepy.CellFluxTally(number=314)
        cells = [montepy.Cell(number=i) for i in (1, 2, 3)]
        pg = tally.add_path_group(cells[0])
        pg.inside(cells[1], cells[2], lattice=lattice)
        assert tally.mcnp_str().rstrip().endswith(written)
        reread = Tally.from_input(tally.mcnp_str())
        assert reread.groups[0].levels[1].lattice_indices[0].elements == (
            tuple(lattice),
        )

    def test_groups_from_scratch_are_spaced(self):
        # Regression test: the last entry of a union kept its trailing space,
        # "(3 4 )", and two unions were glued together, "(3 4 )(1 < 5 )".
        cells = {n: montepy.Cell(number=n) for n in (1, 2, 3, 4, 5)}
        tally = montepy.CellFluxTally(number=314)
        tally.add_group(cells[3], [cells[4], cells[2]])
        tally.add_path_group(cells[1], cells[3]).inside(cells[5])
        assert tally.mcnp_str().rstrip() == "F314 (3 (4 2)) ((1 3) < 5)"

    def test_lattice_after_shortcut_attaches_to_its_last_value(self):
        # Regression test: a lattice index right after a shortcut was dropped.
        t = Tally.from_input("f4:n (1 < 2 3i 6[0 0 0] < 7)", jit_parse=False)
        indices = t.groups[0].levels[1].lattice_indices
        assert [None if i is None else i.elements for i in indices] == [
            None,
            None,
            None,
            None,
            ((0, 0, 0),),
        ]

    def test_remove_cell_reflected_in_mcnp_str(self):
        t = CellFluxTally(Input(["f4:n 1 2 3"], BlockType.DATA), jit_parse=False)
        cell = montepy.Cell()
        cell.number = 99
        t.add_cell(cell)
        assert "99" in t.mcnp_str()
        t.remove_cell(cell)
        assert "99" not in t.mcnp_str()
        assert cell not in t.cells

    def test_remove_cell_removes_it_from_unions_too(self):
        # Review feedback (PR #1005): remove_cell used to only remove a
        # single-cell bin, leaving the cell in unions, so "cell in tally"
        # was still True afterwards.
        t = CellFluxTally(Input(["f4:n 1 2 3"], BlockType.DATA), jit_parse=False)
        cell = montepy.Cell()
        cell.number = 99
        other = montepy.Cell()
        other.number = 98
        t.add_cell(cell)
        t.add_group(cell, other)
        t.remove_cell(cell)
        assert cell not in t
        assert cell not in t.cells
        assert other in t.cells
        reread = Tally.from_input(t.mcnp_str())
        assert [(g.old_numbers, g.is_grouped) for g in reread.groups] == [
            ([1], False),
            ([2], False),
            ([3], False),
            ([98], True),
        ]

    def test_remove_cell_raises_if_not_in_tally(self):
        t = CellFluxTally(Input(["f4:n 1 2 3"], BlockType.DATA), jit_parse=False)
        cell = montepy.Cell()
        cell.number = 99
        with pytest.raises(ValueError):
            t.remove_cell(cell)

    def test_remove_group_reflected_in_mcnp_str(self):
        t = CellFluxTally(Input(["f4:n 1 2 3"], BlockType.DATA), jit_parse=False)
        first_cell, second_cell = montepy.Cell(), montepy.Cell()
        first_cell.number = 10
        second_cell.number = 11
        t.add_group(first_cell, second_cell)
        group = t.groups[-1]
        t.remove_group(group)
        text = t.mcnp_str()
        assert "10" not in text and "11" not in text
        assert first_cell not in t.cells and second_cell not in t.cells

    def test_remove_surface_reflected_in_mcnp_str(self, tally_problem):
        surface_tally = tally_problem.tallies[1]
        s = tally_problem.surfaces[1005]
        surface_tally.add_surface(s)
        assert "1005" in surface_tally.mcnp_str()
        surface_tally.remove_surface(s)
        assert "1005" not in surface_tally.mcnp_str()
        assert s not in surface_tally.surfaces

    def test_path_group_contains_only_innermost_level(self, tally_problem):
        # Locks in a deliberate design decision (documented on
        # PathGroup.__contains__): only the innermost/scored level is
        # considered "in" the group, not any outer containment level.
        t = tally_problem.tallies[194]  # F194:n (1 < 2 < 5)
        g = t.groups[0]
        assert isinstance(g, PathGroup)
        assert tally_problem.cells[1] in g
        assert tally_problem.cells[2] not in g
        assert tally_problem.cells[5] not in g

    def test_path_group_numbers_and_objects_cover_all_levels(self, tally_problem):
        group = tally_problem.tallies[194].groups[0]  # F194:n (1 < 2 < 5)
        cells = tally_problem.cells
        assert group.old_numbers == [1, 2, 5]
        assert group.inner_old_numbers == [1]
        assert group.cells_or_surfaces == [cells[1], cells[2], cells[5]]
        assert group.inner_cells_or_surfaces == [cells[1]]

    def test_remove_group_is_not_quadratic(self):
        # Regression test: remove_group's own cleanup loop used to
        # re-scan every remaining group once per still-linked cell (via
        # Tally.__contains__) -- an O(N*M) cost per call that, called once
        # per group as groups are removed one at a time, made bulk removal
        # super-quadratic overall. Confirmed empirically before the fix:
        # N=800 took ~10s; N=400 already took ~1.3s. After the fix, N=800
        # takes well under a tenth of a second (the remaining O(N^2) comes
        # entirely from NumberedObjectCollection.remove()'s own O(N)
        # linear-list removal, a separate, pre-existing, out-of-scope cost
        # -- this test isolates just the containment-check fix).
        import time

        t = CellFluxTally(Input(["f4:n 1"], BlockType.DATA), jit_parse=False)
        cells = []
        for i in range(2, 802):
            cell = montepy.Cell()
            cell.number = i
            cells.append(cell)
            t.add_cell(cell)
        groups = list(t.groups[1:])  # skip the original "f4:n 1" group
        start = time.perf_counter()
        for group in groups:
            t.remove_group(group)
        elapsed = time.perf_counter() - start
        assert (
            elapsed < 2.0
        ), f"remove_group took {elapsed:.2f}s for N=800 -- likely quadratic"
        assert len(t.groups) == 1
        assert len(t.cells) == 0


class TestReprAndEquality:
    """Smoke tests for __repr__ and __eq__-against-wrong-type on the small
    standalone value objects in tally.py. Coverage only counts a line as hit
    if it executes, and pytest only reprs on assertion *failure*, so these
    branches need explicit exercising."""

    def test_lattice_index(self):
        li = LatticeIndex([[1, range(2, 4)]])
        assert li.elements == ((1, range(2, 4)),)
        assert "LatticeIndex" in repr(li)

    @pytest.mark.parametrize(
        "lattice, elements",
        [
            ("[0 0 0]", ((0, 0, 0),)),
            ("[5]", ((5,),)),
            ("[-1:1 0:1 0]", ((range(-1, 2), range(0, 2), 0),)),
            ("[0 0 0, 0 1 0]", ((0, 0, 0), (0, 1, 0))),
            ("[0 0 0,0 1 0]", ((0, 0, 0), (0, 1, 0))),
            ("[0:1 0 0, 2 0:1 0]", ((range(0, 2), 0, 0), (2, range(0, 2), 0))),
        ],
    )
    def test_lattice_index_elements(self, lattice, elements):
        t = Tally.from_input(f"F4:n (1 < 2{lattice} < 3)")
        li = t.groups[0].levels[1].lattice_indices[0]
        assert li.elements == elements
        # Rebuilding from the data model must give back the same elements.
        assert LatticeIndex.parse_input_node(li.node).elements == elements

    @pytest.mark.parametrize("bad", [range(0, 4, 2), range(2, 2), range(3, 1)])
    def test_lattice_index_rejects_unwritable_range(self, bad):
        with pytest.raises(ValueError):
            LatticeIndex([[bad, 0, 0]])

    def test_lattice_index_node_writes_commas(self):
        li = LatticeIndex([[0, 0, 0], [range(0, 2), 1, 0]])
        assert li.node.format() == "[0 0 0, 0:1 1 0]"

    def test_tally_group_is_abstract(self):
        # Review feedback (PR #1005): TallyGroup's docstring called itself
        # "Abstract base for..." but didn't inherit ABC, unlike every other
        # "abstract base" class in the codebase.
        with pytest.raises(TypeError):
            TallyGroup()

    def test_particle_filter_eq(self):
        neutron = ParticleFilter([montepy.Particle.NEUTRON])
        assert neutron == ParticleFilter([montepy.Particle.NEUTRON])
        assert neutron != ParticleFilter([montepy.Particle.PHOTON])

    def test_particle_filter_eq_wrong_type_and_repr(self):
        obj = ParticleFilter([montepy.Particle.NEUTRON])
        assert obj != "not a filter"
        assert "ParticleFilter" in repr(obj)

    def test_spatial_filter_eq_wrong_type_and_repr(self):
        obj = SpatialFilter([FlatGroup([1], is_grouped=False)])
        assert obj != "not a filter"
        assert "SpatialFilter" in repr(obj)

    def test_flat_group_properties_and_repr(self):
        fg = FlatGroup([1, 2], is_grouped=True, universe_spec=3)
        assert fg.old_numbers == [1, 2]
        assert fg.is_grouped is True
        assert fg.universe_spec == 3
        assert "FlatGroup" in repr(fg)

    def test_flat_group_cells_and_surfaces_typed_accessors(self):
        # Unresolved (raw numbers): neither typed accessor applies yet.
        unresolved = FlatGroup([1, 2], is_grouped=False)
        assert unresolved.cells is None
        assert unresolved.surfaces is None

        # Resolved to Cell objects: .cells returns them, .surfaces is None.
        first_cell, second_cell = montepy.Cell(), montepy.Cell()
        first_cell.number, second_cell.number = 1, 2
        cell_group = FlatGroup([first_cell, second_cell], is_grouped=False)
        assert list(cell_group.cells) == [first_cell, second_cell]
        assert cell_group.surfaces is None

        # Resolved to Surface objects: the reverse.
        s = montepy.SphereAtOrigin(number=1000)
        surface_group = FlatGroup([s], is_grouped=False)
        assert list(surface_group.surfaces) == [s]
        assert surface_group.cells is None

    def test_path_group_levels_and_repr(self):
        pg = PathGroup([FlatGroup([1], is_grouped=False)])
        assert len(pg.levels) == 1
        assert "PathGroup" in repr(pg)

    def test_path_group_old_numbers_and_cells_or_surfaces_empty_levels(self):
        pg = PathGroup([])
        assert pg.old_numbers == []
        assert pg.cells_or_surfaces == []
        assert pg.inner_old_numbers == []
        assert pg.inner_cells_or_surfaces == []

    def test_path_group_empty_levels_contains(self):
        assert 1 not in PathGroup([])

    def test_tally_parent_collections(self):
        from montepy.data_inputs.tally import Tally

        assert Tally._parent_collections() == ()


class TestRemoveScored:
    """remove_cell/remove_surface remove an item from everywhere it is scored,
    so that afterwards it is not ``in`` the tally (review feedback, PR #1005)."""

    @staticmethod
    def _remove(line, number):
        t = Tally.from_input(line, jit_parse=False)
        t.remove_cell(montepy.Cell(number=number))
        return t

    @pytest.mark.parametrize(
        "line, number, expected",
        [
            ("f4:n (1 2 3)", 2, "f4:n (1 3)"),
            ("f4:n (1 3i 5) 6", 5, "f4:n (1 2i 4) 6"),
            ("f4:n (1 2 3) 4", 3, "f4:n (1 2) 4"),
            # A union keeps its parens with one member left.
            ("f4:n (1 2)", 1, "f4:n (2)"),
            ("f4:n 3 (3 4)", 3, "f4:n (4)"),
            ("f4:n ((1 2) < 5)", 1, "f4:n ((2) < 5)"),
            # A bin or path left with nothing to score is removed.
            ("f4:n (4 < 5) 6", 4, "f4:n 6"),
            ("f4:n ((1 2) < 5) 6", 1, "f4:n ((2) < 5) 6"),
        ],
    )
    def test_removed_from_where_it_is_scored(self, line, number, expected):
        t = self._remove(line, number)
        assert montepy.Cell(number=number) not in t
        assert t.mcnp_str().strip() == expected

    def test_removed_from_shortcut_in_union(self):
        t = self._remove("f4:n (1 3i 5)", 3)
        reread = Tally.from_input(t.mcnp_str())
        assert reread.groups[0].old_numbers == [1, 2, 4, 5]
        assert reread.groups[0].is_grouped

    def test_last_union_member_removes_the_union(self):
        t = self._remove("f4:n (2) 6", 2)
        assert [g.old_numbers for g in t.groups] == [[6]]

    def test_only_in_path_raises(self):
        t = Tally.from_input("f4:n (2 < 5)", jit_parse=False)
        with pytest.raises(montepy.exceptions.OnlyInPathError):
            t.remove_cell(montepy.Cell(number=5))
        assert t.mcnp_str() == "f4:n (2 < 5)"

    def test_only_in_path_is_a_value_error(self):
        assert issubclass(montepy.exceptions.OnlyInPathError, ValueError)

    def test_also_in_path_warns(self):
        t = Tally.from_input("f4:n 3 (1 < 3)", jit_parse=False)
        with pytest.warns(montepy.exceptions.PathContainmentWarning):
            t.remove_cell(montepy.Cell(number=3))
        assert t.mcnp_str().strip() == "f4:n (1 < 3)"

    def test_not_in_tally_raises_value_error(self):
        t = Tally.from_input("f4:n 1 2", jit_parse=False)
        with pytest.raises(ValueError) as e:
            t.remove_cell(montepy.Cell(number=9))
        assert not isinstance(e.value, montepy.exceptions.OnlyInPathError)

    def test_linked_cell_removed_from_union(self, tally_problem):
        t = tally_problem.tallies[24]
        cell = tally_problem.cells[1]
        assert cell in t
        t.remove_cell(cell)
        assert cell not in t
        assert cell not in t.cells

    def test_remove_surface_from_union_and_path(self):
        t = Tally.from_input("f2:n (1 2) ((1 3) < 5)", jit_parse=False)
        surface = montepy.surfaces.surface_builder.parse_surface("1 so 1")
        t.remove_surface(surface)
        assert t.mcnp_str().strip() == "f2:n (2) ((3) < 5)"
        with pytest.raises(montepy.exceptions.OnlyInPathError):
            t.remove_surface(montepy.surfaces.surface_builder.parse_surface("5 so 1"))

    @pytest.mark.parametrize("tally_cls", [CellFluxTally, SurfaceCurrentTally])
    def test_add_path_group_updates_scored_collection(self, tally_cls):
        # Regression test: add_path_group didn't add its innermost items to
        # cells/surfaces until link_to_problem rebuilt them, so an item
        # could be "in" the tally but not in tally.cells.
        if tally_cls is CellFluxTally:
            items = [montepy.Cell(number=n) for n in (1, 2)]
        else:
            items = [
                montepy.surfaces.surface_builder.parse_surface(f"{n} so 1")
                for n in (1, 2)
            ]
        t = tally_cls()
        pg = t.add_path_group(items[0])
        pg.inside(items[1])
        scored = t.cells if tally_cls is CellFluxTally else t.surfaces
        assert items[0] in t
        assert items[0] in scored
        # The containment level isn't scored.
        assert items[1] not in scored
        t.remove_group(pg)
        assert items[0] not in scored

    def test_remove_group_keeps_items_other_groups_score(self):
        cells = [montepy.Cell(number=n) for n in (1, 2, 3)]
        t = CellFluxTally()
        t.add_group(*cells[:2])
        t.add_path_group(cells[1], cells[2])
        t.remove_group(t.groups[0])
        assert cells[0] not in t.cells
        assert cells[1] in t.cells
        assert cells[2] in t.cells

    @pytest.mark.parametrize(
        "line, removed, expected",
        [
            ("f24:n (1 3i 5) (6   7) $ c3", [6, 7], "f24:n (1 3i 5) $ c3"),
            ("f24:n (1 2) 8 9 $ c3", [8, 9], "f24:n (1 2) $ c3"),
            ("f24:n 1 2 (6 7) $ c3", [6, 7], "f24:n 1 2 $ c3"),
            ("f24:n (1 2) (6 7) T $ c3", [6, 7], "f24:n (1 2) T $ c3"),
        ],
    )
    def test_removing_last_bin_keeps_trailing_comment(self, line, removed, expected):
        t = Tally.from_input(line, jit_parse=False)
        for number in removed:
            t.remove_cell(montepy.Cell(number=number))
        assert t.mcnp_str().strip() == expected

    def test_removing_last_group_keeps_trailing_comment(self):
        t = Tally.from_input("f24:n (1 3i 5) (6   7) $ c3", jit_parse=False)
        t.remove_group(t.groups[1])
        assert t.mcnp_str().strip() == "f24:n (1 3i 5) $ c3"
        reread = Tally.from_input(t.mcnp_str())
        assert reread.groups[0].old_numbers == [1, 2, 3, 4, 5]

    @pytest.mark.parametrize(
        "line, expected",
        [
            ("f24:n 1 2", "f24:n 1 2 (6 7) 8"),
            ("f24:n 1 1r", "f24:n 1 1r (6 7) 8"),
            ("f24:n (1 2)", "f24:n (1 2) (6 7) 8"),
            ("f24:n 1 2 $ c3", "f24:n 1 2 (6 7) 8 $ c3"),
            ("f24:n (1 2) $ c3", "f24:n (1 2) (6 7) 8 $ c3"),
        ],
    )
    def test_bins_added_after_parsed_last_bin(self, line, expected):
        # Regression test: the parsed last bin has no padding after it, so a
        # bin added after it was glued on ("2(6 7)"), and a comment after it
        # was kept there too, hiding the new bins in the comment.
        t = Tally.from_input(line, jit_parse=False)
        t.add_group(montepy.Cell(number=6), montepy.Cell(number=7))
        t.add_cell(montepy.Cell(number=8))
        assert t.mcnp_str() == expected
        reread = Tally.from_input(t.mcnp_str())
        assert [g.old_numbers for g in reread.groups][-2:] == [[6, 7], [8]]


class TestStarModifier:
    """The ``*`` tally modifier (review feedback, PR #1005). Where it changes
    the quantity tallied (``*F1``, ``*F2``, ``*F4``, ``*F8``) it is its own
    class; for ``*F6``/``*F7`` it only changes the units, set by
    ``tally_units``."""

    @pytest.mark.parametrize(
        "line, cls, tally_type, units",
        [
            (
                "*f1:n 1",
                montepy.SurfaceEnergyCurrentTally,
                TallyType.ENERGY_CURRENT,
                "MEV",
            ),
            (
                "*f2:n 1",
                montepy.SurfaceEnergyFluxTally,
                TallyType.SURFACE_ENERGY_FLUX,
                "MEV_PER_CM2",
            ),
            (
                "*f4:n 1",
                montepy.CellEnergyFluxTally,
                TallyType.CELL_ENERGY_FLUX,
                "MEV_PER_CM2",
            ),
            (
                "*f6:n 1",
                montepy.EnergyDepositionTally,
                TallyType.ENERGY_DEPOSITION_JERKS,
                "JERKS_PER_G",
            ),
            (
                "*f7:n 1",
                montepy.FissionEnergyDepositionTally,
                TallyType.FISSION_ENERGY_DEPOSITION_JERKS,
                "JERKS_PER_G",
            ),
            (
                "*f8:p 1",
                montepy.DetectorEnergyDepositionTally,
                TallyType.DETECTOR_ENERGY_DEPOSITION,
                "MEV",
            ),
            (
                "f6:n 1",
                montepy.EnergyDepositionTally,
                TallyType.ENERGY_DEPOSITION,
                "MEV_PER_G",
            ),
            (
                "f8:p 1",
                montepy.EnergyDetectorPulseTally,
                TallyType.ENERGY_DETECTOR_PULSE,
                "PULSES",
            ),
        ],
    )
    def test_dispatch(self, line, cls, tally_type, units):
        t = Tally.from_input(line)
        assert type(t) is cls
        assert t.tally_type is tally_type
        assert t.tally_units is montepy.TallyUnits[units]
        assert t.mcnp_str() == line

    def test_every_tally_type_has_a_class_and_units(self):
        from montepy.data_inputs.tally import _TALLY_TYPE_MAP

        for tally_type in TallyType:
            cls = _TALLY_TYPE_MAP[tally_type]
            assert tally_type in (cls._TALLY_TYPE, *cls._OTHER_TALLY_TYPES)
            assert isinstance(tally_type.units, montepy.TallyUnits)

    @pytest.mark.parametrize("line", ["f6:n 1", "f7:n 1"])
    def test_set_units_switches_star(self, line):
        t = Tally.from_input(line)
        t.tally_units = montepy.TallyUnits.JERKS_PER_G
        assert t.mcnp_str() == "*" + line
        assert (
            Tally.from_input(t.mcnp_str()).tally_units is montepy.TallyUnits.JERKS_PER_G
        )
        t.tally_units = montepy.TallyUnits.MEV_PER_G
        assert t.mcnp_str() == line

    def test_set_units_from_scratch(self):
        t = montepy.EnergyDepositionTally(number=16)
        t.tally_units = montepy.TallyUnits.JERKS_PER_G
        t.add_cell(montepy.Cell(number=1))
        assert t.mcnp_str().startswith("*F16 1")

    @pytest.mark.parametrize(
        "line, units",
        [("f4:n 1", "MEV_PER_CM2"), ("f6:n 1", "MEV"), ("*f8:p 1", "PULSES")],
    )
    def test_set_units_rejects_other_quantities(self, line, units):
        t = Tally.from_input(line)
        with pytest.raises(ValueError):
            t.tally_units = montepy.TallyUnits[units]

    def test_star_with_plus_is_invalid(self):
        with pytest.raises(montepy.exceptions.MalformedInputError):
            Tally.from_input("*+f8:e 1")

    def test_wrong_modifier_for_class_is_invalid(self):
        with pytest.raises(montepy.exceptions.MalformedInputError):
            montepy.CellFluxTally(Input(["*f4:n 1"], BlockType.DATA), jit_parse=False)

    def test_clone_as_uses_target_default_units(self):
        t = Tally.from_input("*f6:n 1")
        new = t.clone_as(montepy.FissionEnergyDepositionTally)
        assert new.tally_units is montepy.TallyUnits.MEV_PER_G
        assert new.mcnp_str().startswith("f7:n")

    @pytest.mark.parametrize(
        "line, new_type, expected",
        [
            # Another class, by type
            ("f4:n 1", "ENERGY_DEPOSITION_JERKS", "*f6:n 1"),
            ("f4:n 1", "FISSION_ENERGY_DEPOSITION_JERKS", "*f7:n 1"),
            # The same class, by type
            ("f6:n 1", "ENERGY_DEPOSITION_JERKS", "*f16:n 1"),
            ("*f6:n 1", "ENERGY_DEPOSITION", "f16:n 1"),
            # A class gives its default type, even for the same class
            ("*f6:n 1", montepy.EnergyDepositionTally, "f16:n 1"),
        ],
    )
    def test_clone_as_keeps_requested_type(self, line, new_type, expected):
        t = Tally.from_input(line)
        if isinstance(new_type, str):
            new_type = TallyType[new_type]
        new = t.clone_as(new_type)
        expected_type = (
            new_type if isinstance(new_type, TallyType) else new_type._TALLY_TYPE
        )
        assert new.tally_type is expected_type
        assert new.tally_units is expected_type.units
        assert new.mcnp_str() == expected

    @pytest.mark.parametrize(
        "line, target",
        [("+f6:n 1", "EnergyDepositionTally"), ("*f6:n 1", "CellFluxTally")],
    )
    def test_removed_modifier_leaves_no_space(self, line, target):
        # Regression test: removing a modifier padded the classifier to the
        # modifier's old width, writing " f16:n 1".
        t = Tally.from_input(line)
        new = t.clone_as(getattr(montepy.data_inputs.tally, target))
        assert new.mcnp_str()[0] == "f"


class TestNestedUnions:
    """A union nested in a union or a path level, e.g. ``(1 (2 3) < 5)``
    (review feedback, PR #1005). These used to be silently dropped from the
    object model."""

    @staticmethod
    def _tally(line):
        return Tally.from_input(line, jit_parse=False)

    @pytest.mark.parametrize(
        "line, numbers",
        [
            ("f4:n (1 (2 3))", [1, 2, 3]),
            ("f4:n ((1 2) (3 4))", [1, 2, 3, 4]),
            ("f4:n (1 (2 (3 4)))", [1, 2, 3, 4]),
        ],
    )
    def test_nested_in_union(self, line, numbers):
        t = self._tally(line)
        group = t.groups[0]
        assert group.is_grouped
        assert group.old_numbers == numbers
        assert all(montepy.Cell(number=n) in t for n in numbers)
        assert t.mcnp_str() == line

    def test_nested_members(self):
        group = self._tally("f4:n (1 (2 3))").groups[0]
        first, nested = group.members
        assert first == 1
        assert isinstance(nested, FlatGroup)
        assert nested.is_grouped
        assert nested.old_numbers == [2, 3]

    def test_nested_in_path_level(self):
        t = self._tally("f4:n (1 (2 3) < 5)")
        inner = t.groups[0].levels[0]
        assert not inner.is_grouped
        assert inner.old_numbers == [1, 2, 3]
        assert montepy.Cell(number=2) in t
        assert montepy.Cell(number=5) not in t
        assert t.mcnp_str() == "f4:n (1 (2 3) < 5)"

    def test_nested_lattice_indices_parallel_old_numbers(self):
        level = self._tally("f4:n (1 < (2[0 0 0] 3) 4 < 5)").groups[0].levels[1]
        assert level.old_numbers == [2, 3, 4]
        assert [i and i.elements for i in level.lattice_indices] == [
            ((0, 0, 0),),
            None,
            None,
        ]

    def test_nested_linked_and_renumbered(self, tally_problem):
        t = Tally.from_input("f44:n (1 (2 3))", jit_parse=False)
        t.link_to_problem(tally_problem)
        assert tally_problem.cells[2] in t.cells
        tally_problem.cells[2].number = 22
        assert t.mcnp_str() == "f44:n (1 (22 3))"

    @pytest.mark.parametrize(
        "line, numbers, expected",
        [
            ("f4:n (1 (2 3))", [2], "f4:n (1 (3))"),
            ("f4:n (1 (2 3))", [2, 3], "f4:n (1)"),
            ("f4:n ((2 3) 1)", [2, 3], "f4:n (1)"),
            ("f4:n (1 (2 3) < 5)", [3], "f4:n (1 (2) < 5)"),
            ("f4:n (1 (2 3) < 5) 6", [1, 2, 3], "f4:n 6"),
            ("f4:n (1 (3) 4)", [4], "f4:n (1 (3))"),
        ],
    )
    def test_remove_from_nested(self, line, numbers, expected):
        t = self._tally(line)
        for n in numbers:
            t.remove_cell(montepy.Cell(number=n))
        assert t.mcnp_str().strip() == expected
        assert Tally.from_input(t.mcnp_str()).mcnp_str() == t.mcnp_str()

    def test_path_nested_in_group_unsupported(self):
        with pytest.raises(montepy.exceptions.UnsupportedFeature):
            self._tally("f4:n ((1 < 2) 3)").groups

    @staticmethod
    def _cells(*numbers):
        return [montepy.Cell(number=n) for n in numbers]

    def test_add_group_with_nested_union(self):
        c1, c2, c3, c4, c5 = self._cells(1, 2, 3, 4, 5)
        t = CellFluxTally()
        t.add_group(c1, [c2, c3], (c4, [c5]))
        group = t.groups[0]
        assert group.old_numbers == [1, 2, 3, 4, 5]
        assert isinstance(group.members[1], FlatGroup)
        assert list(t.cells.numbers) == [1, 2, 3, 4, 5]
        assert all(c in t for c in (c1, c2, c3, c4, c5))
        reread = Tally.from_input(t.mcnp_str())
        nested = reread.groups[0].members
        assert nested[0] == 1
        assert nested[1].old_numbers == [2, 3]
        assert nested[2].old_numbers == [4, 5]
        assert nested[2].members[1].old_numbers == [5]

    def test_add_group_nested_union_is_not_glued(self):
        c1, c2, c3 = self._cells(1, 2, 3)
        t = CellFluxTally()
        t.add_group([c1, c2], c3)
        assert ") 3" in t.mcnp_str()

    def test_add_group_nested_surfaces(self):
        surfaces = [
            montepy.surfaces.surface_builder.parse_surface(f"{n} so 1")
            for n in (1, 2, 3)
        ]
        t = montepy.SurfaceFluxTally()
        t.add_group(surfaces[0], [surfaces[1], surfaces[2]])
        assert list(t.surfaces.numbers) == [1, 2, 3]
        reread = Tally.from_input(t.mcnp_str())
        assert reread.groups[0].members[1].old_numbers == [2, 3]

    def test_remove_from_built_nested_union(self):
        c1, c2, c3 = self._cells(1, 2, 3)
        t = CellFluxTally()
        t.add_group(c1, [c2, c3])
        t.remove_cell(c2)
        t.remove_cell(c3)
        assert c2 not in t.cells and c3 not in t.cells
        assert Tally.from_input(t.mcnp_str()).groups[0].members == [1]

    @pytest.mark.parametrize("members", [[], [[]], ["a"], [1], [["a"]]])
    def test_add_group_rejects_bad_members(self, members):
        t = CellFluxTally()
        with pytest.raises((TypeError, ValueError)):
            t.add_group(*members)
        assert t.groups == []

    def test_add_group_rejects_wrong_kind(self):
        t = montepy.SurfaceFluxTally()
        with pytest.raises(TypeError):
            t.add_group(*self._cells(1))


class TestInsideParsedPath:
    """PathGroup.inside on a path read from an input. It used to add the level
    to the object, but not to the written text."""

    @pytest.mark.parametrize(
        "line, numbers, lattice, expected_levels",
        [
            ("f4:n (1 < 2)", [9], None, [[1], [2], [9]]),
            ("f4:n (1<2)", [9], None, [[1], [2], [9]]),
            ("f4:n (1 < 2) 3", [9, 8], None, [[1], [2], [9, 8]]),
            ("f4:n ((1 2) < (3 4))", [9], [0, 0, 0], [[1, 2], [3, 4], [9]]),
            ("f4:n (1 < 2[0 0 0])", [9], None, [[1], [2], [9]]),
            ("f4:n (1 < u=2)", [9], None, [[1], [], [9]]),
        ],
    )
    def test_inside_is_written(self, line, numbers, lattice, expected_levels):
        t = Tally.from_input(line, jit_parse=False)
        t.groups[0].inside(*[montepy.Cell(number=n) for n in numbers], lattice=lattice)
        reread = Tally.from_input(t.mcnp_str())
        assert [
            level.old_numbers for level in reread.groups[0].levels
        ] == expected_levels
        if lattice is not None:
            index = reread.groups[0].levels[-1].lattice_indices[0]
            assert index.elements == (tuple(lattice),)
        # The rest of the input is unchanged.
        assert t.mcnp_str().startswith(line.split(")")[0])

    def test_inside_on_path_then_remove(self):
        t = Tally.from_input("f4:n (1 < 2)", jit_parse=False)
        t.groups[0].inside(montepy.Cell(number=9))
        t.remove_cell(montepy.Cell(number=1))
        assert t.groups == []


class TestScored:
    """TallyGroup.scored is what a group tallies, for flat and path groups alike."""

    def test_flat_group_scores_itself(self):
        problem = montepy.read_input("tests/inputs/test.imcnp")
        tally = montepy.CellFluxTally("f44:n 1 (2 3)")
        problem.tallies.append(tally)
        for group in tally.groups:
            assert group.scored is group

    def test_path_group_scores_innermost_level(self):
        problem = montepy.read_input("tests/inputs/test.imcnp")
        tally = montepy.CellFluxTally("f44:n (1 2 < 3)")
        problem.tallies.append(tally)
        (path,) = tally.groups
        assert path.scored is path.levels[0]
        assert list(path.scored.cells) == [problem.cells[1], problem.cells[2]]

    def test_same_loop_for_every_group(self):
        problem = montepy.read_input("tests/inputs/test.imcnp")
        tally = montepy.CellFluxTally("f44:n 1 (2 3) ((1 2) < 3)")
        problem.tallies.append(tally)
        result = [
            ([c.number for c in group.scored.cells], group.scored.is_grouped)
            for group in tally.groups
        ]
        assert result == [([1], False), ([2, 3], True), ([1, 2], True)]


class TestCardEnd:
    """Regression tests: a tally input MontePy rewrote ended with a space."""

    @pytest.fixture
    def problem(self):
        return montepy.read_input("tests/inputs/test.imcnp")

    def test_built_cells(self, problem):
        tally = montepy.CellFluxTally(number=14)
        tally.add_cell(problem.cells[1], problem.cells[2])
        assert tally.mcnp_str() == "F14 1 2"

    def test_built_group_then_cell(self, problem):
        # The space dropped from the text is still in the nodes, so a cell
        # added after the group isn't glued to it.
        tally = montepy.CellFluxTally(number=14)
        tally.add_group(problem.cells[1], problem.cells[2])
        assert tally.mcnp_str() == "F14 (1 2)"
        tally.add_cell(problem.cells[3])
        assert tally.mcnp_str() == "F14 (1 2) 3"

    def test_built_path(self, problem):
        tally = montepy.CellFluxTally(number=14)
        tally.add_path_group(problem.cells[1]).inside(problem.cells[2])
        assert tally.mcnp_str() == "F14 (1 < 2)"

    def test_set_and_unset_total(self, problem):
        tally = montepy.CellFluxTally(number=14)
        tally.add_cell(problem.cells[1], problem.cells[2])
        tally.include_total = True
        assert tally.mcnp_str() == "F14 1 2 T"
        tally.include_total = False
        assert tally.mcnp_str() == "F14 1 2"

    def test_parsed_total_removed(self):
        tally = montepy.CellFluxTally("f14:n 1 2 T")
        tally.include_total = False
        assert tally.mcnp_str() == "f14:n 1 2"

    def test_parsed_cell_added(self, problem):
        tally = montepy.CellFluxTally("f14:n 1 2")
        tally.add_cell(problem.cells[3])
        assert tally.mcnp_str() == "f14:n 1 2 3"

    def test_parsed_trailing_space_kept(self):
        # Fully parsed, so it isn't just written from its input lines.
        tally = montepy.CellFluxTally("f14:n 1 2   ", jit_parse=False)
        assert tally.mcnp_str() == "f14:n 1 2   "

    def test_round_trip(self, problem):
        tally = montepy.CellFluxTally(number=14)
        tally.add_group(problem.cells[1], problem.cells[2])
        tally.add_cell(problem.cells[3])
        tally.include_total = True
        new = montepy.CellFluxTally(tally.mcnp_str())
        problem.tallies.append(new)
        assert [g.old_numbers for g in new.groups] == [[1, 2], [3]]
        assert new.include_total


class TestDeferredLinks:
    """A tally's U=N is only looked up when its groups are needed, and clones keep links."""

    @staticmethod
    def problem():
        cells = [f"{n} 0 -{n} imp:n=1" for n in range(1, 21)]
        cells += ["21 0 -21 imp:n=1 u=3", "22 0 -22 imp:n=1 u=3"]
        surfaces = "".join(f"{n} SO {n}\n" for n in range(1, 23))
        text = (
            "title\n"
            + "\n".join(cells)
            + f"\n\n{surfaces}\nmode n\n"
            + "f4:n 1 (u=3 < 2 < 4)\nf14:n 1 2 3\n"
        )
        return montepy.read_input(io.StringIO(text))

    @staticmethod
    def parsed_cells(problem):
        return sorted(c.number for c in problem._cells._objects if c.fully_parsed)

    def test_parsing_tally_does_not_find_universe(self):
        # Regression test: linking a tally when it was parsed looked up its
        # U=3, which searches the cells for the ones in universe 3.
        problem = self.problem()
        tally = problem.tallies[4]
        assert problem.cells[1] in tally
        assert tally.fully_parsed
        assert problem._universes.get(3) is None
        assert 21 not in self.parsed_cells(problem)
        universe = tally.groups[1].levels[0].universe_spec
        assert universe is problem.universes[3]
        assert sorted(c.number for c in universe.cells) == [21, 22]

    def test_found_universe_linked_when_parsed(self):
        problem = self.problem()
        universe = problem.universes[3]
        tally = problem.tallies[4]
        assert problem.cells[1] in tally
        assert not tally._universes_unlinked
        assert tally._groups[1].levels[0].universe_spec is universe

    @pytest.mark.parametrize("access", ["contains", "include_total"])
    def test_renumber_universe_after_tally_parsed(self, access):
        problem = self.problem()
        tally = problem.tallies[4]
        if access == "contains":
            assert problem.cells[1] in tally
        else:
            assert not tally.include_total
        assert tally._universes_unlinked
        problem.universes[3].number = 33
        assert tally.mcnp_str() == "f4:n 1 (u=33 < 2 < 4)"

    def test_renumber_universe_reaches_unparsed_tally(self):
        problem = self.problem()
        tally = problem.tallies[4]
        assert not tally.fully_parsed
        problem.universes[3].number = 33
        assert tally.mcnp_str() == "f4:n 1 (u=33 < 2 < 4)"

    @pytest.mark.parametrize("access", ["cells", "groups", "filters", "mcnp_str"])
    def test_universe_linked_on_access(self, access):
        problem = self.problem()
        tally = problem.tallies[4]
        assert problem.cells[1] in tally
        getattr(tally, access)
        if access == "mcnp_str":
            tally.mcnp_str()
        assert not tally._universes_unlinked
        assert tally._groups[1].levels[0].universe_spec is problem.universes[3]

    def test_link_without_finding_universe(self):
        problem = self.problem()
        group = FlatGroup([2], is_grouped=True, universe_spec=3)
        tally = problem.tallies[14]
        assert group._link(problem, is_cell=True, tally=tally, find_universe=False)
        assert group.universe_spec == 3
        assert group.members == [problem.cells[2]]
        assert not group._link(problem, is_cell=True, tally=tally)
        assert group.universe_spec is problem.universes[3]

    def test_link_missing_universe_raises(self):
        problem = self.problem()
        group = FlatGroup([2], is_grouped=True, universe_spec=99)
        with pytest.raises(montepy.exceptions.BrokenObjectLinkError):
            group._link(problem, is_cell=True, tally=problem.tallies[14])

    @pytest.mark.parametrize("method", ["clone", "clone_as"])
    def test_clone_keeps_live_cells(self, method):
        # Regression test: clone deep copied the cells it scores, so after a
        # scored cell was renumbered the clone still wrote the old number.
        problem = self.problem()
        tally = problem.tallies[4]
        if method == "clone":
            new = tally.clone()
        else:
            new = tally.clone_as(EnergyDepositionTally)
        for cell in new.cells:
            assert cell is problem.cells[cell.number]
        path = new.groups[1]
        assert path.levels[1].members[0] is problem.cells[2]
        assert path.levels[2].members[0] is problem.cells[4]
        assert path.levels[0].universe_spec is problem.universes[3]
        problem.cells[1].number = 100
        problem.cells[4].number = 400
        problem.universes[3].number = 33
        for t in (tally, new):
            assert t.mcnp_str().split(None, 1)[1] == "100 (u=33 < 2 < 400)"

    def test_clone_keeps_cells_of_nested_union(self):
        cells = [montepy.Cell(number=n) for n in (1, 2, 3)]
        tally = CellFluxTally()
        tally.add_group(cells[0], [cells[1], cells[2]])
        new = tally.clone()
        assert new.groups[0].members[1].members == cells[1:]
        assert all(a is b for a, b in zip(new.groups[0].members[1].members, cells[1:]))

    def test_clone_of_unlinked_tally_takes_its_cells_again(self):
        # Regression test: cloning a tally that wasn't in a problem deep copied
        # the cells it scored, so adding one of those cells to the clone again
        # raised NumberConflictError.
        problem = self.problem()
        tally = CellFluxTally()
        tally.add_cell(problem.cells[1], problem.cells[2])
        new = tally.clone()
        assert all(cell is problem.cells[cell.number] for cell in new.cells)
        new.add_cell(problem.cells[1])
        new.add_group(problem.cells[1], problem.cells[2])
        assert new.mcnp_str() == "F14 1 2 1 (1 2)"
