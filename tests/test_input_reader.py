# Copyright 2026, Battelle Energy Alliance, LLC All Rights Reserved.
"""Unit tests for montepy.input_parser.input_reader.read_input."""

import io

import pytest

import montepy
from montepy.constants import DEFAULT_VERSION
from montepy.exceptions import BrokenObjectLinkError, MalformedInputError

_TEXT = "title\n1 0 -1 imp:n=1\n2 0 1 imp:n=0\n\n1 SO 5\n\nMODE N\n"


def test_read_input_from_stream_returns_problem():
    problem = montepy.read_input(io.StringIO(_TEXT))
    assert isinstance(problem, montepy.MCNP_Problem)
    assert [c.number for c in problem.cells] == [1, 2]


def test_read_input_defaults_to_default_version():
    problem = montepy.read_input(io.StringIO(_TEXT))
    assert problem.mcnp_version == DEFAULT_VERSION


def test_read_input_sets_requested_version():
    problem = montepy.read_input(io.StringIO(_TEXT), mcnp_version=(6, 2, 0))
    assert problem.mcnp_version == (6, 2, 0)


def test_read_input_without_jit_parses_cells_eagerly():
    problem = montepy.read_input(io.StringIO(_TEXT), jit_parse=False)
    assert problem.cells[1].importance.neutron == 1.0
    assert problem.cells[2].importance.neutron == 0.0


def test_read_input_rejects_malformed_text():
    with pytest.raises(MalformedInputError):
        montepy.read_input(
            io.StringIO("title\n1 0 -9\n\n1 SO 5\n\nMODE N\n"), jit_parse=False
        )


def test_read_input_does_not_close_caller_stream():
    stream = io.StringIO(_TEXT)
    montepy.read_input(stream)
    assert not stream.closed


def test_read_input_file_replaces_non_ascii_by_default(tmp_path):
    path = tmp_path / "non_ascii.imcnp"
    path.write_text(
        "title\n1 0 -1 imp:n=1 $ caf\u00e9 comment\n2 0 1 imp:n=0\n\n1 SO 5\n\nMODE N\n",
        encoding="utf-8",
    )
    problem = montepy.read_input(path, jit_parse=False)
    comment = str(problem.cells[1].comments)
    assert "caf" in comment and "comment" in comment
    assert "\u00e9" not in comment


def test_read_input_file_without_replace_rejects_non_ascii(tmp_path):
    path = tmp_path / "non_ascii.imcnp"
    path.write_text(
        "title\n1 0 -1 imp:n=1 $ caf\u00e9 comment\n2 0 1 imp:n=0\n\n1 SO 5\n\nMODE N\n",
        encoding="utf-8",
    )
    with pytest.raises(UnicodeDecodeError):
        montepy.read_input(path, replace=False, jit_parse=False)


def test_read_input_parses_just_in_time_by_default():
    text = "title\n1 0 -99 imp:n=1\n2 0 1 imp:n=0\n\n1 SO 5\n\nMODE N\n"
    problem = montepy.read_input(io.StringIO(text))
    with pytest.raises(BrokenObjectLinkError):
        problem.cells[1].geometry
