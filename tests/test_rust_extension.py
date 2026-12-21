# Copyright 2026, Battelle Energy Alliance, LLC All Rights Reserved.
from importlib import metadata

from montepy.input_parser.monteparser import syntax_node


def test_rust_extension_loads():
    node = syntax_node.ValueNodeRust("5", int)
    assert isinstance(node, syntax_node.ValueNodeRust)


def test_third_party_licenses_are_installed():
    names = {path.name for path in metadata.files("montepy")}
    assert "THIRD_PARTY_LICENSES" in names
