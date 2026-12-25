# Copyright 2026, Battelle Energy Alliance, LLC All Rights Reserved.
import pytest

from montepy.data_inputs.isotope import Isotope

_MESSAGE = (
    "montepy.data_inputs.isotope.Isotope is deprecated and is renamed: Nuclide.\n"
    "See <https://www.montepy.org/migrations/migrate0_1.html> for more information "
)


def test_isotope_is_deprecated_and_raises():
    with pytest.raises(DeprecationWarning) as excinfo:
        Isotope()
    assert str(excinfo.value) == _MESSAGE
    with pytest.raises(DeprecationWarning):
        Isotope("1001.80c")
