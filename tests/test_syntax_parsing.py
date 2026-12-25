# Copyright 2024, Battelle Energy Alliance, LLC All Rights Reserved.
import copy
from io import StringIO
import re
from hypothesis import given, strategies
import pytest

import montepy
from montepy.exceptions import *
from montepy.input_parser import input_syntax_reader
from montepy.input_parser.mcnp_input import Input, Jump, Message, ReadInput, Title
from montepy.input_parser.block_type import BlockType
from montepy.input_parser.tokens import CellLexer, DataLexer, MCNP_Lexer
from montepy.input_parser.input_file import MCNP_InputFile
from montepy.input_parser.parser_base import MCNP_Parser
from montepy.input_parser.shortcuts import Shortcuts
from montepy.input_parser import syntax_node
from montepy.particle import Particle
from montepy.utilities import fortran_float
from montepy.exceptions import UndefinedBlock
import warnings

lat = montepy.data_inputs.lattice.LatticeType
st = montepy.surfaces.surface_type.SurfaceType


"""
Most examples, unless otherwise noted are taken from Section 2.8.1
of LA-UR-17-29981.
"""


@pytest.mark.parametrize(
    "test",
    [
        ("3J 4R"),
        ("1 4I 3M"),
        # last official test
        ("1 4I J"),
        ("1 2Ilog J"),
        ("J 2Ilog 5"),
        ("3J 2M"),
        ("10 M"),
        ("2R"),
    ],
)
def test_shortcut_expansion_invalid(test):
    print(test)
    parser = ShortcutTestFixture()
    with pytest.raises(ValueError):
        input = Input([test], BlockType.DATA)
        parsed = parser.parse(input.tokenize())
        if parsed is None:
            raise montepy.exceptions.MalformedInputError("", "")


@pytest.mark.parametrize(
    "text",
    ["1.5m", "2.m", "-0.5m", ".5m", "-.5m", "1e3m", "1.5E-3M", "1+3m", ".5e2m"],
)
def test_decimal_multiply_lexes_as_shortcut(text):
    for lexer in [MCNP_Lexer, DataLexer, CellLexer]:
        tokens = [(t.type, t.value) for t in lexer().tokenize(f"2 {text}")]
        assert tokens[-1] == ("NUM_MULTIPLY", text)


@given(
    sign=strategies.sampled_from(["", "+", "-"]),
    mantissa=strategies.one_of(
        strategies.from_regex(r"[0-9]{1,4}", fullmatch=True),
        strategies.from_regex(r"[0-9]{1,4}\.[0-9]{0,4}", fullmatch=True),
        strategies.from_regex(r"\.[0-9]{1,4}", fullmatch=True),
    ),
    exponent=strategies.one_of(
        strategies.just(""),
        strategies.from_regex(r"[eE][+\-]?[0-9]{1,2}", fullmatch=True),
        strategies.from_regex(r"[+\-][0-9]{1,2}", fullmatch=True),
    ),
    m=strategies.sampled_from(["m", "M"]),
)
def test_multiply_fortran_floats(sign, mantissa, exponent, m):
    mult = f"{sign}{mantissa}{exponent}"
    text = f"2 {mult}{m}"
    for lexer in [MCNP_Lexer, DataLexer, CellLexer]:
        tokens = [(t.type, t.value) for t in lexer().tokenize(text)]
        assert tokens[-1] == ("NUM_MULTIPLY", f"{mult}{m}")
    parsed = ShortcutTestFixture().parse(Input([text], BlockType.DATA).tokenize())
    assert [node.value for node in parsed] == pytest.approx(
        [2, 2 * fortran_float(mult)]
    )
    assert parsed.format() == text


@pytest.mark.parametrize("text", ["vol 1.5m 2", "vol 1001.50m 2"])
def test_data_input_does_not_take_multiply_as_zaid(text):
    # only materials read a multiply as a ZAID. Here there's nothing to multiply.
    with pytest.raises(montepy.exceptions.ParsingError):
        data = montepy.data_inputs.data_input.DataInput(Input([text], BlockType.DATA))
        data.full_parse()


def test_surface_and_material_exponent_shaped_like_zaid():
    surface = montepy.AxisPlane(Input(["1 PZ 1234.56e-3"], BlockType.SURFACE))
    assert surface.location == pytest.approx(1.23456)
    material = montepy.Material(Input(["m1 1001.80c 1234.56e-3"], BlockType.DATA))
    assert [fraction for _, fraction in material] == pytest.approx([1.23456])


def test_electron_library_zaid_in_material():
    material = montepy.Material(Input(["m1 1001.03e 1.0"], BlockType.DATA))
    assert [str(nuclide.library) for nuclide, _ in material] == ["03e"]


@pytest.mark.parametrize(
    "text, libraries",
    [
        ("m1 1001.50m 1.0", ["50m"]),
        ("M1 1001.50M 1.0", ["50M"]),
        ("m1 1001.50m 0.5 8016.50m 0.5", ["50m", "50m"]),
        ("m1 1001.80c 0.5 8016.50m 0.5", ["80c", "50m"]),
    ],
)
def test_multigroup_zaid_in_material(text, libraries):
    material = montepy.Material(Input([text], BlockType.DATA))
    assert [str(nuclide.library) for nuclide, _ in material] == libraries
    assert material.mcnp_str() == text


@pytest.mark.parametrize(
    "text", ["m1 1.5m 1.0", "m1 1001.5m 1.0", "m1 1001.80c 1.0 2.5m 1.0"]
)
def test_multiply_not_zaid_in_material(text):
    with pytest.raises((montepy.exceptions.UnknownElement, ValueError)):
        mat = montepy.Material(Input([text], BlockType.DATA))
        mat.full_parse()


@pytest.mark.parametrize("name", ["1001.50m", "1.5m", "1001.50c"])
def test_file_name_shaped_like_multiply(name):
    read = montepy.input_parser.mcnp_input.ReadInput(
        [f"read file={name}"], BlockType.CELL
    )
    assert read.file_name == name


@pytest.mark.parametrize(
    "testee, outcome",
    [("(", False), (1.0, True), (0.0, True), ("s", False), (5.0, False)],
)
def test_shortcut_contains(testee, outcome):
    parser = ShortcutTestFixture()
    input = Input(["1 0 2R"], BlockType.CELL)
    node = parser.parse(input.tokenize())
    assert (testee in node) == outcome, "Contains result was incorrect."


class ShortcutTestFixture(MCNP_Parser):
    @_("number_sequence", "shortcut_sequence")
    def shortcut_magic(self, p):
        return p[0]


class TestSyntaxParsing:
    def testCardInit(self):
        with pytest.raises(TypeError):
            Input("5", BlockType.CELL)
        with pytest.raises(TypeError):
            Input([5], BlockType.CELL)
        with pytest.raises(TypeError):
            Input(["5"], "5")

    def testMessageInit(self):
        with pytest.raises(TypeError):
            Message(["hi"], "5")
        with pytest.raises(TypeError):
            Message(["hi"], [5])

    def testTitleInit(self):
        with pytest.raises(TypeError):
            Title(["hi"], 5)

    def testMessageFinder(self):
        test_message = "this is a message"
        test_string = f"""message: {test_message}

test title
"""
        for tester, validator in [
            (test_string, test_message),
            (test_string.upper(), test_message.upper()),
        ]:
            with StringIO(tester) as fh:
                generator = input_syntax_reader.read_front_matters(fh, (6, 2, 0))
                card = next(generator)
                assert isinstance(card, montepy.input_parser.mcnp_input.Message)
                assert card.lines[0] == validator
                assert len(card.lines) == 1

    def testReadCardStr(self):
        card = ReadInput(["Read file=hi.imcnp"], BlockType.CELL)
        assert str(card) == "READ INPUT: Block_Type: BlockType.CELL"
        assert (
            repr(card)
            == "READ INPUT: BlockType.CELL: ['Read file=hi.imcnp'] File: hi.imcnp"
        )

    def testSingleLineEndComment(self):
        # tests issues #117
        input = Input(["c"], BlockType.CELL)
        generator = input.tokenize()
        token = next(generator)
        assert token.type == "COMMENT"
        assert token.value == "c"

    def testReadCardConfusions(self):
        for file in {"A1_cells", "I1_cells"}:
            input = ReadInput([f"Read FILE={file}"], BlockType.CELL)
            assert input.file_name == file

    def testReadCardBadSyntax(self):
        with pytest.raises(ParsingError):
            card = ReadInput(["Read 1"], BlockType.CELL)

    def testTitleFinder(self):
        test_title = "Richard Stallman writes GNU"
        test_string = f"""{test_title}
1 0 -1
"""
        for tester, validator in [
            (test_string, test_title),
            (test_string.upper(), test_title.upper()),
        ]:
            with StringIO(tester) as fh:
                generator = input_syntax_reader.read_front_matters(fh, (6, 2, 0))
                card = next(generator)
                assert isinstance(card, montepy.input_parser.mcnp_input.Title)
                assert card.title == validator

    def testCardFinder(self):
        test_string = """1 0 -1
     5"""
        for i in range(5):
            tester = " " * i + test_string
            with StringIO(tester) as fh:
                fh.lineno = 0
                fh.path = "foo"
                generator = input_syntax_reader.read_data(fh, (6, 2, 0))
                card = next(generator)
                assert isinstance(card, montepy.input_parser.mcnp_input.Input)
                answer = [" " * i + "1 0 -1", "     5"]
                assert len(answer) == len(card.input_lines)
                for j, line in enumerate(card.input_lines):
                    assert line == answer[j]
                assert card.block_type == montepy.input_parser.block_type.BlockType.CELL

    def testReadCardFinder(self):
        test_string = "read file=foo.imcnp "
        with StringIO(test_string) as fh:
            fh.lineno = 0
            fh.path = "foo"
            card = next(input_syntax_reader.read_data(fh, (6, 2, 0)))
            assert None is (card)  # the read input is hidden from the user

    def testBlockId(self):
        test_string = "1 0 -1"
        for i in range(3):
            tester = "\n" * i + test_string
            with StringIO(tester) as fh:
                fh.lineno = 0
                fh.path = "foo"
                fh.name = "name"
                for card in input_syntax_reader.read_data(
                    fh, (6, 2, 0), recursion=True
                ):
                    pass
                assert montepy.input_parser.block_type.BlockType(i) == card.block_type

    def testCommentFormatInput(self):
        in_strs = ["c foo", "c bar"]
        card = montepy.input_parser.syntax_node.CommentNode(in_strs[0])
        output = card.format()
        answer = "c foo"
        str_answer = "COMMENT: c foo"
        assert repr(card) == str_answer
        assert "c foo" == str(card)
        assert len(answer) == len(output)
        for i, line in enumerate(output):
            assert answer[i] == line

    def testMessageFormatInput(self):
        answer = ["MESSAGE: o=", "Output.o", ""]
        card = montepy.input_parser.mcnp_input.Message(answer, ["o=", "Output.o"])
        str_answer = """MESSAGE:
o=
Output.o
"""
        assert str_answer == repr(card)
        assert "MESSAGE: 2 lines" == str(card)
        output = card.format_for_mcnp_input((6, 2, 0))
        assert len(answer) == len(output)
        for i, line in enumerate(output):
            assert answer[i] == line

    def testTitleFormatInput(self):
        card = montepy.input_parser.mcnp_input.Title(["foo"], "foo")
        answer = ["foo"]
        str_answer = "TITLE: foo"
        assert str(card) == str_answer
        output = card.format_for_mcnp_input((6, 2, 0))
        assert len(answer) == len(output)
        for i, line in enumerate(output):
            assert answer[i] == line

    def testReadInput(self):
        # TODO ensure comments are properly glued to right input
        generator = input_syntax_reader.read_input_syntax(
            MCNP_InputFile("tests/inputs/test.imcnp")
        )
        mcnp_in = montepy.input_parser.mcnp_input
        input_order = [mcnp_in.Message, mcnp_in.Title]
        input_order += [mcnp_in.Input] * 68
        for i, input in enumerate(generator):
            print(input.input_lines)
            print(input_order[i])
            assert isinstance(input, input_order[i])

    def testReadInputWithRead(self):
        generator = input_syntax_reader.read_input_syntax(
            MCNP_InputFile("tests/inputs/testRead.imcnp")
        )
        next(generator)  # skip title
        next(generator)  # skip read none
        next(generator)  # skip surfaces input
        next(generator)  # skip data mode input
        card = next(generator)
        answer = ["1 0 -1", "c"]
        assert answer == card.input_lines

    def testReadInputWithVertMode(self):
        generator = input_syntax_reader.read_input_syntax(
            MCNP_InputFile("tests/inputs/testVerticalMode.imcnp")
        )
        next(generator)
        next(generator)
        with pytest.raises(montepy.exceptions.UnsupportedFeature):
            next(generator)

    def testCardStringRepr(self):
        in_str = "1 0 -1"
        card = montepy.input_parser.mcnp_input.Input(
            [in_str], montepy.input_parser.block_type.BlockType.CELL
        )
        assert str(card) == "INPUT: BlockType.CELL"
        assert repr(card) == "INPUT: BlockType.CELL: ['1 0 -1']"

    @pytest.mark.parametrize(
        "in_str, answer",
        [
            ("kcOde", {"prefix": "kcode", "number": None, "classifier": None}),
            ("M300", {"prefix": "m", "number": 300, "classifier": None}),
            (
                "IMP:N,P,E",
                {
                    "prefix": "imp",
                    "number": None,
                    "classifier": [
                        Particle.NEUTRON,
                        Particle.PHOTON,
                        Particle.ELECTRON,
                    ],
                },
            ),
            (
                "F1004:n,P",
                {
                    "prefix": "f",
                    "number": 1004,
                    "classifier": [Particle.NEUTRON, Particle.PHOTON],
                },
            ),
        ],
    )
    def testDataInputNameParsing(self, in_str, answer):
        # Testing parsing the names
        print("in", in_str, "answer", answer)
        card = montepy.input_parser.mcnp_input.Input(
            [in_str], montepy.input_parser.block_type.BlockType.DATA
        )
        data_input = montepy.data_inputs.data_input.DataInput(
            card, fast_parse=True, jit_parse=False
        )
        assert data_input.prefix == answer["prefix"]
        if answer["number"]:
            assert data_input._input_number.value == answer["number"]
        if answer["classifier"]:
            assert sorted(data_input.particle_classifiers) == sorted(
                answer["classifier"]
            )

    @pytest.mark.parametrize(
        "in_str, answer",
        [
            ("kcOde5", {"prefix": "kcode", "number": False, "classifier": 0}),
            ("M-300", {"prefix": "m", "number": True, "classifier": 0}),
            ("M", {"prefix": "m", "number": True, "classifier": 0}),
            ("f4m", {"prefix": "fm", "number": True, "classifier": 1}),
            ("IMP:N,P,E", {"prefix": "imp", "number": False, "classifier": 0}),
            ("IMP", {"prefix": "imp", "number": False, "classifier": 2}),
        ],
    )
    def test_data_name_enforce_bad(_, in_str, answer):
        with pytest.raises(montepy.exceptions.MalformedInputError):
            card = montepy.input_parser.mcnp_input.Input(
                [in_str], montepy.input_parser.block_type.BlockType.DATA
            )
            Fixture = DataInputTestFixture
            Fixture._class_prefix1 = answer["prefix"]
            Fixture._has_number1 = answer["number"]
            Fixture._has_classifier1 = answer["classifier"]
            card = Fixture(card)

    @pytest.mark.parametrize(
        "in_str, answer",
        [
            ("IMP:N,P,E", {"prefix": "imp", "number": False, "classifier": 2}),
            ("F1004:n,P", {"prefix": "f", "number": True, "classifier": 1}),
        ],
    )
    def test_dat_name_enforce_good(_, in_str, answer):
        card = montepy.input_parser.mcnp_input.Input(
            [in_str], montepy.input_parser.block_type.BlockType.DATA
        )
        Fixture = DataInputTestFixture
        Fixture._class_prefix1 = answer["prefix"]
        Fixture._has_number1 = answer["number"]
        Fixture._has_classifier1 = answer["classifier"]
        card = Fixture(card)

    @pytest.mark.parametrize(
        "version, line_number",
        [
            ((5, 1, 60), 80),
            ((6, 1, 0), 80),
            ((6, 2, 0), 128),
            ((6, 3, 0), 128),
            ((6, 3, 1), 128),
            ((6, 3, 3), 128),  # Test for newer not released versions
            ((7, 4, 0), 128),
        ],
    )
    def test_get_line_numbers(_, version, line_number):
        assert line_number == montepy.constants.get_max_line_length(version)
        with pytest.raises(montepy.exceptions.UnsupportedFeature):
            montepy.constants.get_max_line_length((5, 1, 38))

    def test_jump(self):
        jump = Jump()
        assert "J" == str(jump)
        jump2 = Jump()
        assert jump == jump2
        with pytest.raises(TypeError):
            bool(jump)

    def test_jump_and_a_hop(self):
        jump = Jump()
        # first you need to hop
        assert "j" == jump.lower()
        # then you need to skip
        assert "Jump" == jump.title()
        # before you can jump
        assert "J" == jump.upper()
        str(jump)
        repr(jump)

    def test_extra_block_warning(self):
        # Define constants for better readability and maintainability
        INPUT_FILE = "tests/inputs/test_pin_cell_extra_block_warning.imcnp"
        EXPECTED_LINE = 34
        EXPECTED_CONTENT = "M101   92235.80c 0.04\n       92238.80c 0.96\n"
        EXPECTED_WARNING_TYPE = UndefinedBlock

        # Setup: Use the common pattern for defining the generator
        generator = input_syntax_reader.read_input_syntax(MCNP_InputFile(INPUT_FILE))

        # Check that the expected warning is raised
        with pytest.warns(EXPECTED_WARNING_TYPE) as recs:
            # Exhaust generator so parser runs and warnings are emitted
            for _ in generator:
                pass

        # Assertions
        assert len(recs) == 1, f"Expected exactly one warning, but got {len(recs)}"
        warning = recs[0]
        assert issubclass(
            warning.category, EXPECTED_WARNING_TYPE
        ), f"Expected warning type {EXPECTED_WARNING_TYPE}, but got {warning.category}"
        assert (
            str(warning.message)
            == f"Unexpected input after line {EXPECTED_LINE}\n line content: {EXPECTED_CONTENT}"
        ), f"Expected warning message 'Unexpected input after line {EXPECTED_LINE}\n line content: {EXPECTED_CONTENT}', but got '{str(warning.message)}'"


class DataInputTestFixture(montepy.data_inputs.data_input.DataInputAbstract):
    _class_prefix1 = None
    _has_number1 = None
    _has_classifier1 = None

    def __init__(self, input_card=None):
        """
        :param input_card: the Card object representing this data input
        :type input_card: Input
        """
        super().__init__(input_card, fast_parse=True, jit_parse=False)

    def _class_prefix(self):
        return self._class_prefix1

    def _has_number(self):
        return self._has_number1

    def _has_classifier(self):
        return self._has_classifier1


def test_jit_cell_parser_asserts_on_unexpected_token():
    from montepy.input_parser.cell_parser import JitCellParser

    inp = Input(["abc 0 -1"], BlockType.CELL)
    tokenizer = inp.tokenize()
    with pytest.raises(AssertionError):
        JitCellParser.parse(tokenizer)


def test_input_tokenize_lexer_class_override():
    from montepy.input_parser.tokens import CellLexer

    # lexer_class is never actually set by any current caller (it's read
    # via getattr(parser, "_lexer_class", None), which is always None), but
    # it's a legitimate direct override for tokenize().
    inp = Input(["1 0 -1"], BlockType.DATA)
    generator = inp.tokenize(lexer_class=CellLexer)
    next(generator)
    assert isinstance(inp._lexer, CellLexer)
    generator.close()


def test_jit_data_parser_asserts_on_unexpected_particle_token():
    from montepy.input_parser.data_parser import JitDataParser

    # no space between the particle designator and "=1": the "=" token
    # appears where only a particle-continuation or terminating
    # whitespace/comment is expected.
    inp = Input(["IMP:N=1"], BlockType.DATA)
    tokenizer = inp.tokenize()
    with pytest.raises(AssertionError):
        JitDataParser.parse(tokenizer)
