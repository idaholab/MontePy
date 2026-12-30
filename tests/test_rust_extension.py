# Copyright 2026, Battelle Energy Alliance, LLC All Rights Reserved.
import copy
from importlib import metadata
import pickle

import pytest

from montepy.input_parser.monteparser import syntax_node
from montepy.input_parser.syntax_node import CommentNode, PaddingNode


def test_rust_extension_loads():
    node = syntax_node.ValueNodeRust("5", int)
    assert isinstance(node, syntax_node.ValueNodeRust)


def test_third_party_licenses_are_installed():
    names = {path.name for path in metadata.files("montepy")}
    assert "THIRD_PARTY_LICENSES" in names


def value(token, kind=int, padding=" "):
    return syntax_node.ValueNodeRust(token, kind, syntax_node.PaddingNodeRust(padding))


def test_wrappers_share_nodes():
    one = value("1")
    tree = syntax_node.SyntaxNodeRust([("start", one)])
    assert tree["start"].is_same(one)
    one.value = 2
    assert tree.format()[0] == "2 "
    with pytest.raises(KeyError):
        tree["end"]


def test_value_wrapper():
    node = value("-1")
    node.set_is_negatable_id(True)
    assert (node.value, node.is_negative) == (1, True)
    node.is_negative = False
    assert node.format()[0].split() == ["1"]
    with pytest.raises(ValueError):
        value("1.5", float).convert_to_int()
    assert syntax_node.ValueNodeRust(None, str).value is None


def test_list_wrapper():
    values = [value(token) for token in "1 2 3".split()]
    numbers = syntax_node.ListNodeRust()
    for node in values:
        numbers.append(node)
    assert len(numbers) == 3
    assert numbers.values()[1].is_same(values[1])
    with pytest.raises(TypeError):
        numbers.append(syntax_node.PaddingNodeRust(" "))


def test_shortcut_wrapper():
    short = syntax_node.ShortcutNodeRust.from_parse(
        "r",
        value("r", str),
        count=value("2", padding=""),
        previous=value("1"),
        data_type=int,
    )
    assert short.kind == "r"
    assert [node.value for node in short.values()] == [1, 1, 1]
    assert short.format()[0].split() == ["1", "2r"]
    loaded = syntax_node.ShortcutNodeRust.from_json(short.to_json())
    assert loaded.format() == short.format()
    leaves = short.values()
    tree = syntax_node.GeometryTreeRust(
        "*", [("left", leaves[0]), ("right", leaves[1])]
    )
    tree.add_shortcut(short)
    assert [leaf.is_same(old) for leaf, old in zip(tree.leaves(), leaves)] == [True] * 2


def test_classifier_and_particle_wrappers():
    particles = syntax_node.ParticleNodeRust("n,p")
    assert particles.particles == ["N", "P"]
    particles.remove("N")
    with pytest.raises(KeyError):
        particles.remove("N")
    classifier = syntax_node.ClassifierNodeRust(
        value("imp", str, ""), particles=particles
    )
    assert classifier.particles.is_same(particles)
    assert classifier.number is None


def test_parameters_wrapper():
    classifier = syntax_node.ClassifierNodeRust(value("vol", str, ""))
    tree = syntax_node.SyntaxNodeRust(
        [("classifier", classifier), ("data", value("5"))]
    )
    parameters = syntax_node.ParametersNodeRust()
    parameters.append(tree)
    assert parameters.get("vol").is_same(tree)
    assert parameters.keys() == [("vol", None)]
    with pytest.raises(ValueError):
        parameters.append(tree)


def test_materials_wrapper():
    materials = syntax_node.MaterialsNodeRust()
    materials.append_nuclide(value("1001"), value("0.5", float))
    assert materials[0][0].value == 1001
    del materials[0]
    assert len(materials) == 0
    with pytest.raises(IndexError):
        materials[0]


def test_wrappers_round_trip_json():
    node = value("5")
    loaded = syntax_node.ValueNodeRust.from_json(node.to_json())
    assert loaded.format() == node.format()
    assert not loaded.is_same(node)


def test_comment_wrapper():
    padding = syntax_node.PaddingNodeRust(" ")
    padding.append_comment("$ hi")
    node = syntax_node.ValueNodeRust("1", int, padding)
    (comment,) = node.comments()
    assert comment.is_dollar
    assert comment.contents == "hi"


def punctuation(text):
    return syntax_node.ValueNodeRust(text, str, never_pad=True)


def number_list(*tokens):
    numbers = syntax_node.ListNodeRust()
    for token in tokens:
        numbers.append(value(token))
    return numbers


def union(body):
    return syntax_node.GroupNodeRust.union(punctuation("("), body, punctuation(")"))


def test_group_wrappers():
    group = union(number_list("1", "2"))
    assert group.format()[0] == "(1 2 )"
    assert [node.value for node in group.values()] == [1, 2]
    path = syntax_node.GroupNodeRust.path(
        punctuation("("),
        [(number_list("1"), punctuation("<")), (number_list("2"), None)],
        punctuation(")"),
    )
    assert path.format()[0] == "(1 <2 )"
    outer = number_list("3")
    outer.append(path)
    assert outer.format()[0] == "3 (1 <2 )"


def test_lattice_wrapper():
    lattice = syntax_node.LatticeNodeRust(
        value("5"),
        punctuation("["),
        [
            ([value("1"), value("2")], punctuation(",")),
            ([(value("0", padding=""), punctuation(":"), value("3"))], None),
        ],
        punctuation("]"),
    )
    assert lattice.format()[0].split() == ["5", "[1", "2", ",0:3", "]"]


@pytest.mark.parametrize(
    "copier", [copy.deepcopy, lambda x: pickle.loads(pickle.dumps(x))]
)
def test_python_padding_copies_are_independent(copier):
    padding = PaddingNode(" ")
    padding.append("$ hi", True)
    comment = CommentNode("c one")
    comment.append("c two")
    new_padding, new_comment = copier((padding, comment))
    assert new_padding.format() == " $ hi"
    assert new_comment.contents == "one\ntwo"
    new_padding.append("\n")
    assert padding.format() == " $ hi"
