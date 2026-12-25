# Copyright 2024, Battelle Energy Alliance, LLC All Rights Reserved.
import pytest

import montepy
from montepy.mcnp_problem import MCNP_Problem


@pytest.fixture(scope="module")
def problem_path():
    return "tests/inputs/test.imcnp"


@pytest.fixture(scope="module")
def problem(problem_path):
    return MCNP_Problem(problem_path)


def test_problem_init(problem, problem_path):
    assert isinstance(
        problem.input_file, montepy.input_parser.input_file.MCNP_InputFile
    )
    assert problem.input_file.path == problem_path
    assert problem.input_file.name == problem_path
    assert problem.mcnp_version == (6, 3, 0)


def test_problem_str(problem, problem_path):
    assert f"MCNP problem for: {problem_path}" in str(problem)


def test_problem_repr(problem, problem_path):
    assert repr(problem) == "MCNP_Problem('tests/inputs/test.imcnp')"


def test_problem_write_type(problem):
    unwritable = object()
    with pytest.raises(TypeError):
        problem.write_problem(unwritable)


def test_problem_clone(problem):
    problem.parse_input()
    new_problem = problem.clone()
    for collection in {"cells", "surfaces", "materials"}:
        for old_obj, new_obj in zip(
            getattr(problem, collection), getattr(new_problem, collection)
        ):
            assert old_obj is not new_obj
            assert new_obj._problem is new_problem


def test_blank_parse():
    problem = MCNP_Problem()
    problem.parse_input()


def test_surfaces_setter(problem):
    surfs = montepy.Surfaces()
    problem.surfaces = surfs
    assert problem.surfaces is surfs
    assert problem.surfaces._problem is problem
    problem.surfaces = []
    assert len(problem.surfaces) == 0


def test_problem_full_parse():
    problem = montepy.read_input("tests/inputs/test.imcnp", jit_parse=True)
    assert all(not cell.fully_parsed for cell in problem.cells)
    problem.full_parse()
    assert all(cell.fully_parsed for cell in problem.cells)
    assert all(surface.fully_parsed for surface in problem.surfaces)
    assert all(
        getattr(data_input, "fully_parsed", True) for data_input in problem.data_inputs
    )


import io as _io
import warnings as _warnings
from types import SimpleNamespace as _NS

from montepy.exceptions import LineExpansionWarning as _LineExpansionWarning

_MESSAGE_TEXT = "MESSAGE: hello there\n\nt\n1 0 -1\n\n1 SO 5\n\nMODE N\n"


def _problem_from(text=_MESSAGE_TEXT):
    return montepy.read_input(_io.StringIO(text))


def test_problem_message_and_title_are_exposed():
    problem = _problem_from()
    assert problem.message is not None
    assert problem.title.title.endswith("t") or "t" in str(problem.title)


def test_problem_title_setter_renames_title():
    problem = _problem_from()
    problem.title = "renamed"
    assert "renamed" in str(problem.title)


def test_problem_set_mode_changes_particles():
    problem = _problem_from()
    problem.set_mode("n p")
    assert {p.name for p in problem.mode.particles} == {"NEUTRON", "PHOTON"}


def test_problem_mcnp_version_setter_rejects_old_versions():
    problem = _problem_from()
    problem.mcnp_version = (6, 2, 0)
    assert problem.mcnp_version == (6, 2, 0)
    with pytest.raises(ValueError, match="not supported"):
        problem.mcnp_version = (5, 0, 0)


def test_problem_write_writes_message_block_to_stream():
    problem = _problem_from()
    buffer = _io.StringIO()
    problem.write_problem(buffer)
    assert buffer.getvalue().startswith("MESSAGE: hello there")


def test_problem_write_problem_to_path_and_overwrite(tmp_path):
    problem = _problem_from()
    path = tmp_path / "out.imcnp"
    problem.write_problem(str(path))
    assert path.exists()
    with pytest.raises(FileExistsError):
        problem.write_problem(str(path))
    problem.write_problem(str(path), overwrite=True)
    assert "MESSAGE" in path.read_text()


def test_problem_write_to_file_delegates_to_path(tmp_path):
    problem = _problem_from()
    path = tmp_path / "via_write_to_file.imcnp"
    problem.write_to_file(str(path))
    assert path.exists()


def test_problem_write_rejects_bad_destination():
    with pytest.raises(TypeError, match="not of type"):
        _problem_from().write_problem(42)


def test_handle_warnings_reports_line_expansion_with_olds_and_news():
    problem = _problem_from()
    record = _NS(
        message=_NS(olds=[1.0, 2.0], news=[3.0, 4.0]),
        lineno=5,
        path="model.imcnp",
        lines=["IMP:N 3 4"],
    )
    with pytest.warns(_LineExpansionWarning, match="old values") as caught:
        problem._handle_warnings([record])
    assert "model.imcnp" in str(caught[0].message)


def test_handle_warnings_without_olds_reports_new_lines_only():
    problem = _problem_from()
    record = _NS(message=object(), lineno=2, path="m.imcnp", lines=["1 0 -1"])
    with pytest.warns(_LineExpansionWarning, match="The new input is"):
        problem._handle_warnings([record])


def test_remove_duplicate_surfaces_keeps_first_and_repoints_cells():
    problem = montepy.read_input(
        _io.StringIO("t\n1 0 -1\n2 0 -2\n\n1 SO 5\n2 SO 5\n\nMODE N\n")
    )
    problem.remove_duplicate_surfaces(1e-6)
    assert [s.number for s in problem.surfaces] == [1]
    assert [[s.number for s in c.surfaces] for c in problem.cells] == [[1], [1]]


def test_problem_survives_pickle_round_trip():
    import pickle

    problem = _problem_from()
    restored = pickle.loads(pickle.dumps(problem))
    assert len(restored.cells) == len(problem.cells)
    assert restored.mode.particles == problem.mode.particles


def test_problem_materials_setter_accepts_list():
    problem = montepy.MCNP_Problem("")
    material = montepy.Material()
    material.number = 5
    material.add_nuclide(montepy.Nuclide("1001.80c"), 1.0)
    problem.materials = [material]
    assert [m.number for m in problem.materials] == [5]


def test_problem_cells_setter_replaces_cells():
    problem = _problem_from()
    problem.cells = []
    assert len(problem.cells) == 0


def test_problem_original_inputs_is_read_only_reference():
    problem = _problem_from()
    assert isinstance(problem.original_inputs, list)
    assert len(problem.original_inputs) > 0


def _empty_problem():
    problem = montepy.MCNP_Problem("")
    problem.surfaces.append(montepy.Surface("1 SO 5"))
    return problem


def test_parse_surface_string_is_appended_to_surfaces():
    problem = _empty_problem()
    surface = problem.parse("3 SO 2")
    assert isinstance(surface, montepy.surfaces.surface.Surface)
    assert 3 in [s.number for s in problem.surfaces]


def test_parse_cell_string_is_appended_to_cells():
    problem = _empty_problem()
    cell = problem.parse("3 0 -1")
    assert isinstance(cell, montepy.Cell)
    assert 3 in [c.number for c in problem.cells]


def test_parse_material_string_is_appended_to_materials():
    problem = _empty_problem()
    material = problem.parse("M5 1001.80c 1.0")
    assert isinstance(material, montepy.Material)
    assert 5 in [m.number for m in problem.materials]
    assert material in problem.data_inputs


def test_parse_transform_string_is_appended_to_transforms():
    problem = _empty_problem()
    transform_input = problem.parse("TR4 0 0 0 1 0 0 0 1 0 0 0 1")
    assert isinstance(transform_input, montepy.data_inputs.transform.Transform)
    assert transform_input in problem.data_inputs


def test_parse_with_append_false_does_not_add_object():
    problem = _empty_problem()
    before = len(problem.cells)
    problem.parse("3 0 -1", append=False)
    assert len(problem.cells) == before


def test_parse_invalid_string_raises_parsing_error():
    problem = _empty_problem()
    with pytest.raises(montepy.exceptions.ParsingError):
        problem.parse("this is not mcnp")


def test_whole_problem_write_reports_expanded_fill_line():
    import numpy as np

    problem = _problem_from("t\n1 0 -1\n\n1 SO 5\n\nMODE N\n")
    universes = [montepy.Universe(n) for n in range(300)]
    problem.cells[1].fill.universes = np.array([[universes]])
    buffer = _io.StringIO()
    with pytest.warns(_LineExpansionWarning):
        problem.write_problem(buffer)
    assert "1 0 -1" in buffer.getvalue()
