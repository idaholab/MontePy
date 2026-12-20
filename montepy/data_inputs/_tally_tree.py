# Copyright 2026, Battelle Energy Alliance, LLC All Rights Reserved.
"""Helpers that edit the syntax tree of a parsed tally or ``FM`` input.

These are used by :class:`~montepy.data_inputs.tally.Tally` and
:class:`~montepy.data_inputs.tally_multiplier.TallyMultiplier` after parsing;
the helpers the parser itself needs stay in
:mod:`montepy.input_parser.tally_parser`.
"""

from montepy.input_parser import syntax_node
from montepy.input_parser.tally_parser import _is_run


def _iter_runs(node: syntax_node.SyntaxNode):
    """Every ``"tally number run"`` under ``node``, groups included."""
    for child in node.nodes.values():
        if _is_run(child):
            yield child
        elif isinstance(child, syntax_node.SyntaxNode):
            yield from _iter_runs(child)


def _strip_added_end_space(text: str, end_rewritten: bool) -> str:
    """Drop the spaces after a tally input's last entry, if MontePy wrote that entry.

    A value or group MontePy writes gets a space after it, so the next one
    isn't glued to it, which leaves a trailing space when it's the last one,
    e.g. ``"F4 1 2 T "``. The nodes keep that space, so an entry added later
    still gets one; it's only dropped from the text. Spaces that were already
    in an input that was read are kept.
    """
    if end_rewritten:
        return text.rstrip(" ")
    return text


def _set_end_flag(
    tally_list: syntax_node.SyntaxNode, flag: str | None, key: str = "end"
) -> None:
    """Write ``flag`` after the bins, or remove it with ``None``.

    ``tally_list`` is the ``"tally list"`` node, holding the bins under
    ``"tally"``, the ``T`` flag under ``"end"``, and for an FM input the ``C``
    flag under ``"cumulative"``.

    Parameters
    ----------
    tally_list : SyntaxNode
        the ``"tally list"`` node.
    flag : str | None
        the flag to write, e.g. ``"T"``, or ``None`` to remove it.
    key : str
        the key of the flag's node in ``tally_list``.
    """
    flag_node = tally_list[key]
    if flag is None:
        # "" rather than None: a None value isn't written, and neither is
        # its padding, which can hold a trailing comment.
        if flag_node.value is not None:
            flag_node.value = ""
        return
    keys = list(tally_list.nodes)
    before = keys[: keys.index(key)]
    text = "".join(tally_list.nodes[k].format() for k in before)
    comments = [c for k in before for c in tally_list.nodes[k].comments]
    # After a trailing comment, the flag is already moved to a new line.
    ends_in_comment = bool(comments) and text.endswith(comments[-1].format())
    padding_key = f"{key}_padding"
    if (
        text
        and not text[-1:].isspace()
        and not ends_in_comment
        and padding_key not in tally_list.nodes
    ):
        # The entry before has no trailing padding (e.g. "f4:n 1 2"), so the
        # flag would be glued to it as "2T".
        nodes = list(tally_list.nodes.items())
        tally_list.nodes.clear()
        for k, node in nodes:
            if k == key:
                tally_list.nodes[padding_key] = syntax_node.PaddingNode(" ")
            tally_list.nodes[k] = node
    flag_node.value = flag
