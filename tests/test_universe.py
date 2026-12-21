# Copyright 2024 - 2025, Battelle Energy Alliance, LLC All Rights Reserved.
import copy
import io
import os
import warnings
from hypothesis import given, strategies as st
import numpy as np
from types import GeneratorType
import pytest

import montepy

from montepy.input_parser import syntax_node
from montepy.cell import Cell
from montepy.constants import DEFAULT_VERSION
from montepy.exceptions import *
from montepy.input_parser.block_type import BlockType
from montepy.input_parser.mcnp_input import Input, Jump
from montepy.universe import Universe
from montepy.data_inputs.fill import Fill
from montepy.data_inputs.lattice import LatticeType
from montepy.data_inputs.lattice_input import LatticeInput
from montepy.data_inputs.universe_input import UniverseInput


class TestUniverseInput:
    def setup_method(self):
        list_node = syntax_node.ListNode("numbers")
        list_node.append(syntax_node.ValueNode("5", float))
        classifier = syntax_node.ClassifierNode()
        classifier.prefix = syntax_node.ValueNode("u", str)
        tree = syntax_node.SyntaxNode(
            "lattice",
            {
                "classifier": classifier,
                "seperator": syntax_node.ValueNode("=", str),
                "data": list_node,
            },
        )
        self.tree = tree
        self.universe = UniverseInput(in_cell_block=True, key="u", value=tree)

    def test_universe_card_init(self):
        universe_input = self.universe
        assert universe_input.old_number == 5
        assert not universe_input.not_truncated
        # test bad float
        with pytest.raises(ValueError):
            tree = copy.deepcopy(self.tree)
            tree["data"].nodes.pop()
            tree["data"].append(syntax_node.ValueNode("5.5", float))
            UniverseInput(in_cell_block=True, key="U", value=tree)

        # test string
        with pytest.raises(ValueError):
            tree["data"].nodes.pop()
            tree["data"].append(syntax_node.ValueNode("hi", str))
            UniverseInput(in_cell_block=True, key="U", value=tree)

        # test negative universe
        tree["data"].nodes.pop()
        tree["data"].append(syntax_node.ValueNode("-3", float))
        universe_input_neg = UniverseInput(in_cell_block=True, key="U", value=tree)
        assert universe_input_neg.old_number == 3
        assert universe_input_neg.not_truncated is True

        universes = [1, 2, 3]
        uni = UniverseInput("U " + " ".join(list(map(str, universes))))
        assert uni.old_numbers == universes

        # test jump
        input_obj = Input(["U J"], BlockType.DATA)
        uni_card = UniverseInput(input_obj)
        assert uni_card.old_numbers[0] == None

        # test bad float
        with pytest.raises(MalformedInputError):
            input_obj = Input(["U 5.5"], BlockType.DATA)
            UniverseInput(input_obj, jit_parse=False)

        # test bad str
        with pytest.raises(MalformedInputError):
            input_obj = Input(["U hi"], BlockType.DATA)
            uni = UniverseInput(input_obj)
            uni.old_numbers

        # test bad negative
        input_obj = Input(["U -2"], BlockType.DATA)
        UniverseInput(input_obj, jit_parse=False)

    def test_universe_data_card_multiply_shortcut(self):
        input_obj = Input(["U J 1 2M 5M 3M J 3 7M 1M"], BlockType.DATA)
        uni_card = UniverseInput(input_obj)

        assert uni_card.old_numbers == [None, 1, 2, 10, 30, None, 3, 21, 21]

    def test_find_and_populate_universe_cell_block_raises(self):
        with pytest.raises(IllegalState):
            self.universe._find_and_populate_universe(5)

    def test_find_and_populate_universe_no_problem(self):
        input_obj = Input(["U 5"], BlockType.DATA)
        uni_card = UniverseInput(input_obj, jit_parse=False)
        assert uni_card._problem is None
        assert uni_card._find_and_populate_universe(5) is None

    def test_push_to_cells_defaults_to_universe_zero(self):
        # a data-block "U" card shorter than the cell list leaves later
        # cells without a real entry; a fully-parsed cell with no cell-block
        # U= of its own should default to universe 0.
        in_str = """Test problem
1 0 -1 imp:n=1
2 0 1 imp:n=1

1 SO 5.0
2 SO 6.0

U 5
"""
        with io.StringIO(in_str) as fh:
            problem = montepy.read_input(fh, jit_parse=False)
        cell2 = problem.cells[2]
        assert cell2.universe.number == 0

    def test_clear_data_via_cells_blank_modifier_setup(self):
        # Cells(jit_parse=False) triggers __setup_blank_cell_modifiers to
        # push_to_cells()+_clear_data() on the blank universe modifier it
        # creates, freeing _old_numbers.
        problem = montepy.MCNP_Problem()
        cells = montepy.Cells(problem=problem, jit_parse=False)
        assert not hasattr(cells._universe, "_old_numbers")

    def test_str(self):
        universe_input = copy.deepcopy(self.universe)
        uni = Universe(5)
        universe_input.universe = uni
        output = str(universe_input)
        assert "UniverseInput" in output
        output = repr(universe_input)
        assert "in_cell_block=True" in output

    def test_merge(self):
        universe_input = copy.deepcopy(self.universe)
        with pytest.raises(MalformedInputError):
            universe_input.merge(universe_input)

    def test_universe_setter(self):
        universe_input = copy.deepcopy(self.universe)
        uni = Universe(5)
        universe_input.universe = uni
        assert universe_input.universe == uni
        with pytest.raises(TypeError):
            universe_input.universe = 5

    def test_universe_truncate_setter(self):
        universe_input = copy.deepcopy(self.universe)
        assert universe_input.not_truncated is False
        universe_input.not_truncated = True
        assert universe_input.not_truncated is True
        with pytest.raises(TypeError):
            universe_input.not_truncated = 5


class TestUniverse:
    default_test_input_path = os.path.join("tests", "inputs")

    @pytest.mark.parametrize(
        "universe,expected_cells",
        [
            (1, [2, 99, 5]),
        ],
    )
    def test_filled_cells_generator(self, universe, expected_cells):
        problem = montepy.read_input(
            os.path.join(self.default_test_input_path, "test_universe.imcnp")
        )
        cell_generator = problem.universes[universe].filled_cells
        filled_cells = [cell.number for cell in cell_generator]

        assert (
            filled_cells == expected_cells
        ), f"\nExpected: {expected_cells}\nActual: {filled_cells}"

    def test_detached_universe_returns_generator(self):
        """
        Case 1: Universe with no associated problem
        """
        u1 = montepy.Universe(999)

        result = u1.filled_cells
        assert isinstance(result, GeneratorType)
        assert list(result) == []  # Should yield nothing

    def test_init(self):
        universe = Universe(5)
        assert universe.number == 5
        assert universe.old_number == 5
        with pytest.raises(TypeError):
            Universe("hi")
        with pytest.raises(ValueError):
            Universe(-1)

    def test_number_setter(self):
        universe = Universe(5)
        universe.number = 10
        assert universe.number == 10
        with pytest.raises(TypeError):
            universe.number = "hi"
        with pytest.raises(ValueError):
            universe.number = -1


class TestLattice:

    @pytest.fixture
    def tree(self):
        list_node = syntax_node.ListNode("numbers")
        list_node.append(syntax_node.ValueNode("1", float))
        classifier = syntax_node.ClassifierNode()
        classifier.prefix = syntax_node.ValueNode("lat", str)
        tree = syntax_node.SyntaxNode(
            "lattice",
            {
                "classifier": classifier,
                "seperator": syntax_node.ValueNode("=", str),
                "data": list_node,
            },
        )
        return tree

    @pytest.fixture
    def lattice(self, tree):
        return LatticeInput(in_cell_block=True, key="lat", value=tree)

    def test_lattice_init(self, lattice, tree):
        assert lattice.lattice == LatticeType(1)
        with pytest.raises(ValueError):
            tree["data"].nodes.pop()
            tree["data"].append(syntax_node.ValueNode("hi", str))
            LatticeInput(in_cell_block=True, key="lat", value=tree)
        with pytest.raises(ValueError):
            tree["data"].nodes.pop()
            tree["data"].append(syntax_node.ValueNode("5", float))
            LatticeInput(in_cell_block=True, key="lat", value=tree)
        lattices = [1, 2, None, None]
        input = Input(["Lat " + " ".join(list(map(str, lattices)))], BlockType.DATA)
        lattice = LatticeInput(input, jit_parse=False)
        for answer, lattice in zip(lattices, lattice._lattice):
            assert LatticeType(answer) == lattice.value
        with pytest.raises(MalformedInputError):
            input_obj = Input(["Lat 3"], BlockType.DATA)
            LatticeInput(input_obj, jit_parse=False)
        with pytest.raises(MalformedInputError):
            input_obj = Input(["Lat str"], BlockType.DATA)
            lat = LatticeInput(input_obj)
            lat.lattice

    def test_lattice_setter(self, lattice):
        lattice.lattice = LatticeType(2)
        assert LatticeType(2) == lattice.lattice
        lattice.lattice = 1
        assert LatticeType(1) == lattice.lattice
        lattice.lattice = None
        assert lattice.lattice is None
        with pytest.raises(TypeError):
            lattice.lattice = "hi"

        with pytest.raises(ValueError):
            lattice.lattice = -1

    def test_lattice_deleter(self, lattice):
        print(repr(lattice))
        del lattice.lattice
        assert lattice.lattice is None

    def test_lattice_merge(self, lattice):
        with pytest.raises(MalformedInputError):
            lattice.merge(lattice)

    def test_lattice_cell_format(self, lattice):
        output = lattice.format_for_mcnp_input(DEFAULT_VERSION)
        print(output)
        assert "lat=1" in output[0]
        lattice.lattice = None
        output = lattice.format_for_mcnp_input(DEFAULT_VERSION)
        assert output == []

    def test_lattice_repr(self, lattice):
        out = repr(lattice)
        assert "in_cell_block=True" in out

    def test_deprecated_lattice(self):
        assert (
            montepy.data_inputs.lattice.LatticeType.HEXAHEDRAL
            is montepy.data_inputs.lattice.LatticeType.RECTANGULAR
        )
        with pytest.warns(DeprecationWarning, match="HEXAGONAL"):
            montepy.data_inputs.lattice.Lattice.HEXAGONAL
        with pytest.warns(DeprecationWarning, match="RECTANGULAR"):
            lattype = montepy.data_inputs.lattice.Lattice.HEXAHEDRA
        cell = montepy.Cell()
        with pytest.warns(DeprecationWarning):
            cell.lattice = lattype
        with pytest.warns(DeprecationWarning):
            str(cell.lattice)
        with pytest.warns(DeprecationWarning):
            del cell.lattice


class TestFill:
    def setup_method(self):
        list_node = syntax_node.ListNode("num")
        list_node.append(syntax_node.ValueNode("5", float))
        classifier = syntax_node.ClassifierNode()
        classifier.prefix = syntax_node.ValueNode("fill", str)
        tree = syntax_node.SyntaxNode(
            "fill",
            {
                "classifier": classifier,
                "seperator": syntax_node.ValueNode("=", str),
                "data": list_node,
            },
        )
        self.simple_fill = Fill(in_cell_block=True, key="fill", value=tree)

    def test_universes_detached_from_problem_raises(self):
        cell = Cell("1 0 -1 lat=1 fill= 0:1 0:1 0:0 1 0 1", jit_parse=False)
        fill = cell.fill
        assert fill.multiple_universes
        assert fill._problem is None
        with pytest.raises(IllegalState):
            fill.universes

    def test_complex_transform_fill_init(self):
        input = Input(["1 0 -1 *fill=1 (1.5 0.0 0.0)"], BlockType.CELL)
        cell = Cell(input)
        fill = cell.fill
        assert fill.hidden_transform
        assert fill.universes is None
        assert fill.old_universe_number == 1
        assert len(fill.transform.displacement_vector) == 3
        assert fill.transform.is_in_degrees

        input = Input(["1 0 -1 fill=1 (1.5 0.0 0.0)"], BlockType.CELL)
        cell = Cell(input)
        fill = cell.fill
        assert not fill.transform.is_in_degrees

        input = Input(["1 0 -1 fill=5 (3)"], BlockType.CELL)
        cell = Cell(input)
        fill = cell.fill
        assert not fill.hidden_transform
        assert fill.old_universe_number == 5
        assert fill.old_transform_number == 3
        # test sparse fill
        cell = Cell("1 0 -1 fill=0:0 0:1 0:1 1 1 1")
        fill = cell.fill
        assert fill.old_universe_numbers[0, 0, 0] == 1
        assert fill.old_universe_numbers[0, 1, 1] == 0
        # test bad string
        with pytest.raises(ValueError):
            input = Input(["1 0 -1 fill=hi"], BlockType.CELL)
            cell = Cell(input)
            fill = cell.fill
        with pytest.raises(ValueError):
            input = Input(["1 0 -1 fill=1 (hi)"], BlockType.CELL)
            cell = Cell(input, jit_parse=False)
        # test negative universe
        with pytest.raises(ValueError):
            input = Input(["1 0 -1 fill=-5"], BlockType.CELL)
            cell = Cell(input)
            cell.fill
        with pytest.raises(ValueError):
            input = Input(["1 0 -1 fill=5 (-5)"], BlockType.CELL)
            cell = Cell(input, jit_parse=False)
        with pytest.raises(ValueError):
            input = Input(["1 0 -1 fill=5 1 0 0"], BlockType.CELL)
            cell = Cell(input)
            cell.fill

    @pytest.fixture
    def complicated_fill(self):
        input = Input(["1 0 -1 fill=0:1 0:1 0:1 1 2 3 4 5 6 7 8"], BlockType.CELL)
        cell = Cell(input)
        return cell.fill

    def test_complicated_lattice_fill_init(self, complicated_fill):
        fill = copy.deepcopy(complicated_fill)
        assert fill.universe is None
        assert fill.min_index[0] == 0
        assert fill.max_index[2] == 1
        answer = np.array([[[1, 2], [3, 4]], [[5, 6], [7, 8]]]).T
        assert (fill.old_universe_numbers == answer).all()

    @pytest.mark.parametrize(
        "input_str,expected_error",
        [
            ("1 0 -1 fill=0:1 0:1 0:1 hi", ValueError),  # "String universe"
            ("1 0 -1 fill=0:1 hi:1 0:1 hi", ValueError),  # "String index"
            ("1 0 -1 fill=0:1 0:1 0:1 -1", ValueError),  # "Negative universe"
            (
                "1 0 -1 fill=0:1 1:0 0:1 1 2 3 4 5 6 7 8",
                ValueError,
            ),  # "Inverted bounds"
            ("1 0 -1 fill=0:1 0:1.5 0:1 1 2 3 4 5 6 7 8", ValueError),  # "Float bounds"
        ],
    )
    def test_complicated_fill_init_error(self, input_str, expected_error):
        """Test the complicated fill init with various input errors."""
        with pytest.raises(expected_error):
            input = Input([input_str], BlockType.CELL)
            cell = Cell(input)
            fill = cell.fill

    def test_data_fill_init(self):
        input_obj = Input(["FiLl 1 2 3 4"], BlockType.DATA)
        fill = Fill(input_obj)
        answer = [1, 2, 3, 4]
        assert fill.old_universe_numbers == answer
        # jump
        input_obj = Input(["FiLl 1 2J 4"], BlockType.DATA)
        fill = Fill(input_obj)
        answer = [1, None, None, 4]
        assert fill.old_universe_numbers == answer
        # test negative universe
        with pytest.raises(MalformedInputError):
            input_obj = Input(["FiLl 1 -2 3 4"], BlockType.DATA)
            fill = Fill(input_obj, jit_parse=False)
        # test string universe
        with pytest.raises(MalformedInputError):
            input_obj = Input(["FiLl 1 foo"], BlockType.DATA)
            fill = Fill(input_obj, jit_parse=False)

    def test_fill_universe_setter(self):

        fill = copy.deepcopy(self.simple_fill)
        uni = montepy.Universe(6)
        fill.universe = uni
        assert fill.universe.number == uni.number
        assert fill.universes is None
        fill.universe = None
        assert fill.universe is None
        fill.universe = uni
        del fill.universe
        assert fill.universe is None
        with pytest.raises(TypeError):
            fill.universe = "hi"
        with pytest.raises(TypeError):
            fill.multiple_universes = "hi"
        fill.multiple_universes = True
        with pytest.raises(ValueError):
            fill.universe = uni

    def test_fill_universes_setter(self, complicated_fill):
        fill = copy.deepcopy(complicated_fill)
        uni = montepy.Universe(10)
        fill_array = np.array([[[uni, uni], [uni, uni]], [[uni, uni], [uni, uni]]])
        fill.universes = fill_array
        assert (fill.universes == fill_array).all()
        del fill.universes
        assert fill.universes is None
        with pytest.raises(TypeError):
            fill.universes = "hi"
        fill.multiple_universes = False

        with pytest.raises(TypeError):
            fill.universes = np.array([[["hi"]]])

        with pytest.raises(IllegalState):
            fill.universes = np.array([[[1]]])

        # Test setting universes with integer IDs when a problem is attached
        problem = montepy.MCNP_Problem("test")
        uni1 = montepy.Universe(1)
        problem.universes.append(uni1)
        cell = montepy.Cell(number=1)
        problem.cells.append(cell)
        cell.fill.universes = np.array([[[1, 0]]])
        assert cell.fill.universes[0, 0, 0] is uni1
        assert cell.fill.universes[0, 0, 1] is None

        # Test that it raises IllegalState when no problem is attached
        cell_no_problem = montepy.Cell(number=2)
        with pytest.raises(IllegalState):
            cell_no_problem.fill.universes = np.array([[[1]]])

        # Test that it raises KeyError for bad IDs
        with pytest.raises(KeyError):
            cell.fill.universes = np.array([[[999]]])

        # Test that it raises TypeError for wrong data type in array
        with pytest.raises(TypeError):
            cell.fill.universes = np.array([[["a", "b"]]])

        # Test setting universes to None
        cell.fill.universes = None
        assert cell.fill.universes is None
        assert cell.fill.multiple_universes is False
        assert cell.fill.universe is None

        # Test setting universes with Universe for 2D array
        fill.multiple_universes = True
        uni2 = montepy.Universe(2)
        fill_array_2d = np.array([[uni1, uni2], [uni2, uni1]])
        fill.universes = fill_array_2d
        assert fill.universes.shape == (2, 2, 1)
        assert fill.universes[0, 0, 0] is uni1
        assert fill.universes[1, 0, 0] is uni2
        del fill.universes

        # Test setting universes with Universe for 1D array
        fill.universes = np.array([uni1, uni2])
        assert fill.universes.shape == (2, 1, 1)
        assert fill.universes[0, 0, 0] is uni1
        assert fill.universes[1, 0, 0] is uni2
        del fill.universes

        # Test setting universe with Universe for 0D array
        fill.universes = np.array(uni1)
        assert fill.universes.shape == (1, 1, 1)
        assert fill.universes[0, 0, 0] is uni1
        del fill.universes

        # Test 4D array raises ValueError
        with pytest.raises(ValueError):
            fill.universes = np.zeros((2, 2, 2, 2), dtype=np.int32)

    def test_fill_str(self, complicated_fill):
        fill = copy.deepcopy(complicated_fill)
        output = str(fill)
        assert "Fill" in output
        output = repr(fill)
        assert "Fill" in output

    def test_fill_merge(self):
        input_obj = Input(["FiLl 1 2 3 4"], BlockType.DATA)
        fill1 = Fill(input_obj)
        fill2 = Fill(input_obj)
        with pytest.raises(MalformedInputError):
            fill1.merge(fill2)

    @given(
        indices=st.lists(st.integers(-(2**20), 2**20), min_size=3, max_size=3),
        width=st.lists(st.integers(1, 2**20), min_size=3, max_size=3),
    )
    def test_fill_index_setter(self, indices, width):
        fill = self.simple_fill.clone()
        fill.multiple_universes = True
        fill.min_index = indices
        end = np.array(indices) + np.array(width)
        fill.max_index = end
        assert fill.min_index == indices
        assert (fill.max_index == end).all()

    @pytest.mark.parametrize(
        "attr, value, expected_exc",
        [
            ("min_index", "hi", TypeError),
            ("max_index", "hi", TypeError),
            ("min_index", ["hi"], TypeError),
            ("max_index", ["hi"], TypeError),
            ("min_index", [1], ValueError),
            ("max_index", [1], ValueError),
        ],
    )
    def test_fill_index_bad_setter(self, attr, value, expected_exc):
        fill = self.simple_fill.clone()
        with pytest.raises(expected_exc):
            setattr(fill, attr, value)

    @given(
        universes=st.lists(st.integers(0, 1_000_000), min_size=1, max_size=10),
        y_len=st.integers(1, 10),
        z_len=st.integers(1, 10),
        fill_amount=st.floats(0.9, 1.0),
    )
    @pytest.mark.filterwarnings("ignore")
    def test_fill_multi_unis(self, universes, y_len, z_len, fill_amount):
        fill = self.simple_fill.clone()
        universes = np.array(
            [[[Universe(u) for u in universes]] * y_len]
            * (int(z_len * fill_amount) + 1)
        )
        fill.multiple_universes = True
        fill.universes = universes
        assert (fill.universes == universes).all()
        assert (fill.min_index == np.array([0, 0, 0])).all()
        assert (fill.max_index == np.array(universes.shape) - np.array([1, 1, 1])).all()
        self.verify_export(fill)

    def verify_export(self, fill):
        output = fill.format_for_mcnp_input((6, 3, 0))
        print(output)
        cell = montepy.Cell("1 0 -2 " + "\n".join(output))
        new_fill = cell.fill
        for attr in [
            "multiple_universes",
            "old_universe_numbers",
            "old_universe_number",
        ]:
            old_val = getattr(fill, attr)
            if "old" in attr:
                if attr.endswith("s"):
                    old_val = getattr(fill, "universes")
                    if old_val is not None:
                        numberer = np.vectorize(lambda u: u.number)
                        old_val = numberer(old_val)
                else:
                    old_val = getattr(fill, "universe")
                    if old_val is not None:
                        old_val = old_val.number
            new_val = getattr(new_fill, attr)
            print(attr, old_val, new_val)
            if isinstance(old_val, np.ndarray):
                assert (old_val == new_val).all()
            else:
                assert old_val == new_val


def test_cell_universe_nullify_no_problem():
    import montepy

    c = montepy.Cell()
    u = montepy.Universe(5)
    c.universe = u
    assert c.universe.number == 5
    c.universe = None
    assert c.universe is None


def test_cell_universe_delete_no_problem():
    import montepy

    c = montepy.Cell()
    u = montepy.Universe(5)
    c.universe = u
    assert c.universe.number == 5
    del c.universe
    assert c.universe is None


def test_cell_universe_setter_type_error():
    import montepy
    import pytest

    c = montepy.Cell()
    with pytest.raises(TypeError):
        c.universe = 5


def test_universe_soft_claim_single_cell():
    cell = Cell("3 0 -1", jit_parse=False)
    uni = Universe(9)
    uni.soft_claim(cell)
    assert cell.universe.number == 9


def test_universe_grab_cells_from_jit_parse_no_problem():
    uni = Universe(9)
    # not linked to any problem; should just return without raising.
    uni.grab_cells_from_jit_parse()


def test_universe_grab_cells_from_jit_parse_parked_value():
    in_str = """Test problem
1 0 -1 imp:n=1
2 0 1

1 SO 5.0
"""
    with io.StringIO(in_str) as fh:
        problem = montepy.read_input(fh, jit_parse=True)
    cell = problem.cells[1]
    assert hasattr(cell, "_not_parsed")
    # simulate a data-block universe assignment parked on the still-JIT
    # cell's universe modifier, without ever forcing a full parse.
    cell._universe._parked_value = syntax_node.ValueNode("5", int)
    uni = Universe(5)
    uni.link_to_problem(problem)
    uni.grab_cells_from_jit_parse()
    assert cell.universe.number == 5


def test_universe_renumber_updates_cell_universe_reference():
    in_str = """Test problem
1 0 -1 u=5 imp:n=1
2 0 1

1 SO 5.0
"""
    with io.StringIO(in_str) as fh:
        problem = montepy.read_input(fh, jit_parse=True)
    uni = problem.universes[5]
    cell = problem.cells[1]
    # rename before ever touching cell.universe, so the only way it can
    # still resolve to the right object afterward is via
    # NumberedObjectCollection.search_parent_objs_by_child using
    # Universe._parent_collections.
    uni.number = 8
    assert cell.universe is uni
    assert cell.universe.number == 8


INTERPOLATE_FILL_INPUT = """fill renumbering
1 0 -1 fill=2 imp:n=1
5 0 -2 u=5 lat=1 fill=0:3 0:0 0:0 1 2I 4 imp:n=1
11 0 -3 u=1 imp:n=1
21 0 -3 u=2 imp:n=1
31 0 -3 u=3 imp:n=1
41 0 -3 u=4 imp:n=1
99 0 1 imp:n=0

1 so 10
2 rpp -1 1 -1 1 -1 1
3 so 0.5

mode n
"""


def _read_interpolate_fill_problem():
    with io.StringIO(INTERPOLATE_FILL_INPUT) as fh:
        return montepy.read_input(fh)


def test_universe_renumber_updates_unlinked_fill():
    # Regression test for #1078: fill is never touched before renumbering.
    problem = _read_interpolate_fill_problem()
    problem.universes[2].number = 20
    assert 2 not in problem.universes.numbers
    with pytest.warns(LineExpansionWarning):
        output = problem.cells[1].format_for_mcnp_input(problem.mcnp_version)
    assert "fill=20" in output[0]
    assert problem.cells[1].fill.universe.number == 20


def test_universe_renumber_interpolate_fill():
    # Regression test for #1078: `1 2I 4` means universes 1 2 3 4.
    problem = _read_interpolate_fill_problem()
    problem.cells[5].fill.universes  # link the lattice fill before renumbering
    problem.universes[2].number = 20
    with pytest.warns(LineExpansionWarning):
        output = problem.cells[5].format_for_mcnp_input(problem.mcnp_version)
    assert "20" in "".join(output)
    assert "3.0" not in "".join(output)
    assert "2I" not in "".join(output)
    # the output must parse back to the same universes
    new_problem = montepy.read_input(
        io.StringIO(
            "\n".join(
                ["fill renumbering"]
                + output
                + ["11 0 -3 u=1 imp:n=1"]
                + ["21 0 -3 u=20 imp:n=1"]
                + ["31 0 -3 u=3 imp:n=1"]
                + ["41 0 -3 u=4 imp:n=1"]
                + ["", "2 rpp -1 1 -1 1 -1 1", "3 so 0.5", "", "mode n", ""]
            )
        )
    )
    unis = new_problem.cells[5].fill.universes
    assert [u.number for u in unis[:, 0, 0]] == [1, 20, 3, 4]


@pytest.mark.parametrize(
    "fill, size, old_number, expected",
    [
        # interpolate
        ("1 2I 4", 4, 1, [20, 2, 3, 4]),
        ("1 2I 4", 4, 3, [1, 2, 20, 4]),
        ("1 2I 4", 4, 4, [1, 2, 3, 20]),
        # repeat
        ("1 2R 4", 4, 1, [20, 20, 20, 4]),
        ("1 2R 4", 4, 4, [1, 1, 1, 20]),
        ("1 2R 4", 4, 3, [1, 1, 1, 4]),
        ("1 2 2R 4", 4, 2, [1, 20, 20, 20]),
        # multiply: 1 2M is 1 2
        ("1 2M 4", 3, 1, [20, 2, 4]),
        ("1 2M 4", 3, 2, [1, 20, 4]),
        ("1 2M 4", 3, 4, [1, 2, 20]),
        ("2 2M 2", 3, 2, [20, 4, 20]),
    ],
)
def test_universe_renumber_fill_shortcuts_round_trip(fill, size, old_number, expected):
    # Regression test for #1078: the output must be valid MCNP, and parse back
    # to the right universes.
    def make_input(fill_str, numbers):
        cells = "\n".join(f"{10 + n} 0 -3 u={n} imp:n=1" for n in numbers)
        return (
            "fill renumbering\n"
            f"5 0 -2 u=50 lat=1 fill=0:{size - 1} 0:0 0:0 {fill_str} imp:n=1\n"
            f"{cells}\n\n"
            "2 rpp -1 1 -1 1 -1 1\n3 so 0.5\n\nmode n\n"
        )

    with io.StringIO(make_input(fill, [1, 2, 3, 4])) as fh:
        problem = montepy.read_input(fh)
    problem.cells[5].fill.universes  # link the fill before renumbering
    problem.universes[old_number].number = 20
    with warnings.catch_warnings():
        warnings.simplefilter("ignore", LineExpansionWarning)
        output = problem.cells[5].format_for_mcnp_input(problem.mcnp_version)
    fill_str = " ".join(output).split("0:0 0:0")[1].split("imp")[0].strip()
    assert "." not in fill_str
    with io.StringIO(make_input(fill_str, sorted(set(expected) | {0}))) as fh:
        new_problem = montepy.read_input(fh)
    unis = new_problem.cells[5].fill.universes
    assert [u.number for u in unis[:, 0, 0]] == expected


@pytest.mark.parametrize("in_str", ["fill 1 1.5 2", "fill 1 -3"])
def test_fill_data_block_bad_universe(in_str):
    with pytest.raises(MalformedInputError):
        Fill(Input([in_str], BlockType.DATA), jit_parse=False)


@pytest.mark.parametrize("universes", ["1.5 2", "-1 2"])
def test_fill_matrix_bad_universe(universes):
    in_str = f"""fill bad universes
1 0 -1 lat=1 fill=0:1 0:0 0:0 {universes} imp:n=1

1 so 5

mode n
"""
    with io.StringIO(in_str) as fh:
        problem = montepy.read_input(fh)
    with pytest.raises(ValueError):
        problem.cells[1].fill.universes


def test_universe_data_block_shortcut_tokens():
    # the values an interpolate makes must be written as ints
    universe = UniverseInput(Input(["u 1 2I 4 0"], BlockType.DATA), jit_parse=False)
    tokens = [node.token for node in universe._old_numbers]
    assert tokens == ["1", "2", "3", "4", "0"]


def test_universe_data_block_bad_universe():
    with pytest.raises(MalformedInputError):
        UniverseInput(Input(["u 1 1.5"], BlockType.DATA), jit_parse=False)


def test_lattice_data_block_reparse():
    lattice = LatticeInput(Input(["lat 1 2"], BlockType.DATA), jit_parse=False)
    lattice._parse_data_tree()
    assert [node.value for node in lattice._lattice] == [
        LatticeType(1),
        LatticeType(2),
    ]
