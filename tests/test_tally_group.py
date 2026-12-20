# Copyright 2026, Battelle Energy Alliance, LLC All Rights Reserved.
import io

import pytest

import montepy
from montepy.data_inputs.tally_group import FlatGroup, LatticeIndex
from montepy.input_parser import syntax_node

_PROBLEM = """MCNP Test for editing tally groups in place
1 0 -1 imp:n=1
2 0 -1 imp:n=1
3 0 -1 imp:n=1
4 0 -1 imp:n=1
5 0 -1 imp:n=1
6 0 -1 imp:n=1
7 0 1 imp:n=0

1 SO 1

f4:n 1  3i   5 $ c1
     6 $ c2
f24:n (1 3i 5) (6   7) $ c3
f34:n (1 < 2[0 0 0] < 3)
f44:n 1 2r 3
"""


@pytest.fixture
def problem():
    return montepy.read_input(io.StringIO(_PROBLEM), jit_parse=False)


def _value_nodes(node):
    """Every ValueNode in a tree, in order, including a shortcut's expanded ones."""
    found = []

    def walk(n):
        if isinstance(n, syntax_node.ValueNode):
            found.append(n)
            return
        children = n.nodes.values() if isinstance(n.nodes, dict) else n.nodes
        for child in children:
            if not isinstance(child, (syntax_node.PaddingNode, str)):
                walk(child)

    walk(node)
    return found


class TestEditInPlace:
    """Editing a group changes only the affected nodes of the existing tree."""

    def test_renumber_in_shortcut_keeps_other_nodes(self, problem):
        tally = problem.tallies[4]
        six = tally.groups[-1]
        six_node = six._number_nodes[0]
        one_node = tally.groups[0]._number_nodes[0]
        problem.cells[3].number = 30
        text = tally.mcnp_str()
        assert text == "f4:n 1  2 30 4 5 $ c1\n     6 $ c2"
        assert tally.groups[-1] is six
        assert six._number_nodes[0] is six_node
        assert tally.groups[0]._number_nodes[0] is one_node

    def test_remove_in_shortcut_keeps_other_nodes(self, problem):
        tally = problem.tallies[24]
        union, other = tally.groups
        other_node = other.node
        other_values = _value_nodes(other_node)
        kept = [union._number_nodes[i] for i in (0, 1, 3, 4)]
        tally.remove_cell(problem.cells[3])
        assert tally.mcnp_str() == "f24:n (1 2 4 5) (6   7) $ c3"
        assert other.node is other_node
        assert _value_nodes(other.node) == other_values
        # The remaining values are the same node objects, not new ones.
        assert all(a is b for a, b in zip(union._number_nodes, kept))
        assert union.old_numbers == [1, 2, 4, 5]

    def test_renumber_lattice_cell_keeps_lattice_node(self, problem):
        tally = problem.tallies[34]
        level = tally.groups[0].levels[1]
        lattice_node = level.lattice_indices[0].node
        problem.cells[2].number = 20
        assert tally.mcnp_str() == "f34:n (1 < 20[0 0 0] < 3)"
        assert level.lattice_indices[0].node is lattice_node

    def test_edit_parses_back(self, problem):
        tally = problem.tallies[24]
        tally.remove_cell(problem.cells[3])
        reread = montepy.Tally.from_input(tally.mcnp_str())
        assert [g.old_numbers for g in reread.groups] == [[1, 2, 4, 5], [6, 7]]


class TestLatticeIndexNode:
    def test_parsed_index_returns_its_tree_node(self):
        # Regression: node used to build a new ListNode on every access.
        tally = montepy.Tally.from_input("F4:n (1 < 2[0:1 0 0] < 3)")
        index = tally.groups[0].levels[1].lattice_indices[0]
        assert index.node is index.node
        cell_node = [
            n
            for n in tally.groups[0].node.nodes[("level", 1)].nodes.values()
            if isinstance(n, syntax_node.SyntaxNode) and n.name == "lattice cell"
        ][0]
        assert index.node is cell_node.nodes["lattice"]

    def test_new_index_node_is_built_once(self):
        index = LatticeIndex([[range(-1, 2), 0, 0], [1, 1, 1]])
        node = index.node
        assert node is index.node
        assert node.format() == "[-1:1 0 0, 1 1 1]"

    def test_shared_parsed_index_gets_its_own_node(self):
        tally = montepy.Tally.from_input("F4:n (1 < 2[0 0 0] < 3)")
        before = tally.mcnp_str()
        index = tally.groups[0].levels[1].lattice_indices[0]
        group = FlatGroup([7], [index], is_grouped=True)
        assert group.node.format() == "(7[0 0 0]) "
        assert group.lattice_indices[0] is not index
        assert group.lattice_indices[0].elements == index.elements
        assert tally.mcnp_str() == before


class TestNewNodes:
    @pytest.mark.parametrize(
        "group, text",
        [
            (FlatGroup([1, 2], is_grouped=True, universe_spec=3), "(u=3 1 2) "),
            (FlatGroup([], is_grouped=True, universe_spec=3), "(u=3) "),
            (FlatGroup([1, 2], is_grouped=False, universe_spec=3), "u=3 1 2 "),
        ],
    )
    def test_universe_not_glued_to_numbers(self, group, text):
        # Regression: "u=3" was glued to the first number: "(u=31 2)".
        assert group.node.format() == text

    def test_path_with_lattice_range(self):
        cells = [montepy.Cell(number=n) for n in (1, 2, 5)]
        tally = montepy.CellFluxTally(number=4)
        tally.add_path_group(cells[0]).inside(
            cells[1], lattice=[range(0, 2), 0, 0]
        ).inside(cells[2])
        assert tally.mcnp_str() == "F4 (1 < 2[0:1 0 0] < 5)"
        reread = montepy.Tally.from_input(tally.mcnp_str())
        assert reread.groups[0].levels[1].lattice_indices[0].elements == (
            (range(0, 2), 0, 0),
        )


class TestCellsAndSurfaces:
    def test_cells_is_a_cells_collection(self, problem):
        group = problem.tallies[24].groups[0]
        cells = group.cells
        assert isinstance(cells, montepy.Cells)
        assert [c.number for c in cells] == [1, 2, 3, 4, 5]
        assert all(c is problem.cells[c.number] for c in cells)
        assert group.surfaces is None

    def test_repeated_cell_is_listed_once(self, problem):
        group = problem.tallies[44].groups[0]
        assert group.old_numbers == [1]
        cells = [g.cells for g in problem.tallies[44].groups]
        assert [len(c) for c in cells] == [1, 1, 1, 1]

    def test_repeated_cell_in_union_is_listed_once(self):
        cell = montepy.Cell(number=1)
        group = FlatGroup([cell, cell], is_grouped=True)
        assert list(group.cells) == [cell]

    def test_surfaces_is_a_surfaces_collection(self):
        surface = montepy.surfaces.surface_builder.parse_surface("1 SO 1")
        group = FlatGroup([surface], is_grouped=False)
        assert isinstance(group.surfaces, montepy.Surfaces)
        assert list(group.surfaces) == [surface]
        assert group.cells is None

    def test_unlinked_is_none(self):
        group = FlatGroup([1, 2], is_grouped=True)
        assert group.cells is None
        assert group.surfaces is None

    def test_changing_the_collection_does_not_change_the_group(self):
        cells = [montepy.Cell(number=n) for n in (1, 2)]
        group = FlatGroup(list(cells), is_grouped=True)
        group.cells.remove(cells[0])
        assert group.members == cells
