# Copyright 2026, Battelle Energy Alliance, LLC All Rights Reserved.


import pytest
import montepy
from montepy.data_inputs.element import Element
from montepy.exceptions import *


class TestElement:
    def test_element_init(_):
        for Z in range(1, 119):
            element = Element(Z)
            assert element.Z == Z
            # Test to ensure there are no missing elements
            name = element.name
            symbol = element.symbol

        with pytest.raises(UnknownElement):
            Element(119)

        spot_check = {
            1: ("H", "hydrogen"),
            40: ("Zr", "zirconium"),
            92: ("U", "uranium"),
            94: ("Pu", "plutonium"),
            29: ("Cu", "copper"),
            13: ("Al", "aluminum"),
        }
        for z, (symbol, name) in spot_check.items():
            element = Element(z)
            assert z == element.Z
            assert symbol == element.symbol
            assert name == element.name

    def test_element_str(_):
        element = Element(1)
        assert str(element) == "hydrogen"
        assert repr(element) == "Element(1)"

    def test_get_by_symbol(_):
        element = Element.get_by_symbol("Hg")
        assert element.name == "mercury"
        with pytest.raises(UnknownElement):
            Element.get_by_symbol("Hi")

    def test_get_by_name(_):
        element = Element.get_by_name("mercury")
        assert element.symbol == "Hg"
        with pytest.raises(UnknownElement):
            Element.get_by_name("hudrogen")

    # particle
    def test_particle_str(_):
        part = montepy.Particle("N")
        assert str(part) == "neutron"
