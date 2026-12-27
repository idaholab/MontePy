# Copyright 2026, Battelle Energy Alliance, LLC All Rights Reserved.
from numbers import Real

import numpy as np
import pytest
from beartype.vale import Is

import montepy
import montepy.types as ty
from montepy.utilities import beartype


@pytest.mark.parametrize(
    "hint, good, bad, error",
    [
        (ty.ListOfInts, [-1, 0, 1], "a", TypeError),
        (ty.ListOfPositiveInts, [1, 2], 0, ValueError),
        (ty.ListOfNegativeInts, [-1, -2], 0, ValueError),
        (ty.ListOfNonNegativeInts, [0, 1], -1, ValueError),
        (ty.ListOfReals, [-1.5, 0, 1.5], "a", TypeError),
        (ty.ListOfPositiveReals, [0.5, 2], 0.0, ValueError),
        (ty.ListOfNegativeReals, [-0.5, -2], 0.0, ValueError),
        (ty.ListOfNonNegativeReals, [0.0, 1.5], -1.0, ValueError),
    ],
)
def test_list_types_check_every_item(hint, good, bad, error):
    @beartype
    def func(values: hint):
        pass

    func(good)
    # beartype alone only samples one item, so a long list would usually pass
    values = good * 50 + [bad]
    with pytest.raises(error, match=str(len(values) - 1)):
        func(values)


def test_every_does_not_use_up_iterators():
    @beartype
    def func(values: ty.Annotated[ty.Iterable[int], ty.every(int)]):
        return list(values)

    assert func(i for i in range(3)) == [0, 1, 2]


def test_setting_cells_from_generator():
    problem = montepy.read_input("tests/inputs/test.imcnp")
    numbers = list(problem.cells.numbers)
    problem.cells = (cell for cell in list(problem.cells))
    assert list(problem.cells.numbers) == numbers


def test_set_equal_importance_with_generator():
    problem = montepy.read_input("tests/inputs/test.imcnp")
    vacuum = next(iter(problem.cells))
    problem.cells.set_equal_importance(0.5, (c for c in [vacuum]))
    assert vacuum.importance.neutron == 0.0


def test_extend_with_generator():
    cells = montepy.Cells()
    cells.extend(montepy.Cell(number=number) for number in (1, 2, 3))
    assert list(cells.numbers) == [1, 2, 3]


def test_collection_init_with_generator():
    cells = montepy.Cells(montepy.Cell(number=number) for number in (1, 2))
    assert len(cells) == 2
    assert list(cells.numbers) == [1, 2]


def test_setting_mode_with_generator():
    mode = montepy.data_inputs.mode.Mode()
    mode.set(particle for particle in [montepy.Particle.PHOTON])
    assert montepy.Particle.PHOTON in mode


def test_non_positive():
    @beartype
    def func(value: ty.Annotated[Real, Is[ty.non_positive]]):
        pass

    func(0)
    with pytest.raises(ValueError, match="must be non-positive"):
        func(1)


def test_greater_than_or_equal():
    @beartype
    def func(value: ty.Annotated[Real, Is[ty.greater_than(5, equality=True)]]):
        pass

    func(5)
    with pytest.raises(ValueError, match="greater than or equal to 5"):
        func(4)


# every() does not check the items of a generator, so these are checked by hand
@pytest.mark.parametrize(
    "func, message",
    [
        (montepy.Cells, "only numbered objects"),
        (montepy.Universe(1).claim, "only Cells"),
    ],
)
def test_bad_item_from_generator(func, message):
    with pytest.raises(TypeError, match=message):
        func(item for item in ["a"])


def test_bad_fill_universe_array():
    cell = montepy.Cell()
    with pytest.raises(TypeError, match="only Universes or integers"):
        cell.fill.universes = np.array(["a"], dtype=object)


def test_greater_than():
    @beartype
    def func(value: ty.Annotated[Real, Is[ty.greater_than(5)]]):
        pass

    func(6)
    with pytest.raises(ValueError, match="greater than 5"):
        func(5)
