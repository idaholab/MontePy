# Copyright 2026, Battelle Energy Alliance, LLC All Rights Reserved.
"""Small inline MCNP inputs for unit tests (no files are read)."""

import io

import montepy

SIMPLE_TEXT = """inline simple problem
1 0 -1 imp:n=1 vol=10
2 0 1 imp:n=0

1 SO 5

MODE N
"""


def simple_problem():
    """A two cell, one surface problem parsed from an inline string."""
    return montepy.read_input(io.StringIO(SIMPLE_TEXT))
