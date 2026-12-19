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
        "parser_class, line, flag",
        [
            (TallyParser, "f4:n 1 2 T", "T"),
            (TallyParser, "f4:n (1 2) t $ total", "t"),
            (TallyMultiplierParser, "fm4 (1 1 102) T", "T"),
            (TallyMultiplierParser, "fm4 (1 1 102) C", "C"),
            (TallyMultiplierParser, "fm4 (1 1 102) c", "c"),
        ],
    )
    def test_valid_flag(_, parser_class, line, flag):
        tree = _parse(parser_class, line)
        assert tree["data"]["end"].value == flag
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
        ],
    )
    def test_invalid_flag_is_parse_error(_, parser_class, line):
        assert _parse(parser_class, line) is None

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
