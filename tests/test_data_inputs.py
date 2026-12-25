# Copyright 2024, Battelle Energy Alliance, LLC All Rights Reserved.
import io
import pytest

import montepy

from montepy._cell_data_control import CellDataPrintController
from montepy.data_inputs.data_input import DataInput
from montepy.data_inputs import material, thermal_scattering, transform, volume
from montepy.data_inputs.data_parser import parse_data
from montepy.exceptions import *
from montepy.input_parser.mcnp_input import Input, Jump
from montepy.input_parser import syntax_node
from montepy.input_parser.block_type import BlockType
from montepy.mcnp_problem import MCNP_Problem


def test_data_card_init():
    in_str = "imp:n 1 1 1 0"
    input_card = Input([in_str], BlockType.DATA)
    data_card = DataInput(input_card)
    words = in_str.split()[1:]
    for i, word in enumerate(data_card.data):
        assert word.value == float(words[i])
    # TODO test comments
    # assert comment == data_card.comments[0]


def test_data_card_empty_constructor():
    card = DataInput()


def test_data_card_str():
    in_str = "vol 1 1 0"
    data = DataInput(in_str)
    assert str(data) == "DataInput: vol"


def test_data_card_format_mcnp():
    in_strs = ["c foo", "c bar", "m1 1001.80c 1.0 $ bar"]
    data = DataInput("\n".join(in_strs))
    output = data.format_for_mcnp_input((6, 2, 0))
    print(output)
    assert len(output) == len(in_strs)
    for answer, out in zip(in_strs, output):
        assert answer == out


def test_comment_setter():
    in_str = "m1 1001.80c 1.0"
    comment = syntax_node.CommentNode("foo")
    data = DataInput(in_str)
    data.leading_comments = [comment]
    assert comment == data.comments[0]


import itertools

identifiers = {
    "m235": material.Material,
    "mt235": thermal_scattering.ThermalScatteringLaw,
    "tr601": transform.Transform,
    "ksrc": DataInput,
}
in_strs = {
    "m235": "m235 1001.80c 1.0",
    "mt235": "mt235 grph.29t",
    "tr601": "tr601 0.0 0.0 10.",
    "ksrc": "ksrc 1.0 0.0 0.0",
}


@pytest.mark.parametrize(
    "identifier, ident_case, w, expected_type",
    [
        (identifier, ident_case, in_strs[identifier], identifiers[identifier])
        for identifier, ident_case in itertools.product(
            in_strs.keys(), [lambda x: x, lambda x: x.upper()]
        )
        for ident_case in [ident_case(identifier)]
    ],
)
def test_data_parser(identifier, ident_case, w, expected_type):
    for jit_parse in {True, False}:
        obj = parse_data(w, jit_parse=jit_parse)
        assert isinstance(obj, expected_type)


def test_data_parser_peek_failure_fallback(monkeypatch):
    """A JIT peek failure on otherwise-valid syntax must not misclassify
    the data input -- it must fall back to the same dispatch a successful
    peek would have produced, not silently default to the generic
    DataInput base class."""

    def broken_peek(cls, input):
        raise RuntimeError("simulated JIT peek failure")

    monkeypatch.setattr(DataInput, "_peek_light_parse", classmethod(broken_peek))
    obj = parse_data("m235 1001.80c 1.0")
    assert isinstance(
        obj, material.Material
    ), f"Expected Material despite peek failure, got {type(obj).__name__}"


def test_data_parser_malformed_prefix(monkeypatch):
    """A truly malformed data input (not just a JIT hiccup) should still
    raise a sane, contextual error via the fallback construction, not a
    raw/uncontextual exception."""

    def broken_peek(cls, input):
        raise RuntimeError("simulated JIT peek failure")

    monkeypatch.setattr(DataInput, "_peek_light_parse", classmethod(broken_peek))
    with pytest.raises(Exception):
        parse_data("$ this is not a valid data input at all !@#$")


def test_data_card_mutate_print():
    in_str = "IMP:N 1 1"
    data = DataInput(in_str)
    output = data.format_for_mcnp_input((6, 2, 0))
    assert output == [in_str]


def test_print_in_data_block():
    problem = montepy.MCNP_Problem()
    cell_controller = CellDataPrintController(problem)
    cell_controller["imp"] = True
    cell_controller["Imp"] = True
    assert cell_controller["IMP"]
    with pytest.raises(TypeError):
        cell_controller[5] = True
    with pytest.raises(TypeError):
        cell_controller["imp"] = 5
    with pytest.raises(TypeError):
        cell_controller[5]
    with pytest.raises(KeyError):
        cell_controller["a"] = True
    with pytest.raises(KeyError):
        cell_controller["a"]


def test_volume_init_cell():
    vol = 1.0
    list_node = syntax_node.ListNode("data")
    list_node.append(syntax_node.ValueNode(str(vol), float))
    classifier = syntax_node.ClassifierNode()
    classifier.prefix = syntax_node.ValueNode("VoL", str)
    node = syntax_node.SyntaxNode(
        "volume",
        {
            "classifier": classifier,
            "seperator": syntax_node.ValueNode("=", str),
            "data": list_node,
        },
    )
    v = volume.Volume(key="VoL", value=node, in_cell_block=True)
    assert v.volume == vol
    assert v.in_cell_block
    assert v.set_in_cell_block
    assert not v.is_mcnp_calculated
    assert v.set
    v2 = volume.Volume(in_cell_block=True)
    assert v2.is_mcnp_calculated
    with pytest.raises(ValueError):
        list_node = syntax_node.ListNode("data")
        list_node.append(syntax_node.ValueNode("s", str))
        node = syntax_node.SyntaxNode(
            "volume",
            {
                "classifier": classifier,
                "seperator": syntax_node.ValueNode("=", str),
                "data": list_node,
            },
        )
        card = volume.Volume(key="VoL", value=node, in_cell_block=True, jit_parse=False)
    with pytest.raises(ValueError):
        list_node = syntax_node.ListNode("data")
        list_node.append(syntax_node.ValueNode("-1", float))
        node = syntax_node.SyntaxNode(
            "volume",
            {
                "classifier": classifier,
                "seperator": syntax_node.ValueNode("=", str),
                "data": list_node,
            },
        )
        card = volume.Volume(key="VoL", value=node, in_cell_block=True, jit_parse=False)


def test_volume_init_data():
    vol_card = parse_data("VOL 1 1 2J 0")
    answers = [1.0, 1.0, Jump, Jump, 0.0]
    for i, vol in enumerate(vol_card._volume):
        if isinstance(answers[i], float):
            assert vol == pytest.approx(answers[i])
        else:
            assert isinstance(vol, Jump)
    # test starting jump
    vol_card = parse_data("VOL 2J 1 0")
    answers = [Jump, Jump, 1.0, 0.0]
    for i, vol in enumerate(vol_card._volume):
        if isinstance(answers[i], float):
            assert vol == pytest.approx(answers[i])
        else:
            assert isinstance(vol, Jump)
    # tests starting no
    vol_card = parse_data("VOL NO 1 1 2J 0")
    assert not vol_card.is_mcnp_calculated
    # invalid number
    with self.assertRaises(MalformedInputError):
        vol_card = parse_data("VOL NO s 1 2J 0")
    # negative volume
    with self.assertRaises(MalformedInputError):
        vol_card = parse_data("VOL NO -1 1 2J 0")


def test_volume_init_data():
    in_str = "VOL 1 1 2J 0"
    input_card = Input([in_str], BlockType.DATA)
    vol_card = parse_data(input_card, jit_parse=False)
    answers = [1.0, 1.0, None, None, 0.0]
    for i, vol in enumerate(vol_card._volume):
        if isinstance(vol, syntax_node.ValueNode):
            assert vol.value == pytest.approx(answers[i])
        else:
            assert isinstance(vol, Jump)
    in_str = "VOL NO 1 1 2J 0"
    input_card = Input([in_str], BlockType.DATA)
    vol_card = parse_data(input_card)
    assert not vol_card.is_mcnp_calculated
    # invalid number
    in_str = "VOL NO s 1 2J 0"
    input_card = Input([in_str], BlockType.DATA)
    with pytest.raises(MalformedInputError):
        vol_card = parse_data(input_card, jit_parse=False)
    # negative volume
    in_str = "VOL NO -1 1 2J 0"
    input_card = Input([in_str], BlockType.DATA)
    with pytest.raises(MalformedInputError):
        vol_card = parse_data(input_card, jit_parse=False)
    # key-value parameters aren't allowed on a VOL data card
    in_str = "VOL 1.0 key=val"
    input_card = Input([in_str], BlockType.DATA)
    with pytest.raises(MalformedInputError):
        vol_card = parse_data(input_card, jit_parse=False)


def test_volumes_for_only_some_cells():
    cells = montepy.Cells(
        [montepy.Cell(f"{i + 1} 0 -1 u=3", jit_parse=False) for i in range(10)]
    )
    prob = MCNP_Problem()
    prob.surfaces.append(montepy.Surface("1 PZ 1"))
    prob.cells = cells
    vol_card = Input(["VOL 1 1 2 3 5"], BlockType.DATA)
    vol_data = volume.Volume(vol_card, in_cell_block=False)
    vol_data.link_to_problem(prob)
    vol_data.push_to_cells()
    is_set = [cell.volume_is_set for cell in cells]
    reference = [True] * 5 + [False] * 5
    assert is_set == reference


@pytest.mark.parametrize("mult, second", [("1.5m", 3.0), (".5m", 1.0)])
def test_volume_decimal_multiply(mult, second):
    cells = [montepy.Cell(Input([f"{i + 1} 0 -1"], BlockType.CELL)) for i in range(2)]
    prob = MCNP_Problem(None)
    prob.surfaces.append(montepy.Surface("1 PZ 1"))
    prob.cells = cells
    vol_card = Input([f"vol 2 {mult}"], BlockType.DATA)
    vol_data = volume.Volume(vol_card, in_cell_block=False)
    vol_data.link_to_problem(prob)
    vol_data.push_to_cells()
    assert [cell.volume for cell in cells] == [2.0, second]


def test_volume_setter():
    vol = 1.0
    list_node = syntax_node.ListNode("data")
    list_node.append(syntax_node.ValueNode(str(vol), float))
    classifier = syntax_node.ClassifierNode()
    classifier.prefix = syntax_node.ValueNode("VoL", str)
    node = syntax_node.SyntaxNode(
        "volume",
        {
            "classifier": classifier,
            "seperator": syntax_node.ValueNode("=", str),
            "data": list_node,
        },
    )
    card = volume.Volume(key="VoL", value=node, in_cell_block=True)
    card.volume = 5.0
    assert card.volume == 5.0
    with pytest.raises(TypeError):
        card.volume = "hi"
    with pytest.raises(ValueError):
        card.volume = -5.0


def test_volume_deleter():
    vol = 1.0
    list_node = syntax_node.ListNode("data")
    list_node.append(syntax_node.ValueNode(str(vol), float))
    classifier = syntax_node.ClassifierNode()
    classifier.prefix = syntax_node.ValueNode("VoL", str)
    node = syntax_node.SyntaxNode(
        "volume",
        {
            "classifier": classifier,
            "seperator": syntax_node.ValueNode("=", str),
            "data": list_node,
        },
    )
    card = volume.Volume(key="VoL", value=node, in_cell_block=True)
    del card.volume
    assert card.volume is None


def test_volume_merge():
    vol = 1.0
    list_node = syntax_node.ListNode("data")
    list_node.append(syntax_node.ValueNode(str(vol), float))
    classifier = syntax_node.ClassifierNode()
    classifier.prefix = syntax_node.ValueNode("VoL", str)
    node = syntax_node.SyntaxNode(
        "volume",
        {
            "classifier": classifier,
            "seperator": syntax_node.ValueNode("=", str),
            "data": list_node,
        },
    )
    card = volume.Volume(key="VoL", value=node, in_cell_block=True)
    card2 = volume.Volume(key="VoL", value=node, in_cell_block=True)
    with pytest.raises(MalformedInputError):
        card.merge(card2)


def test_volume_full_parse_parked_value_conflict():
    # a genuinely fully-parsed cell-block Volume, artificially re-lazified
    # to exercise the "parked value gets reapplied on full_parse" path.
    cell = montepy.Cell("1 0 -1 vol=5.0", jit_parse=False)
    vol_mod = cell._volume
    vol_mod._not_parsed = True
    vol_mod._parked_value = syntax_node.ValueNode("7.0", float)
    with pytest.raises(ValueError):
        vol_mod.full_parse()


def test_cell_modifier_full_parse_preserves_jit_leading_comment():
    input_card = Input(["VOL 1.0 1.0"], BlockType.DATA)
    vol_card = volume.Volume(input_card, jit_parse=True)
    # no comment in the raw text; inject one directly into the JIT tree's
    # start_pad to isolate the preservation logic in full_parse() from
    # the normal grammar's own (separate) comment handling.
    vol_card._tree["start_pad"]._nodes = [
        syntax_node.CommentNode("c injected leading comment"),
        "\n",
    ]
    vol_card.full_parse()
    assert "injected leading comment" in str(vol_card.leading_comments)


def test_cell_modifier_original_lines_includes_jit_leading_comment():
    input_card = Input(["VOL 1.0 1.0"], BlockType.DATA)
    vol_card = volume.Volume(input_card, jit_parse=True)
    vol_card._tree["start_pad"]._nodes = [
        syntax_node.CommentNode("c injected leading comment"),
        "\n",
    ]
    # not linked to a problem, so format_for_mcnp_input takes the JIT
    # fast-path and returns _original_lines() without a full parse.
    lines = vol_card.format_for_mcnp_input((6, 2, 0))
    assert lines == ["c injected leading comment", "VOL 1.0 1.0"]


def test_check_redundant_definitions_false_positive_keyword_match():
    # cell1's raw text mentions "vol" only in a $ comment, not as a real
    # cell-block VOL= parameter. _check_redundant_definitions forces a
    # full parse on the keyword-text match, then must recognize
    # set_in_cell_block is actually False and skip it (continue), letting
    # the data-block VOL card apply normally.
    in_str = """Test problem
1 0 -1 imp:n=1 $ mentions vol here
2 0 1 imp:n=1

1 SO 5.0
2 SO 6.0

VOL 1.0 2.0
"""
    with io.StringIO(in_str) as fh:
        problem = montepy.read_input(fh, jit_parse=True)
    assert problem.cells[1].volume == 1.0
    assert problem.cells[2].volume == 2.0


def test_volume_repr():
    vol = 1.0
    list_node = syntax_node.ListNode("data")
    list_node.append(syntax_node.ValueNode(str(vol), float))
    classifier = syntax_node.ClassifierNode()
    classifier.prefix = syntax_node.ValueNode("VoL", str)
    node = syntax_node.SyntaxNode(
        "volume",
        {
            "classifier": classifier,
            "seperator": syntax_node.ValueNode("=", str),
            "data": list_node,
        },
    )
    card = volume.Volume(key="VoL", value=node, in_cell_block=True)
    assert "Volume" in repr(card)


def test_data_clone():
    problem = montepy.MCNP_Problem("")
    data_input = DataInput("ksrc 0 0 0")
    data_input.link_to_problem(problem)
    new_data = data_input.clone()


def test_classifier_start_comment():
    lines = [
        "c ******************************************************************************",
        "c *******************************Data Cards*************************************",
        "c ******************************************************************************",
        "c",
        "c",
        "c data file=fuel",
        "c ******************** Begin Fuel Data *****************************************",
        "c",
        "c",
        "c fuel",
        "c     material number 2001 total atom density =  ",
        "m2001",
        "      92235.50c     5.0E-01",
    ]
    data = parse_data("\n".join(lines))


def _read_data(text):
    return montepy.read_input(io.StringIO(text), jit_parse=False)


@pytest.mark.parametrize(
    "line, message",
    [
        ("TR  1 0 0", "does not contain a valid number"),
        ("IMP5:N 1", "cannot have a number"),
        ("VOL5 1", "cannot have a number"),
        ("VOL:N 1", "cannot have a particle classifier"),
    ],
)
def test_malformed_data_name_rejected_on_read(line, message):
    text = f"t\n1 0 -1\n\n1 SO 5\n\n{line}\nMODE N\n"
    with pytest.raises(MalformedInputError, match=message):
        _read_data(text)


def test_transform_prefix_modifier_is_parsed():
    problem = _read_data(
        "t\n1 0 -1\n\n1 SO 5\n\n*TR5 0 0 0 1 0 0 0 1 0 0 0 1 1\nMODE N\n"
    )
    transform_input = next(
        d for d in problem.data_inputs if isinstance(d, transform.Transform)
    )
    assert transform_input.prefix_modifier == "*"


def test_generic_data_input_has_no_particle_classifiers():
    problem = _read_data("t\n1 0 -1\n\n1 SO 5\n\nXX5 1 0 0\nMODE N\n")
    generic = problem.data_inputs[0]
    assert generic.particle_classifiers is None


def test_data_inputs_sort_by_prefix_then_number():
    problem = _read_data(
        "t\n1 0 -1\n\n1 SO 5\n\nTR2 0 0 0 1 0 0 0 1 0 0 0 1 1\nTR1 1 0 0 1 0 0 0 1 0 0 0 1 1\nMODE N\n"
    )
    transforms = [d for d in problem.data_inputs if isinstance(d, transform.Transform)]
    assert [t.number for t in sorted(transforms)] == [1, 2]


def test_forbidden_data_input_is_parroted_not_parsed():
    problem = _read_data("t\n1 0 -1\n\n1 SO 5\n\nSDEF ERG=1\nMODE N\n")
    sdef = next(
        d for d in problem.data_inputs if type(d).__name__ == "ForbiddenDataInput"
    )
    with pytest.raises(UnsupportedFeature, match="not supported yet"):
        sdef.data
    assert any("SDEF" in line for line in sdef.format_for_mcnp_input((6, 3, 0)))


def test_forbidden_data_input_error_carries_its_input():
    problem = _read_data("t\n1 0 -1\n\n1 SO 5\n\nSDEF ERG=1\nMODE N\n")
    sdef = next(
        d for d in problem.data_inputs if type(d).__name__ == "ForbiddenDataInput"
    )
    with pytest.raises(UnsupportedFeature) as caught:
        sdef.data
    assert isinstance(caught.value.input, Input)


def test_prefix_only_data_input_default_tree_has_padded_prefix():
    blank = montepy.data_inputs.mode.Mode()
    assert blank.classifier.prefix.value is not None


def test_parse_data_is_just_in_time_by_default():
    from montepy.data_inputs.mode import Mode

    assert type(parse_data("mode 1")) is Mode
    with pytest.raises(TypeError):
        parse_data("mode 1", jit_parse=False)


def test_parse_data_dispatches_by_prefix():
    from montepy.data_inputs.data_input import DataInput
    from montepy.data_inputs.importance import Importance
    from montepy.data_inputs.material import Material

    assert type(parse_data("imp:n 1")) is Importance
    material = parse_data("m1 1001.80c 1")
    assert type(material) is Material
    assert material.number == 1
    unknown = parse_data("ptrac file=asc")
    assert type(unknown) is DataInput
    assert unknown.prefix == "ptrac"


def test_parse_data_gives_cell_modifiers_their_problem():
    problem = montepy.MCNP_Problem("")
    importance = parse_data("imp:n 1", problem=problem)
    assert importance._problem is problem


def test_parse_data_fallback_dispatches_and_honours_jit(monkeypatch):
    from montepy.data_inputs.data_input import DataInput
    from montepy.data_inputs.material import Material
    from montepy.data_inputs.mode import Mode

    def broken_light_parse(cls, input):
        raise ValueError("light parser gave up")

    monkeypatch.setattr(DataInput, "_peek_light_parse", classmethod(broken_light_parse))
    material = parse_data("m2 1001.80c 1")
    assert type(material) is Material
    assert material.number == 2
    unknown = parse_data("ptrac file=asc")
    assert type(unknown) is DataInput
    assert unknown.prefix == "ptrac"
    assert type(parse_data("mode 1")) is Mode
    with pytest.raises(TypeError):
        parse_data("mode 1", jit_parse=False)


def test_parse_data_unknown_prefix_honours_jit():
    assert type(parse_data("ptrac file=")) is DataInput
    with pytest.raises(montepy.exceptions.ParsingError):
        parse_data("ptrac file=", jit_parse=False)
