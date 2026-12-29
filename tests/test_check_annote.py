from __future__ import annotations

from collections.abc import Iterable
from hypothesis import assume, given
import hypothesis.strategies as st
import numpy as np
import pytest
import typing

import montepy
import montepy.types as ty
import montepy._check_value as cv


class Tester:

    @property
    def prop_test(self):
        pass

    @prop_test.setter
    @cv.args_checked
    def prop_test(self, value: str):
        pass

    @property
    def prop_value_test(self):
        pass

    @prop_value_test.setter
    @cv.args_checked
    def prop_value_test(self, value: ty.PositiveReal):
        pass


@cv.args_checked
def str_annotations(a: str):
    pass


@cv.args_checked
def str_annote_default(a: str = None):
    pass


@cv.args_checked
def union_generic_alias(a: Iterable[montepy.Cell] | str):
    pass


# test delayed import for circular imports
@cv.args_checked
def str_pipe_union(a: str | Cell):
    pass


@cv.args_checked
def list_type(a: list[int]):
    pass


@cv.args_checked
def dict_type(a: dict[str, int]):
    pass


@cv.args_checked
def np_array(a: np.ndarray[np.int64]):
    pass


@cv.args_checked
def iterable_tuple_type(a: Iterable[tuple[str, str]]):
    pass


@cv.args_checked
def dict_tuple_type(a: dict[int, tuple[str, str]]):
    pass


@cv.args_checked
def cell_stuff(a: Cell):
    pass


@cv.args_checked
def negative(a: typing.Annotated[int, ty.less_than(0)]):
    pass


binary = st.binary()
boolean = st.booleans()
chars = st.characters()
dt = st.datetimes()
fl = st.floats()
it = st.integers()
no = st.none()
funcs = st.sampled_from(
    [
        str_annotations,
        str_pipe_union,
        union_generic_alias,
    ]
)


def test_property():
    test = Tester()
    test.prop_test = "hi"
    test.prop_value_test = 5
    with pytest.raises(TypeError):
        test.prop_test = 5
    with pytest.raises(TypeError):
        test.prop_value_test = "hi"
    with pytest.raises(ValueError):
        test.prop_value_test = -1


@given(st.one_of(binary, boolean, dt, fl, it, no), funcs)
def test_dummy_bad_type(val, func):
    assume(not (isinstance(val, Iterable) and len(val) == 0))
    func("hi")
    with pytest.raises(TypeError):
        func(val)


@given(st.one_of(chars), funcs)
def test_dummy_good_type(val, func):
    func(val)


@given(st.one_of(chars, no), st.sampled_from([str_annote_default]))
def test_none_default(val, func):
    func(val)


@pytest.mark.parametrize(
    "func, good, bads",
    [
        (list_type, [1, 2, 3], ["a", 1, [1, "a"]]),
        (dict_type, {"a": 1, "b": 2}, ["a", 1, [1, "a"], {1: "a"}, {"a": "a"}]),
        (np_array, np.array([1, 2]), ["a", 1, [1, 2], np.array(["a", "b"])]),
    ],
)
def test_iterable_types(func, good, bads):
    func(good)
    for bad in bads:
        with pytest.raises(TypeError):
            func(bad)


def test_mp_namespace():
    cell_stuff(montepy.Cell())
    with pytest.raises(TypeError):
        cell_stuff("a")


@pytest.mark.parametrize("val, raise_error", [(1, True), (-1, False)])
def test_negative(val, raise_error):
    if raise_error:
        with pytest.raises(ValueError):
            negative(val)
    else:
        negative(val)


# for delayed import
from montepy import Cell


@cv.args_checked
def iterable_passthrough(a: Iterable[int]):
    return a


@cv.args_checked
def union_iterable_passthrough(a: Iterable[int] | str):
    return a


def _no_constraint(func_name, name, value):
    pass


@cv.args_checked
def annotated_iterable_passthrough(
    a: typing.Annotated[Iterable[int], _no_constraint] = None,
):
    return a


@cv.args_checked
def kwonly_iterable_passthrough(*, a: Iterable[int]):
    return a


@cv.args_checked
def list_passthrough(a: list[int]):
    return a


@cv.args_checked
def bare_iterable_passthrough(a: Iterable):
    return a


@pytest.mark.parametrize(
    "func",
    [
        iterable_passthrough,
        union_iterable_passthrough,
        lambda a: annotated_iterable_passthrough(a),
        lambda a: kwonly_iterable_passthrough(a=a),
    ],
)
def test_iterator_not_consumed(func):
    assert list(func(i for i in [1, 2, 3])) == [1, 2, 3]
    assert list(func(iter([1, 2, 3]))) == [1, 2, 3]
    assert list(func(map(int, "123"))) == [1, 2, 3]


def test_iterator_bad_item_still_rejected():
    with pytest.raises(TypeError):
        iterable_passthrough(i for i in [1, "a"])


def test_reiterable_passed_unchanged():
    value = (1, 2, 3)
    assert iterable_passthrough(value) is value
    value = range(3)
    assert iterable_passthrough(value) is value


def test_iterator_not_accepted_as_list():
    with pytest.raises(TypeError):
        list_passthrough(i for i in [1, 2, 3])


def test_bare_iterable_iterator_passed_unchanged():
    # No item type, so nothing is iterated, and the iterator is passed on as is.
    gen = (i for i in [1, 2, 3])
    assert bare_iterable_passthrough(gen) is gen


def test_problem_cells_from_generator():
    problem = montepy.read_input("tests/inputs/test.imcnp")
    cells = list(problem.cells)
    problem.cells = (cell for cell in cells)
    assert list(problem.cells) == cells
