# Copyright 2026, Battelle Energy Alliance, LLC All Rights Reserved.
"""Tests of the grammar in :mod:`montepy.input_parser.tally_parser`."""

import pytest

from montepy.data_inputs.data_parser import parse_data
from montepy.input_parser.block_type import BlockType
from montepy.input_parser.mcnp_input import Input
from montepy.input_parser.tally_parser import TallyMultiplierParser, TallyParser
from montepy.input_parser.tokens import TallyLexer


def _parse(parser_class, line):
    input = Input([line], BlockType.DATA)
    return parser_class().parse(input.tokenize(lexer_class=TallyLexer), input)


class TestEndFlag:
    @pytest.mark.parametrize(
        "parser_class, line, total, cumulative",
        [
            (TallyParser, "f4:n 1 2 T", "T", None),
            (TallyParser, "f4:n (1 2) t $ total", "t", None),
            (TallyMultiplierParser, "fm4 (1 1 102) T", "T", None),
            (TallyMultiplierParser, "fm4 (1 1 102) C", None, "C"),
            (TallyMultiplierParser, "fm4 (1 1 102) c", None, "c"),
            # FMn ... [T] [C] (6.3.1 5.9.7): both may be given.
            (TallyMultiplierParser, "fm4 (1 1 102) T C", "T", "C"),
            (TallyMultiplierParser, "fm4 (1 1 102) t c $ both", "t", "c"),
            (TallyMultiplierParser, "fm4 (1 1 102) T\n     C", "T", "C"),
        ],
    )
    def test_valid_flag(_, parser_class, line, total, cumulative):
        tree = _parse(parser_class, line)
        assert tree["data"]["end"].value == total
        if parser_class is TallyMultiplierParser:
            assert tree["data"]["cumulative"].value == cumulative
        assert tree.format() == line

    @pytest.mark.parametrize(
        "parser_class, line",
        [
            # Any particle letter or word used to be taken as the flag, and
            # then read as no flag at all.
            (TallyParser, "f4:n 1 2 n"),
            (TallyParser, "f4:n 1 2 foo"),
            # C (cumulative) is only for FM inputs.
            (TallyParser, "f4:n 1 2 C"),
            (TallyMultiplierParser, "fm4 (1 1 102) n"),
            (TallyMultiplierParser, "fm4 (1 1 102) foo"),
            (TallyMultiplierParser, "fm4 (1 1 102) T n"),
            (TallyParser, "f4:n 1 2 T T"),
            # FMn ... [T] [C] (6.3.1 5.9.7): T comes before C, each once.
            (TallyMultiplierParser, "fm4 (1 1 102) C T"),
            (TallyMultiplierParser, "fm4 (1 1 102) T T"),
            (TallyMultiplierParser, "fm4 (1 1 102) C C"),
            (TallyMultiplierParser, "fm4 (1 1 102) T C T"),
        ],
    )
    def test_invalid_flag_is_parse_error(_, parser_class, line):
        assert _parse(parser_class, line) is None

    @pytest.mark.parametrize("line", ["fm4 (1 1 102) C T", "fm4 (1 1 102) t t"])
    def test_misordered_fm_flags_error_points_at_second(_, line):
        parser = TallyMultiplierParser()
        input = Input([line], BlockType.DATA)
        assert parser.parse(input.tokenize(lexer_class=TallyLexer), input) is None
        (error,) = parser.log.clear_queue()
        assert "T C" in error["message"]
        assert error["index"] == len(line) - 1

    def test_invalid_flag_error_points_at_flag(_):
        parser = TallyParser()
        input = Input(["f4:n 1 2 n"], BlockType.DATA)
        assert parser.parse(input.tokenize(lexer_class=TallyLexer), input) is None
        (error,) = parser.log.clear_queue()
        assert error["token"].value == "n"
        assert error["index"] == len("f4:n 1 2 ")

    @pytest.mark.parametrize(
        "line, cumulative",
        [
            ("fm4 (1 1 102) C", True),
            # A "C" and a space past column 5 used to lex as one TEXT token
            # holding the rest of the line, so this read as not cumulative.
            ("fm4 (1 1 102) C $ cumulative", True),
            ("fm4 (1 1 102) T $ total", False),
        ],
    )
    def test_fm_cumulative_flag_before_comment(_, line, cumulative):
        fm = parse_data(Input([line], BlockType.DATA))
        assert fm.cumulative is cumulative
        assert fm.format_for_mcnp_input((6, 3, 0)) == [line]


class TestPathSyntax:
    @pytest.mark.parametrize(
        "line",
        [
            # From the MCNP 6.3.1 manual, Listing 5.49.
            "f234:n ((1000 1100) < (u = 1) < 3000)",
            "f274:n ((1000 1100) < (u = 1) < u = 2)",
            "f284:n ((1000 1100) < u = 1 < (u = 2))",
            "f204:n ((1000 1100) < u = 2)",
            "f314:n ( 1000 1100 < u = 1 < u = 2)",
            "f4:n (1 < U =2) T",
            "f4:n (1 < u= 2)",
        ],
    )
    def test_universe_with_spaces(_, line):
        tree = _parse(TallyParser, line)
        assert tree is not None
        assert tree.format() == line

    def test_universe_with_spaces_number(_):
        tally = parse_data(Input(["f4:n ((1 2) < u = 7 < 3)"], BlockType.DATA))
        (group,) = tally.groups
        assert group.levels[1].universe_spec == 7

    @pytest.mark.parametrize(
        "line",
        [
            # Only U= gives a universe.
            "f4:n (1 < n=2)",
            "f4:n (1 < fill=2)",
            "f4:n (1 < imp=2)",
            # Only < separates levels.
            "f4:n (1 << 2)",
            "f4:n (1 > 2)",
            "f4:n (1 <> 2)",
        ],
    )
    def test_invalid_path_is_parse_error(_, line):
        assert _parse(TallyParser, line) is None


def _single_error(parser_class, line):
    """The one parse error for ``line``, which must fail to parse."""
    parser = parser_class()
    input = Input([line], BlockType.DATA)
    assert parser.parse(input.tokenize(lexer_class=TallyLexer), input) is None
    (error,) = parser.log.clear_queue()
    return error


class TestLatticeLevels:
    """Brackets are only allowed after the first ``<`` (6.3.1 5.9.1.5.2)."""

    @pytest.mark.parametrize(
        "line",
        [
            "f4:n (3[0 0 0] < 5)",
            "f4:n (3[0 0 0] < 5 < 6)",
            "f4:n (3[0 0 0])",
            "f4:n (1 3[0 0 0])",
            "f4:n 3[0 0 0]",
            "f4:n 1 2 3i 6[0 0 0]",
            "f4:n ((1 3[0 0 0]) < 5)",
            "f4:n (1 2) (3[-1:1 0 0] < 5)",
        ],
    )
    def test_first_level_brackets_are_parse_error(_, line):
        # These used to parse.
        error = _single_error(TallyParser, line)
        assert "after the first <" in error["message"]
        assert error["index"] == line.index("[")

    @pytest.mark.parametrize(
        "line",
        [
            # From the MCNP 6.3.1 manual, 5.9.1.5.2.
            "f4:n (3 < 3 [0 0 0])",
            "f4:n (3 < 5[0 0 0] < 6)",
            "f4:n (3 < 5 < 6[0 0 0])",
            "f4:n (3 < (5[0 0 0] 5[1 0 0]) < 6)",
            "f4:n (3 < 4 2i 7[0 0 0])",
            "f4:n ((3 4) < 5[0:1 0:1 0])",
        ],
    )
    def test_later_level_brackets_parse(_, line):
        tree = _parse(TallyParser, line)
        assert tree is not None
        assert tree.format() == line

    def test_each_first_level_bracket_is_reported(_):
        parser = TallyParser()
        line = "f4:n (1[0 0 0] < 2) (3[0 0 0])"
        input = Input([line], BlockType.DATA)
        assert parser.parse(input.tokenize(lexer_class=TallyLexer), input) is None
        errors = parser.log.clear_queue()
        first = line.index("[")
        assert [e["index"] for e in errors] == [first, line.index("[", first + 1)]


class TestJump:
    """nJ takes a default value (6.3.1 4.4.5.1); tally lists have none."""

    @pytest.mark.parametrize(
        "line, jump",
        [
            ("f4:n 1 j 3", "j"),
            ("f4:n 1 2J 3", "2J"),
            ("f4:n j", "j"),
            ("f4:n 1 2r j", "j"),
            ("f4:n (1 j 3)", "j"),
            ("f4:n (1 < 2j)", "2j"),
            ("f2:p 1 J", "J"),
        ],
    )
    def test_jump_is_parse_error(_, line, jump):
        # A jump used to be dropped: "f4:n 1 j 3" read as cells 1 and 3.
        error = _single_error(TallyParser, line)
        assert "jump" in error["message"]
        assert error["index"] == line.index(jump, len("f4:n"))


class TestMultiplyShortcut:
    @pytest.mark.parametrize(
        "line",
        [
            "f4:n 1 2m",
            "f4:n 2 3m 2m",
            "f4:n (1 2m) 5",
            "f4:n (1 2m < 5)",
            "f4:n (5 < 1 2m)",
        ],
    )
    def test_multiply_parses_and_round_trips(_, line):
        tree = _parse(TallyParser, line)
        assert tree is not None
        assert tree.format() == line
