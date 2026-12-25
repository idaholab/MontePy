# Copyright 2024, Battelle Energy Alliance, LLC All Rights Reserved.
import pytest
from montepy.utilities import (
    fortran_float,
    make_prop_pointer,
    make_prop_val_node,
    prop_pointer_collect_from_problem,
)

import math


@pytest.mark.parametrize(
    "test_string,expected",
    [
        ("123", 123),
        ("1.23", 1.23),
        ("1.2e+3", 1.2e3),
        ("1.2e-3", 1.2e-3),
    ],
)
def test_normal_float_parse(test_string, expected):
    assert math.isclose(fortran_float(test_string), expected)


@pytest.mark.parametrize(
    "test_string,expected",
    [
        ("1.2+3", 1.2e3),
        ("1.2-3", 1.2e-3),
        ("-2-3", -2.0e-3),
        ("1.-3", 1.0e-3),
        ("-1.+3", -1.0e3),
    ],
)
def test_stupid_float_parse(test_string, expected):
    assert math.isclose(fortran_float(test_string), expected)


def test_raise_error():
    with pytest.raises(ValueError):
        fortran_float("Dog")


class _FakeProblem:
    """A minimal stand-in for MCNP_Problem, exposing one numbered collection."""

    def __init__(self, items):
        self.items = items


class _CollectHolder:
    """A minimal stand-in for an MCNP_Object with a collection pulled from a problem."""

    def __init__(self, ids, problem=None):
        self._ids = ids
        self._problem = problem

    @prop_pointer_collect_from_problem("_pulled", "_ids", "items", list)
    def pulled(self):
        pass


def test_prop_pointer_collect_from_problem_pulls_objects():
    prob = _FakeProblem({1: "a", 2: "b"})
    holder = _CollectHolder([1, 2], prob)
    assert holder.pulled == ["a", "b"]


def test_prop_pointer_collect_from_problem_no_problem():
    holder = _CollectHolder([1, 2], None)
    assert holder.pulled == []


def test_prop_pointer_collect_from_problem_no_ids():
    prob = _FakeProblem({1: "a"})
    holder = _CollectHolder(None, prob)
    assert holder.pulled == []


def test_prop_pointer_collect_from_problem_already_populated():
    prob = _FakeProblem({1: "a"})
    holder = _CollectHolder([1], prob)
    holder._pulled = ["preset"]
    assert holder.pulled == ["preset"]


def test_make_prop_pointer_triggers_full_parse_when_jit():
    class _JitStub:
        def __init__(self):
            self._not_parsed = True

        def full_parse(self):
            del self._not_parsed
            self._value = "parsed"

        @make_prop_pointer("_value")
        def value(self):
            pass

    stub = _JitStub()
    assert stub.value == "parsed"
    assert not hasattr(stub, "_not_parsed")


class _FakeNode:
    def __init__(self):
        self.value = None


def test_make_prop_val_node_self_referential_type():
    class _SelfTyped:
        def __init__(self):
            self._val = _FakeNode()

        @make_prop_val_node("_val", types=())
        def val(self):
            pass

    holder = _SelfTyped()
    other = _SelfTyped()
    holder.val = other
    assert holder._val.value is other
    with pytest.raises(TypeError):
        holder.val = "not a _SelfTyped"


from types import SimpleNamespace

from montepy import exceptions as _exc
from montepy import utilities as _util


class _ValueHolder:
    """Minimal host for the property factories: stores a value node."""

    def __init__(self, value):
        self._amount = SimpleNamespace(value=value)

    @_util.make_prop_val_node(
        "_amount", types=(int, float), base_type=float, deletable=True
    )
    def amount(self):
        return None

    @_util.make_prop_val_node("_amount")
    def read_only(self):
        return None


class _PointerHolder:
    """Host for the pointer factories, with a problem that has a universes mapping."""

    def __init__(self, number, problem=None):
        self._number = number
        self._problem = problem
        self._universe = None

    @_util.prop_pointer_from_problem("_universe", "_number", "universes", (object,))
    def universe(self):
        return None


class _Universes(dict):
    pass


class _Problem:
    def __init__(self, universes):
        self.universes = universes


@pytest.mark.parametrize(
    "line, expected",
    [
        ("C a comment", True),
        ("c lowercase", True),
        ("C\n", True),
        ("C", True),
        ("  C indented comment", True),
        ("1 0 -1", False),
        ("   ", False),
    ],
)
def test_is_comment_recognizes_c_style_lines(line, expected):
    assert _util.is_comment(line) is expected


def test_val_node_property_reads_and_converts_on_set():
    holder = _ValueHolder(2)
    assert holder.amount == 2
    holder.amount = 3
    assert holder.amount == 3.0
    assert isinstance(holder.amount, float)


def test_val_node_property_rejects_wrong_type():
    holder = _ValueHolder(2)
    with pytest.raises(TypeError, match="amount must be of type"):
        holder.amount = "four"


def test_val_node_property_delete_clears_value():
    holder = _ValueHolder(2)
    del holder.amount
    assert holder.amount is None


def test_val_node_property_without_types_is_read_only():
    holder = _ValueHolder(2)
    with pytest.raises(AttributeError):
        holder.read_only = 5


class _NotParsed:
    def __init__(self):
        self._not_parsed = True
        self.parsed_count = 0

    def full_parse(self):
        self.parsed_count += 1
        del self._not_parsed

    @_util.needs_full_ast
    def work(self):
        return "done"


def test_needs_full_ast_parses_before_running():
    obj = _NotParsed()
    assert obj.work() == "done"
    assert obj.parsed_count == 1
    assert obj.work() == "done"
    assert obj.parsed_count == 1


class _OtherPointerHolder:
    """Like _PointerHolder, but not the universe pointer, so zero means no object."""

    def __init__(self, number, problem):
        self._number = number
        self._problem = problem
        self._other = None

    @_util.prop_pointer_from_problem("_other", "_number", "universes", (object,))
    def other(self):
        return None


def test_pointer_property_returns_from_problem_and_zero_is_none():
    universe = object()
    problem = _Problem(_Universes({7: universe}))
    assert _PointerHolder(7, problem).universe is universe
    assert _OtherPointerHolder(0, problem).other is None


class _PlainPointer:
    def __init__(self):
        self._target = None

    @_util.make_prop_pointer("_target", types=(str, int), base_type=str, deletable=True)
    def target(self):
        return None


def test_plain_pointer_setter_coerces_and_deleter_clears():
    holder = _PlainPointer()
    holder.target = 5
    assert holder.target == "5"
    del holder.target
    assert holder.target is None


def test_plain_pointer_setter_rejects_wrong_type():
    with pytest.raises(TypeError, match="target must be of type"):
        _PlainPointer().target = 2.5


def test_pointer_property_missing_object_is_broken_link():
    problem = _Problem(_Universes({}))
    with pytest.raises(_exc.BrokenObjectLinkError):
        _PointerHolder(9, problem).universe


def test_pointer_property_without_problem_is_none():
    assert _PointerHolder(7, None).universe is None
