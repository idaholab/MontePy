# Copyright 2026, Battelle Energy Alliance, LLC All Rights Reserved.
import pytest

from montepy.mcnp_object import MCNP_Object


def test_wrap_string_for_mcnp_public_staticmethod_is_wrapped():
    # wrap_string_for_mcnp is a public staticmethod on MCNP_Object; the
    # _ExceptionContextAdder metaclass must wrap it like any other public
    # method so its errors get line-number context added, and it must
    # still work normally when called correctly.
    assert MCNP_Object.wrap_string_for_mcnp("hi", (6, 2, 0), True) == ["hi"]
    with pytest.raises(TypeError):
        MCNP_Object.wrap_string_for_mcnp(["hi"], (6, 2, 0), True)


class _WrappedObject(MCNP_Object):
    """Minimal MCNP_Object subclass so the metaclass wraps its public methods."""

    def __init__(self):
        pass

    def _update_values(self):
        pass

    def _init_blank(self):
        pass

    def _generate_default_tree(self):
        pass

    @staticmethod
    def _parser():
        pass

    def _parse_tree(self):
        pass

    def fail_on_instance(self):
        raise ValueError("instance failure")

    @staticmethod
    def fail_static():
        raise ValueError("static failure")


def test_instance_method_error_gets_context_and_still_raises():
    obj = _WrappedObject()
    with pytest.raises(ValueError, match="instance failure"):
        obj.fail_on_instance()
    assert not hasattr(obj, "_handling_exception")


def test_static_method_error_is_reraised_without_context():
    with pytest.raises(ValueError, match="static failure"):
        _WrappedObject.fail_static()
