# Copyright 2026, Battelle Energy Alliance, LLC All Rights Reserved.


import pytest

import montepy
import montepy.constants as constants


def test_constants_module_imports():
    assert constants.DEFAULT_VERSION is not None


def test_get_max_line_length():
    assert constants.get_max_line_length((6, 2, 0)) == 128
    assert constants.get_max_line_length((5, 1, 60)) == 80
    assert (
        constants.get_max_line_length()
        == constants.LINE_LENGTH[constants.DEFAULT_VERSION]
    )
    with pytest.raises(
        montepy.exceptions.UnsupportedFeature, match=r"MCNP Version \(6, 0, 0\)"
    ):
        constants.get_max_line_length((6, 0, 0))
