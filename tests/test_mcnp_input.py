# Copyright 2026, Battelle Energy Alliance, LLC All Rights Reserved.
"""Unit tests for montepy.input_parser.mcnp_input, isolated from file reads."""

import re

import pytest

from montepy.input_parser.block_type import BlockType
from montepy.input_parser.mcnp_input import Input, Message, ReadInput, Title
from montepy.input_parser.tokens import CellLexer, DataLexer, SurfaceLexer


class TestInput:

    def test_str_and_repr_show_block_and_lines(self):
        inp = Input(["1 0 -1 imp:n=1"], BlockType.CELL)
        assert str(inp) == "INPUT: BlockType.CELL"
        assert repr(inp) == "INPUT: BlockType.CELL: ['1 0 -1 imp:n=1']"

    def test_block_type_and_line_number_are_stored(self):
        inp = Input(["1 0 -1"], BlockType.CELL, lineno=7)
        assert inp.block_type == BlockType.CELL
        assert inp.line_number == 7

    def test_defaults_when_no_file_or_line(self):
        inp = Input(["1 0 -1"], BlockType.CELL)
        assert inp.input_file is None
        assert inp.line_number is None

    def test_lexer_is_none_outside_tokenizing(self):
        inp = Input(["1 0 -1"], BlockType.CELL)
        list(inp.tokenize())
        assert inp.lexer is None

    @pytest.mark.parametrize(
        "block_type, lexer_class",
        [
            (BlockType.CELL, CellLexer),
            (BlockType.SURFACE, SurfaceLexer),
            (BlockType.DATA, DataLexer),
        ],
    )
    def test_tokenize_selects_lexer_for_block(self, block_type, lexer_class):
        inp = Input(["1 0 -1"], block_type)
        tokens = [t.type for t in inp.tokenize() if t.type != "SPACE"]
        expected = [
            t.type for t in lexer_class().tokenize("1 0 -1") if t.type != "SPACE"
        ]
        assert tokens == expected

    def test_tokenize_accepts_explicit_lexer(self):
        inp = Input(["1 0 -1"], BlockType.CELL)
        tokens = [
            t.type for t in inp.tokenize(lexer_class=DataLexer) if t.type != "SPACE"
        ]
        expected = [t.type for t in DataLexer().tokenize("1 0 -1") if t.type != "SPACE"]
        assert tokens == expected

    def test_tokenize_drops_trailing_newline_token(self):
        inp = Input(["1 0 -1", ""], BlockType.CELL)
        tokens = list(inp.tokenize())
        assert all(t.value != "" for t in tokens)

    def test_search_finds_plain_text(self):
        inp = Input(["1 0 -1 imp:n=1"], BlockType.CELL)
        assert inp.search("imp") is True
        assert inp.search("zzz") is False

    def test_search_accepts_compiled_pattern(self):
        inp = Input(["1 0 -1 imp:n=1"], BlockType.CELL)
        assert inp.search(re.compile(r"imp:n=\d")) is True
        assert inp.search(re.compile(r"vol=\d")) is False


class TestReadInput:

    def test_is_read_input_detects_read_card(self):
        assert ReadInput.is_read_input(["read file=foo.imcnp"]) is True
        assert ReadInput.is_read_input(["1 0 -1"]) is False

    def test_is_read_input_skips_leading_comments(self):
        assert ReadInput.is_read_input(["c a comment", "read file=foo.imcnp"]) is True

    def test_file_name_is_parsed(self):
        inp = ReadInput(["read file=foo.imcnp"], BlockType.DATA)
        assert inp.file_name == "foo.imcnp"

    def test_str_and_repr(self):
        inp = ReadInput(["read file=foo.imcnp"], BlockType.DATA)
        assert str(inp) == "READ INPUT: Block_Type: BlockType.DATA"
        assert "File: foo.imcnp" in repr(inp)

    def test_rejects_non_read_text(self):
        with pytest.raises(ValueError, match="Not a valid Read Input"):
            ReadInput(["1 0 -1"], BlockType.CELL)


class TestMessage:

    def test_lines_are_right_stripped(self):
        message = Message(["MESSAGE: hi", "second"], ["hi  ", "second"])
        assert message.lines == ["hi", "second"]

    def test_str_counts_lines(self):
        message = Message(["MESSAGE: hi", "second"], ["hi", "second"])
        assert str(message) == "MESSAGE: 2 lines"

    def test_repr_lists_each_line(self):
        message = Message(["MESSAGE: hi"], ["hi"])
        assert repr(message) == "MESSAGE:\nhi\n"

    def test_format_adds_prefix_and_blank_terminator(self):
        message = Message(["MESSAGE: hi", "second"], ["hi", "second"])
        assert message.format_for_mcnp_input((6, 2, 0)) == [
            "MESSAGE: hi",
            "second",
            "",
        ]


class TestTitle:

    def test_title_is_right_stripped(self):
        title = Title(["title "], "title ")
        assert title.title == "title"

    def test_str_shows_title(self):
        assert str(Title(["my title"], "my title")) == "TITLE: my title"

    def test_format_truncates_to_line_length(self):
        long_title = "t" * 200
        lines = Title([long_title], long_title).format_for_mcnp_input((6, 2, 0))
        assert len(lines) == 1
        assert len(lines[0]) <= 127
