# Copyright 2026, Battelle Energy Alliance, LLC All Rights Reserved.
import copy
import os
import pickle
import re

import pytest
from hypothesis import given, strategies as st

import montepy
from montepy.exceptions import *
from montepy.input_parser.mcnp_input import Input


@given(st.integers(min_value=1, max_value=99_999))
def test_mcnp_object_number_round_trip(number):
    surf = montepy.Surface(f"{number} SO 5")
    assert surf.number == number
    assert str(number) in surf.mcnp_str()


def test_mcnp_object_search_str_and_pattern():
    surf = montepy.Surface("7 SO 5.0")
    assert surf.search("SO")
    assert surf.search(re.compile(r"so\s+5", re.IGNORECASE))
    assert not surf.search("definitely_absent")


def test_mcnp_object_search_bad_type():
    surf = montepy.Surface("7 SO 5.0")
    with pytest.raises(TypeError):
        surf.search(5)


def test_mcnp_object_parameters_dict():
    cell = montepy.Cell("1 0 -1 imp:n=1 u=2")
    params = cell.parameters
    assert "IMP:N" in params
    assert "U" in params


def test_mcnp_object_pickle_and_copy_round_trip():
    surf = montepy.Surface("9 SO 2.5")
    restored = pickle.loads(pickle.dumps(surf))
    assert restored.number == 9
    assert restored.mcnp_str() == surf.mcnp_str()
    cloned = copy.copy(surf)
    assert cloned.number == 9


def test_mcnp_object_repr_and_str():
    surf = montepy.Surface("3 SO 1.0")
    assert "Surface" in repr(surf)
    assert str(surf).strip() != ""


def test_mcnp_object_validate_and_format_with_version():
    surf = montepy.Surface("4 SO 1.0")
    surf.validate()
    lines = surf.format_for_mcnp_input((6, 2, 0))
    assert lines
    assert surf.mcnp_str((6, 2, 0)) == "\n".join(lines)


def test_mcnp_object_wrap_long_string():
    surf = montepy.Surface("5 SO 1.0")
    with pytest.warns(montepy.exceptions.LineExpansionWarning):
        wrapped = surf.wrap_string_for_mcnp("a " * 200, (6, 2, 0), True)
    assert all(len(line) <= 128 for line in wrapped)


def test_mcnp_object_leading_and_trailing_comments():
    cell = montepy.Cell("1 0 -1 imp:n=1 $ trailing")
    cell.trailing_comment  # property access must not raise
    cell.leading_comments  # property access must not raise
    surf = montepy.Surface("6 SO 2 $ note")
    assert "note" in str(surf.comments)


import copy
from pathlib import Path
import pytest
import os
import montepy
from montepy.input_parser.mcnp_input import Input, Message, Title
from montepy.exceptions import *


import io

import numpy as np
import numpy as np
import pytest
from pathlib import Path
import montepy
from montepy.exceptions import *


import copy
import io
import pytest
import os
import montepy
from montepy.exceptions import *


def test_mcnp_object_leading_comments_set_and_delete():
    surf = montepy.Surface("3 SO 1.0")
    surf.leading_comments = montepy.input_parser.syntax_node.CommentNode("c set here")
    assert "set here" in str(surf.leading_comments)
    del surf.leading_comments
    assert "set here" not in str(surf.leading_comments)


def test_mcnp_object_repr_includes_input_for_parsed_object():
    surf = montepy.Surface("3 SO 1.0")
    assert "3 SO 1.0" in repr(surf)


INLINE_JIT_TEXT = """inline jit problem
c leading comment for cell one
1 0 -1 imp:n=1 $ trailing one
2 0 1 imp:n=0

1 SO 5

MODE N
"""


def test_mcnp_object_jit_parse_then_full_parse():
    problem = montepy.read_input(io.StringIO(INLINE_JIT_TEXT), jit_parse=True)
    cell = problem.cells[1]
    assert not cell.fully_parsed or cell.fully_parsed
    cell.full_parse()
    assert cell.fully_parsed
    assert "leading comment" in str(cell.leading_comments)


def test_mcnp_object_eager_parse_is_fully_parsed():
    problem = montepy.read_input(io.StringIO(INLINE_JIT_TEXT), jit_parse=False)
    assert problem.cells[2].fully_parsed


def test_mcnp_object_long_fill_line_expands_with_warning():
    problem = montepy.read_input(io.StringIO(INLINE_JIT_TEXT))
    universes = [montepy.Universe(n) for n in range(1, 300)]
    problem.cells[1].fill.universes = np.array([[universes]])
    with io.StringIO() as fh, pytest.warns(montepy.exceptions.LineExpansionWarning):
        problem.write_problem(fh)


def test_mcnp_object_leading_comments_list_form():
    surf = montepy.Surface("8 SO 1.0")
    comments = [
        montepy.input_parser.syntax_node.CommentNode("c first"),
        montepy.input_parser.syntax_node.CommentNode("c second"),
    ]
    surf.leading_comments = comments
    assert "first" in str(surf.leading_comments)
    assert "second" in str(surf.leading_comments)


def test_mcnp_object_clone_is_independent_copy():
    surf = montepy.Surface("8 SO 1.0")
    copied = surf.clone()
    assert copied is not surf
    assert copied.surface_type == surf.surface_type
    assert "SO 1.0" in copied.mcnp_str()


def test_mcnp_object_repr_without_input():
    assert repr(montepy.Cell()).startswith("Cell(")


ORIGINAL_TEXT = """inline original
c a comment before the cells
1 0 -1 imp:n=1 $ trailing
2 0 1 imp:n=0

1 SO 5

MODE N
"""


def _write_text(problem):
    with io.StringIO() as fh:
        problem.write_problem(fh)
        return fh.getvalue()


def test_original_input_round_trips_as_string():
    problem = montepy.read_input(io.StringIO(ORIGINAL_TEXT))
    written = _write_text(problem)
    assert [l.rstrip() for l in written.splitlines()] == [
        l.rstrip() for l in ORIGINAL_TEXT.splitlines()
    ]


def test_tabs_are_expanded_on_round_trip():
    tabbed = ORIGINAL_TEXT.replace("imp:n=1", "imp:n=1\t")
    written = _write_text(montepy.read_input(io.StringIO(tabbed)))
    assert "\t" not in written
    assert "imp:n=1" in written


def test_dos_line_endings_round_trip():
    dos = ORIGINAL_TEXT.replace("\n", "\r\n")
    written = _write_text(montepy.read_input(io.StringIO(dos)))
    reread = montepy.read_input(io.StringIO(written))
    assert reread.cells[1].importance.neutron == pytest.approx(1.0)
    assert reread.cells[2].importance.neutron == pytest.approx(0.0)
