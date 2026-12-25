# Copyright 2026, Battelle Energy Alliance, LLC All Rights Reserved.
import pytest

from montepy.data_inputs.isotope import Isotope


def test_isotope_is_deprecated_and_raises():
    with pytest.raises(DeprecationWarning, match="renamed: Nuclide"):
        Isotope()
    with pytest.raises(DeprecationWarning):
        Isotope("1001.80c")
