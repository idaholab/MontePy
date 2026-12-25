import warnings

import pytest

import montepy
from montepy.mcnp_object import MCNP_Object


class TestErrorWrapper:

    def test_error_handler(_):
        obj = ObjectFixture()
        with pytest.raises(ValueError):
            obj.bad_static()
        with pytest.raises(ValueError):
            obj.bad_class()


class ObjectFixture(MCNP_Object):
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

    @staticmethod
    def bad_static():
        raise ValueError("foo")

    @classmethod
    def bad_class(cls):
        raise ValueError("bar")


class TestErrorExceptionDeprecation:

    def test_deprecated_error(_):
        with pytest.warns(FutureWarning):
            montepy.errors.ParsingError

    def test_deprecated_error_message_names_both_modules(_):
        with pytest.warns(
            FutureWarning,
            match=r"^montepy\.errors\.ParsingError will be deprecated\. "
            r"Instead, use montepy\.exceptions\.ParsingError$",
        ):
            montepy.errors.ParsingError

    def test_deprecated_error_warning_points_at_caller(_):
        with pytest.warns(FutureWarning) as record:
            montepy.errors.ParsingError
        assert record[0].filename == __file__

    def test_magic_attributes_do_not_warn(_):
        with warnings.catch_warnings(record=True) as record:
            warnings.simplefilter("always")
            with pytest.raises(AttributeError):
                montepy.errors.__not_a_real_attribute__
        assert not [w for w in record if issubclass(w.category, FutureWarning)]


from types import SimpleNamespace

from montepy import exceptions as exc


class DummyInput:
    """Stand-in for an MCNP input record, carrying only what errors read."""

    def __init__(self, lines=("1 0 -1 imp:n=1", "     2 SO 5"), line_number=10):
        self.input_file = SimpleNamespace(path="model.imcnp")
        self.input_lines = list(lines)
        self.line_number = line_number

    def __str__(self):
        return "DummyInput"


class DummyToken:
    def __init__(self, value):
        self.value = value


class TestExceptionsWithInput:

    def test_malformed_input_error_records_location(self):
        err = exc.MalformedInputError(DummyInput(), "bad value")
        assert err.path == "model.imcnp"
        assert err.start == 10
        assert err.message == "bad value"
        assert str(err) == "bad value"

    def test_malformed_input_error_without_input(self):
        err = exc.MalformedInputError(None, "no context")
        assert str(err) == "no context"
        assert not hasattr(err, "path")

    def test_parsing_error_with_no_queue(self):
        err = exc.ParsingError(DummyInput(), "syntax", None)
        assert err.message == "syntax"

    def test_parsing_error_with_token_error(self):
        queue = [{"token": DummyToken("xx"), "line": 2, "index": 4, "message": "oops"}]
        err = exc.ParsingError(DummyInput(), "summary", queue)
        assert err.rel_line == 2
        assert err.abs_line == 12
        assert 'There was an error parsing "xx".' in err.message
        assert "oops" in err.message and "summary" in err.message

    def test_parsing_error_with_premature_end(self):
        queue = [{"token": None, "line": 0, "index": 0, "message": "eof"}]
        err = exc.ParsingError(DummyInput(), "summary", queue)
        assert "ended prematurely" in err.message

    def test_parsing_error_without_input_location(self):
        err = exc.ParsingError(None, "bare", None)
        assert err.message == "bare"

    def test_unsupported_feature_with_and_without_input(self):
        assert str(exc.UnsupportedFeature("nope")) == "nope"
        err = exc.UnsupportedFeature("nope", DummyInput(), None)
        assert "nope" in err.message

    def test_broken_object_link_error_message(self):
        err = exc.BrokenObjectLinkError("Cell", 5, "Surface", 9)
        assert "Surface 9" in str(err) and "Cell 5" in str(err)


class TestExceptionsWithoutInput:

    def test_number_conflict_error(self):
        assert str(exc.NumberConflictError("taken")) == "taken"

    def test_redundant_parameter_message(self):
        err = exc.RedundantParameterSpecification("imp:n", 2)
        assert "imp:n" in err.message and "2" in err.message

    def test_particle_type_warnings(self):
        for cls in (exc.ParticleTypeNotInProblem, exc.ParticleTypeNotInCell):
            warning = cls("msg")
            assert issubclass(cls, exc.ParticleTypeWarning)
            assert warning.message == "msg"

    def test_unknown_element_message(self):
        assert "XX" in exc.UnknownElement("XX").message

    def test_illegal_state_message(self):
        assert exc.IllegalState("bad").message == "bad"

    def test_surface_constants_warning(self):
        assert exc.SurfaceConstantsWarning("odd").message == "odd"


def _raised(message):
    try:
        raise ValueError(message)
    except ValueError as err:
        return err


class TestAddLineNumberToException:

    class Robot:
        def __init__(self, input_obj):
            self._input = input_obj

        def __str__(self):
            return "Robot"

    def test_adds_file_and_line_context(self):
        error = _raised("broken value")
        with pytest.raises(ValueError) as caught:
            exc.add_line_number_to_exception(error, self.Robot(DummyInput()))
        assert "model.imcnp" in str(caught.value)
        assert "broken value" in str(caught.value)

    def test_unknown_file_names_the_object(self):
        error = _raised("broken value")
        with pytest.raises(ValueError) as caught:
            exc.add_line_number_to_exception(error, self.Robot(None))
        assert "unknown file" in str(caught.value)

    def test_already_handled_error_is_reraised(self):
        error = _raised("again")
        error.montepy_handled = True
        with pytest.raises(ValueError):
            exc.add_line_number_to_exception(error, self.Robot(None))
