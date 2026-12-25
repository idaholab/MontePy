# Copyright 2026, Battelle Energy Alliance, LLC All Rights Reserved.
"""Parser fixtures shared by the syntax test modules."""

from montepy.input_parser.parser_base import MCNP_Parser


class ShortcutTestFixture(MCNP_Parser):
    @_("number_sequence", "shortcut_sequence")
    def shortcut_magic(self, p):
        return p[0]
