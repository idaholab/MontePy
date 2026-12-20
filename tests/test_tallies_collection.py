# Copyright 2026, Battelle Energy Alliance, LLC All Rights Reserved.
"""Tests for the Tallies collection, its linking base class, and tally units."""

import types

import pytest

import montepy
from montepy.data_inputs.tally_modifier import TallyModifier
from montepy.data_inputs.tally_multiplier import TallyMultiplier
from montepy.data_inputs.tally_type import TallyType, TallyUnits, TallyUnitsDimension
from montepy.exceptions import MalformedInputError
from montepy.numbered_object_collection import (
    NumberedDataObjectCollection,
    NumberedDataWithLinksObjectCollection,
)
from montepy.tallies import Tallies


class TestTalliesStep:
    @pytest.mark.parametrize("step", [0, -10, 3, 15])
    def test_rejects_bad_step(self, step):
        # Regression test: the step setter only checked for a multiple of 10,
        # so 0 and negative steps were accepted.
        tallies = Tallies()
        with pytest.raises(ValueError):
            tallies.step = step
        assert tallies.step == 10

    def test_accepts_multiple_of_10(self):
        tallies = Tallies()
        tallies.step = 20
        assert tallies.step == 20

    def test_parent_step_is_unchanged(self):
        assert Tallies.step is not NumberedDataObjectCollection.step
        materials = montepy.Materials()
        materials.step = 3
        assert materials.step == 3
        with pytest.raises(ValueError):
            materials.step = 0


class TestTalliesLinking:
    def test_modifier_base(self):
        assert issubclass(TallyMultiplier, TallyModifier)

    def test_multiplier_before_tally_is_linked(self):
        tallies = Tallies()
        fm = TallyMultiplier("fm4 1.0")
        tallies.append(fm)
        assert (TallyMultiplier, 4) in tallies._link_queue
        tally = montepy.CellFluxTally(number=4)
        tallies.append(tally)
        assert tallies._link_queue == {}
        assert tally.multiplier is fm
        assert fm.parent_tally is tally
        assert tallies.multipliers == [fm]

    def test_multiplier_after_tally_is_linked(self):
        tallies = Tallies()
        tally = montepy.CellFluxTally(number=14)
        tallies.append(tally)
        fm = TallyMultiplier("fm14 1.0")
        tallies.append(fm)
        assert tally.multiplier is fm
        assert fm.parent_tally is tally

    def test_unlinked_multiplier_raises(self):
        tallies = Tallies()
        tallies.append(TallyMultiplier("fm4 1.0"))
        with pytest.raises(MalformedInputError, match="FM"):
            tallies.finalize_init()

    def test_rejects_other_types(self):
        with pytest.raises(TypeError):
            Tallies().append(montepy.Material(number=1))


class TestTalliesAppendRenumber:
    @pytest.fixture
    def problem(self):
        # test.imcnp has tallies 1, 2, 4, 6, and 7.
        return montepy.read_input("tests/inputs/test.imcnp")

    def test_renumbered_tally_is_written_with_new_number(self, problem):
        # Regression test: append_renumber set the number node directly, so a
        # tally not yet fully parsed kept its old number in the output, and
        # the default step of 1 changed its tally type (f4 -> 5).
        tally = montepy.parse_data("f4:n 1 2 3 5")
        assert problem.tallies.append_renumber(tally) == 14
        assert tally.number == 14
        assert tally.mcnp_str() == "f14:n 1 2 3 5"
        assert montepy.parse_data(tally.mcnp_str()).number == 14
        assert tally in problem.tallies
        assert list(problem.tallies.numbers).count(4) == 1

    def test_explicit_step(self, problem):
        tally = montepy.parse_data("f4:n 1")
        assert problem.tallies.append_renumber(tally, 20) == 24
        assert tally.mcnp_str() == "f24:n 1"

    def test_collection_step(self, problem):
        problem.tallies.step = 30
        tally = montepy.parse_data("f4:n 1")
        assert problem.tallies.append_renumber(tally) == 34

    @pytest.mark.parametrize("step", [1, 5, 15])
    def test_rejects_step_not_multiple_of_10(self, problem, step):
        tally = montepy.parse_data("f4:n 1")
        with pytest.raises(ValueError):
            problem.tallies.append_renumber(tally, step)
        assert tally not in problem.tallies
        assert tally.number == 4

    def test_free_number_kept(self, problem):
        tally = montepy.parse_data("f14:n 1")
        assert problem.tallies.append_renumber(tally) == 14
        assert tally.mcnp_str() == "f14:n 1"

    def test_already_appended(self, problem):
        tally = problem.tallies[4]
        assert problem.tallies.append_renumber(tally) == 4
        assert list(problem.tallies.numbers).count(4) == 1

    def test_multiplier_follows(self, problem):
        tally = montepy.CellFluxTally()
        tally.add_cell(problem.cells[1])
        tally.multiplier = TallyMultiplier()
        tally.multiplier.add_bin(problem.materials[1] & montepy.Reaction.FISSION)
        assert problem.tallies.append_renumber(tally) == 14
        assert tally.multiplier.number == 14
        assert tally.multiplier.mcnp_str().startswith("FM14 ")

    def test_rejects_non_tally(self, problem):
        with pytest.raises(TypeError):
            problem.tallies.append_renumber(montepy.Material(number=1))

    def test_extend_renumber(self, problem):
        tallies = [montepy.parse_data("f4:n 1"), montepy.parse_data("f6:p 1")]
        problem.tallies.extend_renumber(tallies)
        assert [t.mcnp_str() for t in tallies] == ["f14:n 1", "f16:p 1"]

    def test_extend_renumber_rejects_step(self, problem):
        with pytest.raises(ValueError):
            problem.tallies.extend_renumber([montepy.parse_data("f4:n 1")], 5)


class _Links(NumberedDataWithLinksObjectCollection):
    """Links two kinds of input to tallies, as Tallies will for E, T, FM, etc."""

    @staticmethod
    def _linked_classes():
        return {_FakeE: "_fake_e", _FakeT: "_fake_t"}

    def _append_hook(self, obj, **kwargs):
        pass


class _FakeLinked:
    def __init__(self, number):
        self._old_number = types.SimpleNamespace(value=number)
        self.parent = None

    def _link_to_parent(self, parent):
        self.parent = parent


class _FakeE(_FakeLinked):
    pass


class _FakeT(_FakeLinked):
    pass


class TestLinksCollection:
    def test_several_linked_classes_share_a_number(self):
        links = _Links(montepy.data_inputs.tally.Tally)
        e, t = _FakeE(4), _FakeT(4)
        links.append(e)
        links.append(t)
        assert set(links._link_queue) == {(_FakeE, 4), (_FakeT, 4)}
        tally = montepy.CellFluxTally(number=4)
        links.append(tally)
        assert links._link_queue == {}
        assert tally._fake_e is e and tally._fake_t is t
        assert e.parent is tally and t.parent is tally

    def test_linked_after_parent(self):
        links = _Links(montepy.data_inputs.tally.Tally)
        tally = montepy.CellFluxTally(number=4)
        links.append(tally)
        t = _FakeT(4)
        links.append(t)
        assert tally._fake_t is t
        assert t.parent is tally

    def test_rejects_unlinked_class(self):
        links = _Links(montepy.data_inputs.tally.Tally)
        with pytest.raises(TypeError):
            links.append(_FakeLinked(4))


class TestTallyUnits:
    def test_energy_per_mass_is_equivalent(self):
        assert TallyUnits.MEV_PER_G.dimension is TallyUnitsDimension.ENERGY_PER_MASS
        assert TallyUnits.JERKS_PER_G.dimension is TallyUnits.MEV_PER_G.dimension
        assert TallyUnits.MEV.dimension is not TallyUnits.MEV_PER_G.dimension

    def test_every_unit_has_a_dimension(self):
        for units in TallyUnits:
            assert isinstance(units.dimension, TallyUnitsDimension)

    def test_charge_deposition_units(self):
        assert TallyType.CHARGE_DEPOSITION.units is TallyUnits.ELEMENTARY_CHARGE
        assert TallyUnits.ELEMENTARY_CHARGE.dimension is TallyUnitsDimension.CHARGE
