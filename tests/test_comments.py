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


def test_object_comments_are_collection(simple_problem):
    cell = simple_problem.cells[1]
    assert isinstance(cell.comments, montepy.CommentCollection)
    assert isinstance(cell.leading_comments, montepy.CommentCollection)
    # an object can be found by its comment text (#185)
    assert "hidden vertical" in cell.comments
    assert "not actually in there" not in cell.comments
    # both search pattern types work against an object's comments
    assert len(cell.comments.search("hidden")) == 1
    assert len(cell.comments.search(re.compile(r"(?i)HIDDEN"))) == 1


def test_leading_comments(simple_problem):
    cell = copy.deepcopy(simple_problem.cells[1])
    leading_comments = cell.leading_comments
    assert "cells" in leading_comments[0].contents
    del cell.leading_comments
    assert not cell.leading_comments
    cell.leading_comments = leading_comments[0:1]
    assert "cells" in cell.leading_comments[0].contents
    assert len(cell.leading_comments) == 1


def test_comments_setter_multiple_comments(simple_problem):
    cell = copy.deepcopy(simple_problem.cells[1])
    comment = simple_problem.surfaces[1000].comments[0]
    comments = [comment, copy.deepcopy(comment)]
    cell.leading_comments = comments
    assert len(cell.leading_comments) == 2
    assert [comment.contents for comment in cell.leading_comments] == [
        comment.contents for comment in comments
    ]


def test_comments_setter(simple_problem):
    simple_problem = copy.deepcopy(simple_problem)
    cell = copy.deepcopy(simple_problem.cells[1])
    comment = simple_problem.surfaces[1000].comments[0]
    cell.leading_comments = [comment]
    assert cell.comments[0] == comment
    cell.leading_comments = comment
    assert cell.comments[0] == comment
    with pytest.raises(TypeError):
        cell.leading_comments = [5]
    with pytest.raises(TypeError):
        cell.leading_comments = 5


def test_moving_trail_comments(universe_problem):
    problem = copy.deepcopy(universe_problem)
    mat = problem.materials[2]
    idx = problem.data_inputs.index(mat)
    dat = problem.data_inputs[idx - 1]
    assert len(mat.comments) == 1
    assert len(mat.leading_comments) == 1
    assert len(dat.leading_comments) == 0
    assert len(dat.comments) == 0


def test_str_and_repr_do_not_raise_simple(simple_problem):
    _assert_str_and_repr_do_not_raise(simple_problem)


def test_str_and_repr_do_not_raise_universe(universe_problem):
    _assert_str_and_repr_do_not_raise(universe_problem)


def test_str_and_repr_do_not_raise_importance(importance_problem):
    _assert_str_and_repr_do_not_raise(importance_problem)


def test_str_and_repr_do_not_raise_data_universe(data_universe_problem):
    _assert_str_and_repr_do_not_raise(data_universe_problem)


def test_cutting_comments_parse():
    problem = montepy.read_input("tests/inputs/breaking_comments.imcnp")
    comments = problem.cells[1].comments
    assert len(comments) == 3
    assert "this is a cutting comment" in list(comments)[2].contents
    comments = problem.materials[2].comments
    assert len(comments) == 2


@pytest.fixture(scope="module", params=[True, False])
def simple_problem(request):
    # jit_parse flag for the problem instance
    return montepy.read_input(
        os.path.join("tests", "inputs", "test.imcnp"),
        jit_parse=request.param,
    )


@pytest.fixture(scope="module", params=[True, False])
def universe_problem(request):
    return montepy.read_input(
        os.path.join("tests", "inputs", "test_universe.imcnp"),
        jit_parse=request.param,
    )


def _assert_str_and_repr_do_not_raise(problem):
    """str and repr of user-facing objects must never raise (#152).

    Some attributes are not populated in every context (e.g. a Volume in
    the data block), which used to make __repr__ raise AttributeError.
    """
    for obj in _user_facing_objects(problem):
        for func in (str, repr):
            # an empty string is a valid result; the requirement is "never raises"
            assert isinstance(func(obj), str)


@pytest.fixture(scope="module", params=[True, False])
def importance_problem(request):
    return montepy.read_input(
        os.path.join("tests", "inputs", "test_importance.imcnp"),
        jit_parse=request.param,
    )


@pytest.fixture(scope="module", params=[True, False])
def data_universe_problem(request):
    return montepy.read_input(
        os.path.join("tests", "inputs", "test_universe_data.imcnp"),
        jit_parse=request.param,
    )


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
    with pytest.raises(TypeError):
        comments.search(5)
