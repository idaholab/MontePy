# Copyright 2026, Battelle Energy Alliance, LLC All Rights Reserved.
"""A helper for decorators, so the functions they wrap keep resolvable annotations."""

import functools
import inspect
import types


def in_module_of(wrapper: types.FunctionType, func) -> types.FunctionType:
    """Rebuild ``wrapper`` so its ``__globals__`` name the module ``func`` was defined in.

    A decorator's wrapper runs in the globals of the module defining the
    decorator, and ``sphinx_autodoc_typehints`` evaluates the (postponed)
    annotations that :func:`functools.wraps` copies onto it in the module
    named by ``wrapper.__globals__["__name__"]``, rather than in that of the
    wrapped function. A name that is only imported where the function is
    defined, e.g. ``PaddingNode``, then can't be resolved, and is documented
    as an unresolvable bare name.

    A function's globals can't be changed, so the wrapper is rebuilt with the
    same code and closure. Its globals are the globals its own code looks up,
    as found by :func:`inspect.getclosurevars`, and the ``__name__`` of the
    wrapped function's module. Names only used by code nested in the wrapper,
    such as a generator expression, aren't included.

    Parameters
    ----------
    wrapper : types.FunctionType
        The wrapper, already updated with :func:`functools.wraps`.
    func : Callable
        What ``wrapper`` wraps.

    Returns
    -------
    types.FunctionType
        The rebuilt wrapper, or ``wrapper`` itself if ``func`` isn't defined
        in a module, or is defined in the wrapper's module.
    """
    target = inspect.unwrap(getattr(func, "__func__", func))
    # e.g. a function defined in a doctest has no module
    module_name = getattr(target, "__globals__", {}).get("__name__")
    if module_name is None or module_name == wrapper.__globals__["__name__"]:
        return wrapper
    namespace = inspect.getclosurevars(wrapper).globals
    namespace |= {"__name__": module_name, "__builtins__": wrapper.__builtins__}
    rebuilt = types.FunctionType(
        wrapper.__code__,
        namespace,
        wrapper.__name__,
        wrapper.__defaults__,
        wrapper.__closure__,
        wrapper.__kwdefaults__,
    )
    return functools.update_wrapper(rebuilt, func)


def wraps(func):
    """:func:`functools.wraps`, but the wrapper's globals name ``func``'s module.

    See :func:`in_module_of`.
    """

    def decorate(wrapper):
        return in_module_of(functools.wraps(func)(wrapper), func)

    return decorate
