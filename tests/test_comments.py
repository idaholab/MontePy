# Copyright 2026, Battelle Energy Alliance, LLC All Rights Reserved.


from collections.abc import Iterator
import copy
import re
import pytest
import os
import montepy
from montepy.comments import CommentCollection
from montepy.exceptions import *
from montepy.input_parser import syntax_node
from hypothesis import given, strategies as st


def _assert_str_and_repr_do_not_raise(problem):
    """str and repr of user-facing objects must never raise (#152).

    Some attributes are not populated in every context (e.g. a Volume in
    the data block), which used to make __repr__ raise AttributeError.
    """
    for obj in _user_facing_objects(problem):
        for func in (str, repr):
            # an empty string is a valid result; the requirement is "never raises"
            assert isinstance(func(obj), str)


def _user_facing_objects(problem: montepy.MCNP_Problem) -> Iterator[object]:
    """Yield a problem's user-facing objects: the problem, its top-level
    members, every collection and its members, the data-block inputs, and the
    cell-block modifiers."""
    yield problem
    # top-level objects a user can print directly (``message`` may be ``None``)
    for obj in (problem.input_file, problem.message, problem.title, problem.mode):
        if obj is not None:
            yield obj
    for collection in (
        problem.cells,
        problem.surfaces,
        problem.materials,
        problem.universes,
        problem.transforms,
    ):
        yield collection
        yield from collection
    # data-block inputs, e.g. ``Volume``, ``Mode`` (see the original report)
    yield from problem.data_inputs
    # cell-block modifier objects
    for cell in problem.cells:
        yield cell.geometry
        yield cell.leading_comments
        yield from (
            getattr(cell, attr) for attr, _ in cell._INPUTS_TO_PROPERTY.values()
        )


def test_comment_collection_membership():
    comments = CommentCollection([syntax_node.CommentNode("c hello world")])
    assert "hello" in comments
    assert "absent" not in comments
    node = comments[0]
    assert node in comments
    assert 5 not in comments


@given(
    st.text(
        alphabet=st.characters(min_codepoint=97, max_codepoint=122),
        min_size=1,
        max_size=8,
    )
)
def test_comment_collection_search_str(word):
    comments = CommentCollection([syntax_node.CommentNode(f"c {word} tail")])
    assert len(comments.search(word)) == 1
    assert len(comments.search(word.upper() + "#")) == 0


def test_comment_collection_search_regex_bytes_and_bad_type():
    comments = CommentCollection([syntax_node.CommentNode("c abc")])
    assert len(comments.search(re.compile(b"abc"))) == 1
    assert len(comments.search(re.compile("ab+c"))) == 1
    with pytest.raises(TypeError, match="pattern must be a str, or a compiled pattern"):
        comments.search(5)


def test_comment_collection_slice_returns_collection():
    nodes = [syntax_node.CommentNode(f"c {i}") for i in range(3)]
    comments = CommentCollection(nodes)
    sliced = comments[0:2]
    assert isinstance(sliced, CommentCollection)
    assert list(sliced) == nodes[:2]
    assert list(comments[1:]) == nodes[1:]
