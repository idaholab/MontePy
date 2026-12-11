# Copyright 2024, Battelle Energy Alliance, LLC All Rights Reserved.

import traceback


class LineOverRunWarning(UserWarning):
    """Raised when non-comment inputs exceed the allowed line length in an input."""

    pass


class UndefinedBlock(UserWarning):
    """Raised when additional blocks exist after the default data block."""

    pass


class MalformedInputWarning(UserWarning):
    """Raised when there is a possible, but not fatal error with the MCNP input not related to the parser."""

    pass


class MalformedInputError(ValueError):
    """Raised when there is an error with the MCNP input not related to the parser."""

    def __init__(self, input, message):
        if input and getattr(input, "input_file", None) and input.input_file:
            self.input = input
            path = input.input_file.path
            start_line = input.line_number
            self.path = path
            self.start = start_line
            lines = "\n".join(input.input_lines)
        else:
            path = ""
            start_line = 0
            lines = ""
        self.message = message
        super().__init__(self.message)


class ParsingError(MalformedInputError):
    """Raised when there is an error parsing the MCNP input at the SLY parsing layer."""

    def __init__(self, input, message, error_queue):
        messages = []
        if input and getattr(input, "input_file", None) and input.input_file:
            self.input = input
            path = input.input_file.path
            start_line = input.line_number
            self.path = path
            self.start = start_line
        else:
            path = ""
            start_line = 0
        if error_queue:
            for error in error_queue:
                if token := error["token"]:
                    line_no = error["line"]
                    index = error["index"]
                    self.rel_line = line_no
                    self.abs_line = line_no + start_line
                    base_message = f'There was an error parsing "{token.value}".'
                else:
                    line_no = 0
                    index = 0
                    base_message = f"The input ended prematurely."
                messages.append(
                    _print_input(
                        path,
                        start_line,
                        error["message"],
                        line_no,
                        input,
                        token,
                        base_message,
                        index,
                    )
                )
            self.message = "\n".join(messages + [message])
        else:
            self.message = message

        ValueError.__init__(self, self.message)


def _print_input(
    path,
    start_line,
    error_msg,
    line_no=0,
    input=None,
    token=None,
    base_message=None,
    index=None,
):
    buffer = [f"    {path}, line {start_line + line_no -1}", ""]
    if input:
        for i, line in enumerate(input.input_lines):
            if i == line_no - 1:
                buffer.append(f"    >{start_line + i:5g}| {line}")
                if token:
                    length = len(token.value)
                    marker = "^" * length
                    buffer.append(
                        f"{' '* 10}|{' ' * (index+1)}{marker} not expected here."
                    )
            else:
                buffer.append(f"     {start_line + i:5g}| {line}")
        if base_message:
            buffer.append(base_message)
        buffer.append(error_msg)
    return "\n".join(buffer)


class NumberConflictError(Exception):
    """Raised when there is a conflict in number spaces"""

    def __init__(self, message):
        self.message = message
        super().__init__(message)


class BrokenObjectLinkError(MalformedInputError):
    """Raised when the referenced object does not exist in the input file."""

    def __init__(self, parent_type, parent_number, child_type, child_number):
        """
        Parameters
        ----------
        parent_type : str
            Name of the parent object linking (e.g., Cell)
        parent_number : ty.NonNegativeInt
            the number of the parent object
        child_type : str
            Name of the type of object missing in the link (e.g.,
            surface)
        child_number : ty.NonNegativeInt
            the number for the missing object
        """
        super().__init__(
            None,
            f"{child_type} {child_number} is missing from the input from the definition of: {parent_type} {parent_number}",
        )


class RedundantParameterSpecification(ValueError):
    """Raised when multiple conflicting parameters are given.

    e.g., ``1 0 -1 imp:n=5 imp:n=0``
    """

    def __init__(self, key, new_value):
        self.message = (
            f"Multiple values given for parameter: {key}. new_value given: {new_value}."
        )
        super().__init__(self.message)


class ParticleTypeWarning(Warning):
    """Base class for incongruencies between particle types
    in problem mode, cell importances, and tallies
    """

    def __init__(self, message):
        self.message = message
        super().__init__(message)


class ParticleTypeNotInProblem(ParticleTypeWarning):
    """Raised when data, such as cell importance or tally type,
    are set for a particle type not in the problem's mode.
    """

    pass


class ParticleTypeNotInCell(ParticleTypeWarning):
    """Raised when data for importance data for a particle in
    the problem is not provided for a cell.
    """

    pass


class UnsupportedFeature(ParsingError):
    """Raised when MCNP syntax that is not supported is found"""

    def __init__(self, message, input=None, error_queue=None):
        self.message = message
        if input is not None:
            super().__init__(input, message, error_queue)
        else:
            super(ParsingError, self).__init__(self, message)


class UnknownElement(ValueError):
    """Raised when an undefined element is used."""

    def __init__(self, missing_val):
        self.message = f"An element identified by: {missing_val} is unknown to MontePy."
        super().__init__(self.message)


class IllegalState(ValueError):
    """Raised when an object can't be printed out due to an illegal state."""

    def __init__(self, message):
        self.message = message
        super().__init__(self.message)


class OnlyInPathError(ValueError):
    """Raised when removing a cell or surface from a tally that it only
    appears in as a containment (outer) level of a ``<`` path.

    For example, cell 5 in ``F4 (2 < 5)``. It isn't scored there, so it
    isn't ``in`` the tally, and editing a path's containment levels isn't
    supported.

    .. versionadded:: 1.6.0b2
    """

    pass


class PathContainmentWarning(UserWarning):
    """Warning for when a cell or surface removed from a tally is still a
    containment (outer) level of one of its ``<`` paths.

    For example, removing cell 3 from ``F4 3 (1 < 3)`` leaves
    ``F4 (1 < 3)``.

    .. versionadded:: 1.6.0b2
    """

    pass


class ReactionExpansionWarning(UserWarning):
    """Warning for when a reaction expression is expanded into a sum of products.

    An MCNP reaction list can't contain parentheses, so an expression such
    as ``Reaction(16) * (Reaction(103) + Reaction(104))`` is stored and
    written as ``16 103 : 16 104``.

    .. versionadded:: 1.6.0b2
    """

    pass


class LineExpansionWarning(Warning):
    """Warning for when a field or line expands that may damage user formatting."""

    pass


def add_line_number_to_exception(error, broken_robot):
    """Adds additional context to an Exception raised by an :class:`~montepy.mcnp_object.MCNP_Object`.

    This will add the line, file name, and the input lines to the error.

    Parameters
    ----------
    error : Exception
        The error that was raised.
    broken_robot : MCNP_Object
        The parent object that had the error raised.

    Raises
    ------
    Exception
        ... that's the whole point.
    """
    # avoid calling this n times recursively
    if hasattr(error, "montepy_handled"):
        raise error.with_traceback(error.__traceback__.tb_next)
    error.montepy_handled = True
    args = error.args
    trace = error.__traceback__
    if len(args) > 0:
        message = args[0]
    else:
        message = ""
    try:
        input_obj = broken_robot._input
        assert input_obj is not None
        lineno = input_obj.line_number
        file = str(input_obj.input_file)
        lines = input_obj.input_lines
        message = _print_input(file, lineno, message, input=input_obj)
    except Exception as e:
        try:
            message = (
                f"{message}\n\nError came from {broken_robot} from an unknown file."
            )
        except Exception as e2:
            message = f"{message}\n\nError came from an object of type {type(broken_robot)} from an unknown file."
    args = (message,) + args[1:]
    error.args = args
    raise error.with_traceback(trace.tb_next)


class SurfaceConstantsWarning(UserWarning):
    """Raised when the constants of a Surface are non-conform, but do not raise an error with MCNP."""

    def __init__(self, message):
        self.message = message
