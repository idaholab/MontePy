# Copyright 2026, Battelle Energy Alliance, LLC All Rights Reserved.
from importlib.util import find_spec
from hypothesis import settings, Phase

settings.register_profile(
    "failfast", phases=[Phase.explicit, Phase.reuse, Phase.generate]
)

# Like montepy.carlo, these tests need the optional dependency openmc.
if find_spec("openmc") is None:
    collect_ignore_glob = ["test_openmc_*.py"]
