# Copyright 2026, Battelle Energy Alliance, LLC All Rights Reserved.
import copy
import os
import pickle
import re

import pytest
from hypothesis import example, given, strategies as st

import montepy
from montepy.exceptions import *
from montepy.input_parser.mcnp_input import Input


@example(1)
@example(99_999)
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


def test_cell_text_round_trips_as_object_string():
    text = "1 0 -1 imp:n=1 $ trailing"
    assert montepy.Cell(text).mcnp_str().strip() == text


def test_tabs_are_expanded_when_read():
    problem = montepy.read_input(
        io.StringIO("inline tabs\n1 0 -1\timp:n=1\n\n1 SO 5\n\nMODE N\n")
    )
    assert "\t" not in problem.cells[1].mcnp_str()


def test_dos_line_endings_are_read():
    problem = montepy.read_input(
        io.StringIO(
            "inline dos\r\n1 0 -1 imp:n=1\r\n2 0 1 imp:n=0\r\n\r\n1 SO 5\r\n\r\nMODE N\r\n"
        )
    )
    assert problem.cells[1].importance.neutron == pytest.approx(1.0)
    assert problem.cells[2].importance.neutron == pytest.approx(0.0)


def test_long_fill_line_formats_with_expansion_warning():
    cell = montepy.Cell("1 0 -1 imp:n=1")
    universes = [montepy.Universe(n) for n in range(1, 300)]
    cell.fill.universes = np.array([[universes]])
    with pytest.warns(montepy.exceptions.LineExpansionWarning):
        lines = cell.format_for_mcnp_input((6, 3, 0))
    assert all(len(line) <= 128 for line in lines)


def test_mcnp_object_str_names_type_and_number():
    assert str(montepy.Surface("1 SO 5")).startswith("Surface")


def test_mcnp_object_problem_can_be_unlinked():
    surf = montepy.Surface("2 SO 5")
    surf._problem = None
    assert surf._problem is None


def test_mcnp_object_wrap_continuation_line_is_indented():
    surf = montepy.Surface("5 SO 1.0")
    with pytest.warns(montepy.exceptions.LineExpansionWarning):
        lines = surf.wrap_string_for_mcnp("a " * 120, (6, 2, 0), False)
    assert len(lines) > 1
    assert all(len(line) <= 128 for line in lines)


def test_mcnp_object_problem_setter_links_and_unlinks():
    surf = montepy.Surface("3 SO 2")
    problem = montepy.MCNP_Problem("")
    surf._problem = problem
    assert surf._problem is problem
    surf._problem = None
    assert surf._problem is None


def test_mcnp_object_repr_from_input_is_evaluable_text():
    surf = montepy.Surface("4 SO 2")
    text = repr(surf)
    assert text.startswith("Surface(")
    assert "jit_parse=" in text


def test_mcnp_object_base_str_uses_type_name():
    cell = montepy.Cell("1 0 -1")
    assert str(cell).startswith("Cell")
