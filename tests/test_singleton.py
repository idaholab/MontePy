# Copyright 2026, Battelle Energy Alliance, LLC All Rights Reserved.
import copy

from hypothesis import given, strategies as st

from montepy._singleton import SingletonGroup


class _Group(SingletonGroup):
    def __init__(self, value, label="x"):
        self.value = value
        self.label = label

    def __reduce__(self):
        return (_Group, (self.value,))


@given(st.integers())
def test_singleton_returns_cached_instance(value):
    assert _Group(value) is _Group(value)
    assert _Group(value).value == value


def test_singleton_keyword_arguments_are_part_of_the_key():
    first = _Group(1, label="a")
    assert first is not _Group(1, label="b")
    assert first is _Group(1, label="a")


def test_singleton_deepcopy_returns_same_object():
    group = _Group(3)
    assert copy.deepcopy(group) is group
    assert copy.deepcopy([group])[0] is group
    first, second = copy.deepcopy([group, group])
    assert first is group and second is group
