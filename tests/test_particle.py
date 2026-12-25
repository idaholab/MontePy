# Copyright 2026, Battelle Energy Alliance, LLC All Rights Reserved.


import copy
import pytest
import os
import montepy
from montepy.exceptions import *
from montepy.particle import Particle


from hypothesis import given, strategies as st  # noqa: E402
from montepy.particle import LibraryType, Particle  # noqa: E402


@given(st.sampled_from(list(Particle)), st.sampled_from(list(Particle)))
def test_particle_ordering_equality_and_hash(a, b):
    assert str(a) == a.name.lower()
    assert (a == b) == (a.value == b.value)
    assert (a < b) == (a.value < b.value)
    if a == b:
        assert hash(a) == hash(b)


@given(st.sampled_from(list(LibraryType)), st.sampled_from(list(LibraryType)))
def test_library_type_ordering_equality_and_hash(a, b):
    assert str(a) == a.name.lower()
    assert (a == b) == (a.value == b.value)
    assert (a < b) == (a.value < b.value)
    if a == b:
        assert hash(a) == hash(b)


def test_particle_and_library_type_hashes_distinguish_members():
    assert len({hash(p) for p in Particle}) == len(Particle)
    assert len({hash(lib) for lib in LibraryType}) == len(LibraryType)
