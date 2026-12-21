# Copyright 2026, Battelle Energy Alliance, LLC All Rights Reserved.
from montepy.input_parser.monteparser import syntax_node


def test_rust_extension_loads():
    node = syntax_node.ValueNodeRust("5", int)
    assert isinstance(node, syntax_node.ValueNodeRust)
