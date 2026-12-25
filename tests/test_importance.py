# Copyright 2024, Battelle Energy Alliance, LLC All Rights Reserved.
import montepy
import os
import io
from pathlib import Path
import pytest
from montepy.cell import Cell
from montepy.particle import Particle
from montepy.data_inputs.importance import Importance
from montepy.exceptions import *
from montepy.input_parser import mcnp_input, block_type


class TestImportance:
    default_test_input_path = os.path.join("tests", "inputs")

    @pytest.mark.parametrize(
        "in_str, expected, error",
        [
            # Valid cases
            (
                "1 0 -1 IMP:N,P=1",
                {
                    "neutron": 1.0,
                    "photon": 1.0,
                    "all": None,
                    "alpha_particle": 1.0,
                    "in_cell_block": True,
                },
                None,
            ),
            (
                "1 0 -1 IMP:E=1 IMP:H=1",
                {"electron": 1.0, "proton": 1.0},
                None,
            ),
            (
                "1 0 -1",
                {"neutron": 1.0},
                None,
            ),  # default neutron importance when nothing is set
            # Error cases
            ("1 0 -1 IMP:N,P=h", None, ValueError),  # non-numeric value
            ("1 0 -1 IMP:N,P=-2", None, ValueError),  # negative value
            ("1 0 -1 IMP:N,xx=2", None, ParsingError),  # invalid particle type
        ],
    )
    def test_importance_parsing_from_cell(self, in_str, expected, error):
        """Test importance parsing from cell input string."""
        if error is not None:
            with pytest.raises(error):
                montepy.Cell(in_str, jit_parse=False)
        else:
            cell = montepy.Cell(in_str)
            for attr, value in expected.items():
                actual = getattr(cell.importance, attr)
                assert actual == pytest.approx(
                    value
                ), f"Expected {attr}={value}, got {actual}"

    @pytest.mark.parametrize(
        "in_str, expected_values",
        [
            (
                "IMP:N,P 1 0",
                {
                    Particle.NEUTRON: [1.0, 0.0],
                    Particle.PHOTON: [1.0, 0.0],
                },
            ),
            (
                "IMP:N,P,E 1 0 2",
                {
                    Particle.NEUTRON: [1.0, 0.0, 2.0],
                    Particle.PHOTON: [1.0, 0.0, 2.0],
                    Particle.ELECTRON: [1.0, 0.0, 2.0],
                },
            ),
        ],
    )
    def test_importance_init_data_valid(self, in_str, expected_values):
        """Test importance data initialization for multiple particles."""
        imp = Importance(in_str, jit_parse=False)
        for particle, value in expected_values.items():
            actual = [val.value for val in imp._particle_importances[particle]["data"]]
            assert actual == pytest.approx(
                value
            ), f"For {particle.name}, expected {value}, got {actual}"

    @pytest.mark.parametrize(
        "in_str, kwargs, expected_exception",
        [
            ("IMP:N,P 1 h", {}, ValueError),  # non-numeric importance
            ("IMP:N,P 1 -2", {}, ValueError),  # negative importance
            ("IMP:N,P 1 2", {"in_cell_block": 1}, TypeError),  # bad in_cell_block type
            ("IMP:N,P 1 2", {"key": 1}, TypeError),  # bad key type
            ("IMP:N,P 1 2", {"value": 1}, TypeError),  # bad value type
            ("IMP:N,zz 1 2", {}, ParsingError),  # invalid particle type
        ],
    )
    def test_importance_init_data_invalid(self, in_str, kwargs, expected_exception):
        """Test invalid importance data initialization."""
        with pytest.raises(expected_exception):
            imp = Importance(in_str, **kwargs, jit_parse=False)

    @pytest.fixture
    def cell_with_importance(self):
        """
        Fixture providing a cell with importance assignments and block_type.BlockType.CELL
        """
        return montepy.Cell("1 0 -1 IMP:N,P=1")

    @pytest.fixture
    def empty_cell(self):
        return montepy.Cell("1 0 -1")

    @pytest.fixture
    def problem(_):
        problem = montepy.MCNP_Problem()
        problem.parse("1 so 5")
        return problem

    @pytest.fixture
    def test_importance_values(self):
        return {
            Particle.NEUTRON: 2.5,
            Particle.PHOTON: 3.5,
            Particle.ALPHA_PARTICLE: 1.5,
            Particle.ELECTRON: 4.5,
        }

    def test_str_repr_parsed_cells(self, cell_with_importance):
        """
        Test string and repr representations return types are corect.

        Args:
            parsed_cell: Fixture providing a cell with importance assignments
        """
        imp = cell_with_importance.importance
        s = str(imp)
        r = repr(imp)
        ms = imp.mcnp_str()
        # Verify the string outputs are of type str
        assert isinstance(s, str)
        assert isinstance(r, str)
        assert isinstance(ms, str)

    def test_str_repr_empty_importance(self):
        """
        Test string and repr representations of an empty importance object.
        Should return appropriate messages indicating the object is empty.
        """
        imp = Importance()
        s = str(imp)
        r = repr(imp)
        # Assuming an empty Importance should have this specific string.
        assert s == "Importance"
        # For repr, we simply check that it indicates the object is empty.
        assert "Importance(" in r

    def test_importance_iter_getter_in(self, cell_with_importance):
        cell = cell_with_importance
        imp = cell.importance
        particles = [
            Particle.NEUTRON,
            Particle.PHOTON,
        ]
        for particle in imp:
            assert particle in particles
            assert imp[particle] == pytest.approx(1.0)
        for part in imp.keys():
            assert particle in particles
        assert set(imp.keys()) == set(particles)
        for val in imp.values():
            assert val == pytest.approx(1.0)
        assert len(list(imp.values())) == len(particles)
        for part, val in imp.items():
            assert particle in particles
            assert val == pytest.approx(1.0)
        assert len(list(imp.items())) == len(particles)
        for particle in particles:
            assert particle in imp
        with pytest.raises(TypeError):
            imp["hi"]

    def test_importance_all_setter(self, cell_with_importance, problem):
        """
        Test the 'all' setter for importance values.

        Args:
            parsed_cells: Fixture providing cells with importance assignments
        """
        cell = cell_with_importance
        problem.mode.add(Particle.NEUTRON)
        problem.mode.add(Particle.PHOTON)
        imp = cell.importance
        cell.link_to_problem(problem)
        imp.all = 2.0
        assert imp.neutron == pytest.approx(2.0)
        assert imp.photon == pytest.approx(2.0)
        # try wrong type
        with pytest.raises(TypeError):
            imp.all = "h"
        # try negative type
        with pytest.raises(ValueError):
            imp.all = -2.0

    def test_importance_setter(self, cell_with_importance, test_importance_values):
        """
        Test setting individual particle importance values.

        Args:
            parsed_cells: Fixture providing cells with importance assignments
        """
        cell = cell_with_importance
        # Test setting first value from test values
        particle, value = next(iter(test_importance_values.items()))
        cell.importance[particle] = value
        assert cell.importance[particle] == pytest.approx(value)

        cell.importance.neutron = 2.5
        assert cell.importance.neutron == pytest.approx(2.5)
        problem = montepy.mcnp_problem.MCNP_Problem("foo")
        problem.parse("1 so 5")
        # test problem mode enforcement
        cell.link_to_problem(problem)
        with pytest.warns(ParticleTypeNotInProblem):
            cell.importance.photon = 1.0
        problem.mode.add("n")
        # test wrong type
        with pytest.raises(TypeError):
            cell.importance.neutron = "h"
        # test negative
        with pytest.raises(ValueError):
            cell.importance.neutron = -0.5

        cell.importance[Particle.NEUTRON] = 3
        assert cell.importance.neutron == pytest.approx(3.0)
        with pytest.raises(TypeError):
            cell.importance[""] = 5
        with pytest.raises(TypeError):
            cell.importance[Particle.NEUTRON] = ""
        with pytest.raises(ValueError):
            cell.importance[Particle.NEUTRON] = -1.0

    def test_importance_deleter(self, cell_with_importance):
        """
        Test deletion of importance values.

        Args:
            parsed_cells: Fixture providing cells with importance assignments
        """
        cell = cell_with_importance
        del cell.importance.neutron
        assert cell.importance.neutron == pytest.approx(1.0)
        del cell.importance[Particle.PHOTON]
        assert cell.importance.photon == pytest.approx(1.0)
        with pytest.raises(TypeError):
            del cell.importance[""]

    def test_importance_merge(self, cell_with_importance):
        """
        Test merging of importance objects.
        Verifies proper combination of importance data and proper error handling.
        """
        imp1 = Importance("IMP:N,P 1 0", jit_parse=False)  # Updated initialization
        imp2 = Importance("IMP:E 0 0", jit_parse=False)  # Updated initialization
        imp1.merge(imp2)

        assert [
            val.value for val in imp1._particle_importances[Particle.NEUTRON]["data"]
        ] == pytest.approx([1.0, 0.0])
        assert [
            val.value for val in imp1._particle_importances[Particle.ELECTRON]["data"]
        ] == pytest.approx([0.0, 0.0])
        # test bad type
        with pytest.raises(TypeError):
            imp1.merge("hi")
        # test bad block type
        with pytest.raises(ValueError):
            imp1.merge(cell_with_importance.importance)
        in_str = "IMP:P 0 0"
        imp2 = Importance(in_str)
        with pytest.raises(MalformedInputError):
            imp1.merge(imp2)

    def test_importance_merge_self_still_jit(self):
        # self still JIT, other already fully parsed: merge must fully
        # parse self first before merging other in.
        imp1 = Importance("IMP:N,P 1 0")
        imp2 = Importance("IMP:E 0 0", jit_parse=False)
        assert not imp1.fully_parsed
        imp1.merge(imp2)
        assert imp1.fully_parsed
        assert Particle.ELECTRON in imp1

    def test_importance_merge_defers_when_both_jit(self):
        # both self and other still JIT: merge is deferred onto _inputs
        # rather than forcing a parse, and _original_lines() surfaces the
        # queued input's raw lines alongside self's own.
        imp1 = Importance("IMP:N 1")
        imp2 = Importance("IMP:P 1")
        imp1.merge(imp2)
        assert imp1._inputs == [imp2]
        assert imp1._original_lines() == ["IMP:N 1", "IMP:P 1"]

    def test_importance_format_skips_untracked_combo_particle(self):
        # a particle listed in _part_combos that isn't actually tracked in
        # _particle_importances (e.g. because it was filtered out
        # elsewhere) must be skipped, not raise a KeyError.
        cell = Cell("1 0 -1 imp:n=1", jit_parse=False)
        imp = cell.importance
        imp._part_combos = [{Particle.NEUTRON, Particle.PHOTON}]
        assert imp._format_tree() == "imp:n=1"

    def test_redundant_importance(self):
        with pytest.raises(MalformedInputError):
            montepy.read_input(
                os.path.join(self.default_test_input_path, "test_imp_redundant.imcnp"),
                jit_parse=False,
            )

    def test_default_importance_not_implemented(self):
        prob = montepy.read_input(
            os.path.join(self.default_test_input_path, "test_not_imp.imcnp")
        )
        prob.print_in_data_block["imp"] = True
        with pytest.raises(NotImplementedError):
            prob.write_problem(io.StringIO())

    def test_default_cell_importance(self):
        """Test that new cells have default importance of 1.0 (Issue #735)"""
        cell = montepy.Cell()
        assert cell.importance.neutron == 1.0


_IMP_BASE = "t\n1 0 -1\n2 0 1\n3 0 -2\n\n1 SO 5\n2 SO 9\n\n"


def _read_imp(text):
    return montepy.read_input(io.StringIO(text), jit_parse=False)


def test_cell_importance_has_information_only_when_set():
    problem = _read_imp(_IMP_BASE + "MODE N\n")
    assert problem.cells[1].importance.has_information is False
    problem.cells[1].importance.neutron = 0.5
    assert problem.cells[1].importance.has_information is True


def test_combined_particle_data_applies_to_each_cell():
    problem = _read_imp(_IMP_BASE + "IMP:N,P 1 2 3\nMODE N P\n")
    assert [(c.importance.neutron, c.importance.photon) for c in problem.cells] == [
        (1.0, 1.0),
        (2.0, 2.0),
        (3.0, 3.0),
    ]


def test_data_block_importance_edit_is_written_and_reread():
    problem = _read_imp(_IMP_BASE + "IMP:N 1 2 3\nIMP:P 1 1 4\nMODE N P\n")
    problem.cells[2].importance.neutron = 4
    problem.cells[1].importance.photon = 7
    buffer = io.StringIO()
    problem.write_problem(buffer)
    assert "IMP:P 7 1 4" in buffer.getvalue()
    reread = _read_imp(buffer.getvalue())
    assert [(c.importance.neutron, c.importance.photon) for c in reread.cells] == [
        (1.0, 7.0),
        (4.0, 1.0),
        (3.0, 4.0),
    ]


def test_data_block_importance_all_and_item_setters():
    problem = _read_imp(_IMP_BASE + "IMP:N 1 2 3\nIMP:P 1 1 4\nMODE N P\n")
    importance = next(
        d for d in problem.data_inputs if type(d).__name__ == "Importance"
    )
    importance.all = 0.5
    assert [importance[p] for p in importance] == [0.5, 0.5]
    importance[montepy.Particle.PHOTON] = 2
    assert importance[montepy.Particle.PHOTON] == 2


def test_cell_importance_all_setter_sets_every_problem_particle():
    cell = _read_imp(_IMP_BASE + "IMP:N 1 2 3 $ note\nIMP:P 1 1 1\nMODE N P\n").cells[1]
    cell.importance.all = 3
    assert cell.importance.neutron == 3
    assert cell.importance.photon == 3


def test_importance_for_particle_outside_mode_warns():
    problem = _read_imp(_IMP_BASE + "IMP:N 1 2 3\nMODE N\n")
    importance = next(
        d for d in problem.data_inputs if type(d).__name__ == "Importance"
    )
    with pytest.warns(montepy.exceptions.ParticleTypeNotInProblem):
        importance[montepy.Particle.PHOTON]


@pytest.mark.parametrize("jit_parse", [False, True])
@pytest.mark.parametrize(
    "block, expected_tail",
    [
        ("IMP:N 1 2 3 $ note\nMODE N\n", ["IMP:N 1 5 3 $ note", "MODE N"]),
        (
            "IMP:N 1 2 3\nIMP:P 1 1 4 $ note\nMODE N P\n",
            ["IMP:N 1 5 3", "IMP:P 1 1 4 $ note", "MODE N P"],
        ),
        (
            "IMP:N 1 2 3\nc about mode\nMODE N\n",
            ["IMP:N 1 5 3", "c about mode", "MODE N"],
        ),
    ],
)
def test_data_block_comments_stay_with_their_inputs_on_write(
    block, expected_tail, jit_parse
):
    problem = montepy.read_input(io.StringIO(_IMP_BASE + block), jit_parse=jit_parse)
    if jit_parse:
        problem.cells[1].importance.neutron
    problem.cells[2].importance.neutron = 5
    buffer = io.StringIO()
    problem.write_problem(buffer)
    assert buffer.getvalue().splitlines()[-len(expected_tail) :] == expected_tail


def test_combined_importance_split_is_written_and_reread():
    problem = _read_imp(_IMP_BASE + "IMP:N,P 1 2 3\nMODE N P\n")
    problem.cells[1].importance.neutron = 5
    buffer = io.StringIO()
    problem.write_problem(buffer)
    assert buffer.getvalue().splitlines()[-3:] == [
        "IMP:N 5 2 3",
        "IMP:P 1 2 3",
        "MODE N P",
    ]
    reread = _read_imp(buffer.getvalue())
    assert [(c.importance.neutron, c.importance.photon) for c in reread.cells] == [
        (5.0, 1.0),
        (2.0, 2.0),
        (3.0, 3.0),
    ]


def test_particle_classifiers_keep_input_order():
    problem = _read_imp(_IMP_BASE + "IMP:P,N 1 2 3\nMODE N P\n")
    importance = next(
        d for d in problem.data_inputs if type(d).__name__ == "Importance"
    )
    assert importance.particle_classifiers == [
        montepy.Particle.PHOTON,
        montepy.Particle.NEUTRON,
    ]


def test_combined_importance_stays_combined_when_values_match():
    problem = _read_imp(_IMP_BASE + "IMP:N,P 1 2 3\nMODE N P\n")
    for cell in problem.cells:
        cell.importance.neutron = 5
        cell.importance.photon = 5
    buffer = io.StringIO()
    problem.write_problem(buffer)
    assert "IMP:N,P 5 5 5" in buffer.getvalue()


def test_new_particle_importance_is_written_to_data_block():
    problem = _read_imp(_IMP_BASE + "IMP:N 1 2 3\nMODE N P\n")
    for cell in problem.cells:
        cell.importance.photon = 2
    buffer = io.StringIO()
    problem.write_problem(buffer)
    assert "imp:p 2.0 2.0 2.0" in buffer.getvalue().lower()


def test_cell_importance_fills_missing_problem_particle_with_default():
    problem = _read_imp(
        "t\n1 0 -1 imp:n=2\n2 0 1 imp:n=1\n\n1 SO 5\n2 SO 9\n\nMODE N P\n"
    )
    assert problem.cells[1].mcnp_str().split() == [
        "1",
        "0",
        "-1",
        "imp:n=2",
        "imp:p=1.0",
    ]


def test_cell_importance_edit_for_missing_particle_is_written():
    problem = _read_imp(
        "t\n1 0 -1 imp:n=2\n2 0 1 imp:n=1\n\n1 SO 5\n2 SO 9\n\nMODE N P\n"
    )
    problem.cells[1].importance.photon = 3
    assert "imp:p=3.0" in problem.cells[1].mcnp_str()


def test_data_importance_trailing_comment_deletion_keeps_values():
    problem = _read_imp(_IMP_BASE + "IMP:N 1 2 3 $ note\nMODE N\n")
    importance = next(
        d for d in problem.data_inputs if type(d).__name__ == "Importance"
    )
    importance._delete_trailing_comment()
    assert [problem.cells[i].importance.neutron for i in (1, 2, 3)] == [1.0, 2.0, 3.0]


def test_data_importance_clear_data_removes_particles_only_in_data_block():
    problem = _read_imp(_IMP_BASE + "IMP:N 1 2 3\nMODE N\n")
    importance = next(
        d for d in problem.data_inputs if type(d).__name__ == "Importance"
    )
    importance._clear_data()
    assert list(importance) == []
    cell_importance = problem.cells[1].importance
    cell_importance._clear_data()
    assert cell_importance.neutron == 1.0
