use crate::syntax_node::constants::BLANK_SPACE_CONTINUE;
use crate::syntax_node::list_node::ListNode;
use crate::syntax_node::padding_node::{CommentNode, PaddingElement, PaddingNode};
use crate::syntax_node::syntax_node::{Shared, share};
use crate::syntax_node::value_node::{ValueError, ValueNode};

use winnow::Parser;
use winnow::Result;
use winnow::ascii::{Caseless, digit0, digit1, space1};
use winnow::combinator::{alt, eof, not, opt, peek, repeat, terminated};
use winnow::error::ContextError;
use winnow::stream::Accumulate;
use winnow::token::{any, literal, one_of, take_till, take_while};

/// What a parse keeps from padding. `None` drops that piece.
pub trait Padding {
    fn make_whitespace(input: &str) -> Option<PaddingElement>;
    fn make_comment(input: (&str, &str)) -> Option<PaddingElement>;
}

/// How deep down a tree the parser will go.
pub trait Depth {
    const FULL_PARSE: bool;
}

pub struct Jit;
pub struct Full;

impl Depth for Jit {
    const FULL_PARSE: bool = false;
}
impl Depth for Full {
    const FULL_PARSE: bool = true;
}

/// Keeps everything, so the input can be written back out.
pub struct Cst;

impl Padding for Cst {
    fn make_whitespace(input: &str) -> Option<PaddingElement> {
        Some(PaddingElement::from_text(input))
    }
    fn make_comment(input: (&str, &str)) -> Option<PaddingElement> {
        Some(PaddingElement::from_comment(CommentNode::parsed(input)))
    }
}

/// Keeps only the comments.
pub struct Ast;

impl Padding for Ast {
    fn make_whitespace(_input: &str) -> Option<PaddingElement> {
        None
    }
    fn make_comment(input: (&str, &str)) -> Option<PaddingElement> {
        None
    }
}

pub struct AstComment;

impl Padding for AstComment {
    fn make_whitespace(_input: &str) -> Option<PaddingElement> {
        None
    }
    fn make_comment(input: (&str, &str)) -> Option<PaddingElement> {
        Cst::make_comment(input)
    }
}

fn dollar_comment<P: Padding>(input: &mut &str) -> Result<Option<PaddingElement>> {
    ((literal("$"), opt(" ")).take(), take_till(0.., '\n'))
        .map(P::make_comment)
        .parse_next(input)
}

/// A `c` comment. Only valid at the start of a line.
fn c_comment<'s, P: Padding>(input: &mut &'s str) -> Result<Option<PaddingElement>> {
    (
        (
            // delimiter
            take_while(0..usize::from(BLANK_SPACE_CONTINUE), ' '),
            Caseless("c"),
            alt((literal(' '), peek(alt(("\n", eof))))),
        )
            .take(),
        take_till(0.., '\n'),
    )
        .map(P::make_comment)
        .parse_next(input)
}

/// Parses padding: a run of `$` and `c` comments, whitespace and newlines.
///
/// A `c` comment is only looked for right after a newline, and leaves its own
/// newline for the next repetition. Each item has two slots for that reason.
///
/// Every newline is padding: the parsers are only ever given the text of a single
/// input, so there is no next input to run into.
pub fn padding<P: Padding>(input: &mut &str) -> Result<Option<PaddingNode>> {
    repeat(
        1..,
        alt((
            dollar_comment::<P>.map(|comment| [comment, None]),
            literal('&').map(|amp| [P::make_whitespace(amp), None]),
            space1.map(|space| [P::make_whitespace(space), None]),
            (
                "\n".map(P::make_whitespace),
                opt(c_comment::<P>).map(Option::flatten),
            )
                .map(|(newline, comment)| [newline, comment]),
        )),
    )
    .fold(PaddingNode::default, |mut node, pieces| {
        for piece in pieces {
            node.accumulate(piece);
        }
        node
    })
    .map(|node| (!node.is_empty()).then_some(node))
    .parse_next(input)
}

pub fn start_padding<P: Padding>(input: &mut &str) -> Result<Option<PaddingNode>> {
    let start_comm = opt(c_comment::<P>).parse_next(input)?.flatten();
    let rest = opt(padding::<P>).parse_next(input)?.flatten();

    let mut node = PaddingNode::default();
    node.accumulate(start_comm);
    if let Some(rest) = rest {
        node.extend(rest);
    }
    if !node.is_empty() {
        Ok(Some(node))
    } else {
        Ok(None)
    }
}

/// A node made by `make` from whatever `text` matches, and the padding after it.
pub fn node<'s, P: Padding>(
    text: impl Parser<&'s str, &'s str, ContextError>,
    make: impl Fn(&'s str, Option<Shared<PaddingNode>>) -> std::result::Result<ValueNode, ValueError>,
) -> impl Parser<&'s str, ValueNode, ContextError> {
    (text, opt(padding::<P>))
        .try_map(move |(text, padding)| make(text, padding.flatten().map(share)))
}

/// The text of a real number: a sign, digits that may have a decimal point, and an
/// exponent. Fortran lets the exponent leave out its `e`, as in `6.02+23`.
///
/// This fails when what follows would have to be part of the number, as in `1.2.3`
/// or `1e`, instead of splitting it.
fn real<'s>(input: &mut &'s str) -> Result<&'s str> {
    let sign = || opt(one_of(['+', '-']));
    let significand = alt(((digit1, opt((".", digit0))).void(), (".", digit1).void()));
    let marker = alt((
        (one_of(['e', 'E']), sign()).void(),
        one_of(['+', '-']).void(),
    ));
    terminated(
        (sign(), significand, opt((marker, digit1))).take(),
        not(one_of(['.', 'e', 'E', '+', '-'])),
    )
    .parse_next(input)
}

/// A real number and the padding after it.
///
/// Jumps aren't numbers here: a node with no value writes nothing, so a `j` would be
/// lost. They belong with the other shortcuts.
pub fn number<P: Padding>(input: &mut &str) -> Result<ValueNode> {
    node::<P>(real, ValueNode::from_token_f64).parse_next(input)
}

/// An integer and the padding after it.
///
/// This fails on the start of a real number, such as the `1` of `1.5` or `1+5`,
/// instead of splitting it.
pub fn integer<P: Padding>(input: &mut &str) -> Result<ValueNode> {
    node::<P>(
        terminated(
            (opt(one_of(['+', '-'])), digit1).take(),
            not(one_of(['.', 'e', 'E', '+', '-'])),
        ),
        ValueNode::from_token_i64,
    )
    .parse_next(input)
}

/// The same as [`integer`], but with no sign.
pub fn uinteger<P: Padding>(input: &mut &str) -> Result<ValueNode> {
    node::<P>(
        terminated(digit1, not(one_of(['.', 'e', 'E', '+', '-']))),
        ValueNode::from_token_i64,
    )
    .parse_next(input)
}

/// One or more [`number`]s.
pub fn number_sequence<P: Padding>(input: &mut &str) -> Result<ListNode> {
    repeat(1.., number::<P>).parse_next(input)
}

/// One or more [`integer`]s.
pub fn integer_sequence<P: Padding>(input: &mut &str) -> Result<ListNode> {
    repeat(1.., integer::<P>).parse_next(input)
}

/// One or more [`uinteger`]s.
pub fn uinteger_sequence<P: Padding>(input: &mut &str) -> Result<ListNode> {
    repeat(1.., uinteger::<P>).parse_next(input)
}

#[cfg(test)]
mod test {
    use super::*;
    use crate::syntax_node::syntax_node::{Node, Tolerances};

    /// Parses padding off the front of `input`, expecting something to be kept.
    fn kept<P: Padding>(input: &mut &str) -> PaddingNode {
        padding::<P>.parse_next(input).unwrap().unwrap()
    }

    #[test]
    fn test_padding() {
        for text in [
            "$ hi this\n",
            "$ hi this",
            "    ",
            "\nc hi",
            "\nc\nC two\n    c four\n",
            " $ a\nc b\n",
        ] {
            let mut input = text;
            assert!(kept::<Cst>(&mut input) == *text, "{text:?}");
            assert_eq!(input, "", "{text:?}");
        }
        assert!(padding::<Cst>.parse_next(&mut "124  ").is_err());
    }

    #[test]
    fn test_padding_stops() {
        // Five spaces is a continuation line, so that `c` isn't a comment.
        for (text, rest) in [
            ("    123", "123"),
            ("\n     c five", "c five"),
            ("\ncz 5", "cz 5"),
        ] {
            let mut input = text;
            padding::<Cst>.parse_next(&mut input).unwrap();
            assert_eq!(input, rest, "{text:?}");
        }
    }

    #[test]
    fn test_padding_ast() {
        assert!(kept::<AstComment>(&mut "  $ hi\n  ") == *"$ hi");
        assert!(kept::<AstComment>(&mut "\nc hi\n") == *"c hi");
        assert!(
            padding::<Ast>
                .parse_next(&mut "  $ hi\nc two\n")
                .unwrap()
                .is_none()
        );
    }

    /// The text a node writes.
    fn written(node: ValueNode) -> String {
        node.format(Tolerances::default()).0
    }

    #[test]
    fn test_dollar_comment() {
        for (text, rest) in [("$ a", ""), ("$a\n1", "\n1"), ("$\n", "\n")] {
            let mut input = text;
            assert!(dollar_comment::<Cst>(&mut input).unwrap().is_some());
            assert_eq!(input, rest, "{text:?}");
            assert!(dollar_comment::<Ast>(&mut &*text).unwrap().is_none());
            assert!(dollar_comment::<AstComment>(&mut &*text).unwrap().is_some());
        }
        assert!(dollar_comment::<Cst>(&mut " $ a").is_err());
    }

    #[test]
    fn test_c_comment() {
        for (text, rest) in [
            ("c a", ""),
            ("C a\n1", "\n1"),
            ("    c a", ""),
            ("c", ""),
            ("c\n1", "\n1"),
        ] {
            let mut input = text;
            assert!(c_comment::<Cst>(&mut input).unwrap().is_some());
            assert_eq!(input, rest, "{text:?}");
        }
        // five spaces is a continuation line, and a `c` needs a space after it
        for bad in ["     c a", "cz 5", "c/x", "1 c a", ""] {
            assert!(c_comment::<Cst>(&mut &*bad).is_err(), "{bad:?}");
        }
    }

    #[test]
    fn test_start_padding() {
        for (text, rest) in [
            ("c a\n1", "1"),
            ("c a\nc b\n  1", "1"),
            ("$ a\n1", "1"),
            ("  1", "1"),
            ("\nc a\n1", "1"),
            ("c\n1", "1"),
        ] {
            let mut input = text;
            let padding = start_padding::<Cst>(&mut input).unwrap().unwrap();
            assert_eq!(input, rest, "{text:?}");
            assert!(padding == text[..text.len() - rest.len()], "{text:?}");
        }
        for text in ["1", "cz 5", "     c a", ""] {
            let mut input = text;
            let padding = start_padding::<Cst>(&mut input).unwrap();
            if text.starts_with(' ') {
                // only the spaces are padding
                assert_eq!(input, "c a");
            } else {
                assert!(padding.is_none(), "{text:?}");
                assert_eq!(input, text);
            }
        }
        assert!(start_padding::<Ast>(&mut "c a\n  ").unwrap().is_none());
        let comments = start_padding::<AstComment>(&mut "c a\n  ").unwrap();
        assert!(comments.unwrap() == *"c a");
    }

    #[test]
    fn test_node() {
        let mut parser = node::<Cst>(digit1, ValueNode::from_token_i64);
        let mut input = "12 $ a\n)";
        let value = parser.parse_next(&mut input).unwrap();
        assert_eq!(written(value), "12 $ a\n");
        assert_eq!(input, ")");
        // the constructor's error is a parse error, and nothing is consumed
        let mut input = "a ";
        let mut parser = node::<Cst>(literal("a"), ValueNode::from_token_i64);
        assert!(parser.parse_next(&mut input).is_err());
    }

    #[test]
    fn test_number_sequence() {
        for text in ["1", "1 2.5 -3e4\n", "1 $ a\n     2"] {
            let list = number_sequence::<Cst>.parse(text).unwrap();
            assert_eq!(list.format(Tolerances::default()).0, text);
        }
        for bad in ["", "a", " 1"] {
            assert!(number_sequence::<Cst>.parse(bad).is_err(), "{bad:?}");
        }
        let mut input = "1 2 imp";
        number_sequence::<Cst>.parse_next(&mut input).unwrap();
        assert_eq!(input, "imp");
    }

    #[test]
    fn test_integer_sequences() {
        for (text, unsigned) in [("1", true), ("1 2 $ a\n     3\n", true), ("-1 +2", false)] {
            let list = integer_sequence::<Cst>.parse(text).unwrap();
            assert_eq!(list.format(Tolerances::default()).0, text);
            assert_eq!(
                uinteger_sequence::<Cst>.parse(text).is_ok(),
                unsigned,
                "{text:?}"
            );
        }
        for bad in ["", "a", "1.5", "1 2.5"] {
            assert!(integer_sequence::<Cst>.parse(bad).is_err(), "{bad:?}");
            assert!(uinteger_sequence::<Cst>.parse(bad).is_err(), "{bad:?}");
        }
        // a real number is left whole
        let mut input = "1 2.5";
        integer_sequence::<Cst>.parse_next(&mut input).unwrap();
        assert_eq!(input, "2.5");
    }

    #[test]
    fn test_real() {
        for text in [
            "0",
            "12",
            "+1",
            "-1",
            "1.",
            "1.5",
            ".5",
            "-.5",
            "1e5",
            "1E+5",
            "1.e-5",
            "6.02+23",
            "-1.602-19",
            ".5-3",
            "5.-3",
        ] {
            assert_eq!(real.parse(text).unwrap(), text);
        }
        for bad in [
            "", "+", ".", "-.", "e5", ".e5", "j", "inf", "nan", "1e", "1e+", "1+", "1-", "1.2.3",
            "1..", "1e5.0", "1e5e5", "1+5+3", "1-e5", "--1",
        ] {
            assert!(real.parse(bad).is_err(), "{bad:?}");
        }
        // what can't be part of a number is left
        for (text, rest) in [("1 ext", " ext"), ("2j", "j"), ("1:2", ":2"), ("5)", ")")] {
            let mut input = text;
            real(&mut input).unwrap();
            assert_eq!(input, rest, "{text:?}");
        }
    }

    #[test]
    fn test_number() {
        for text in ["1.5", "6.02+23  $ a\n", "-1e-3\nc b", "-6.02e+23 $hi"] {
            let node = number::<Cst>.parse(text).unwrap();
            assert_eq!(written(node), text);
        }
        for bad in ["j", "foo", "1.2.3"] {
            assert!(number::<Cst>.parse(bad).is_err(), "{bad}");
        }
    }

    #[test]
    fn test_integer() {
        for text in ["12 $ a\n", "-5", "+5"] {
            let node = integer::<Cst>.parse(text).unwrap();
            assert_eq!(written(node), text);
        }
        for real in ["1.5", "1e5", "1+5"] {
            let mut input = real;
            assert!(integer::<Cst>.parse_next(&mut input).is_err(), "{real}");
        }
        // Nothing is made up between a number and what follows it.
        let mut input = "1:2";
        let node = integer::<Cst>.parse_next(&mut input).unwrap();
        assert_eq!(written(node), "1");
        assert_eq!(input, ":2");
    }

    #[test]
    fn test_uinteger() {
        assert_eq!(written(uinteger::<Cst>.parse("12 ").unwrap()), "12 ");
        for bad in ["-5", "+5", "1.5"] {
            assert!(uinteger::<Cst>.parse(bad).is_err(), "{bad}");
        }
    }

    fn list(input: &mut &str) -> Result<Vec<ValueNode>> {
        repeat(1.., number::<Cst>).parse_next(input)
    }

    /// Parses the front of `text` as a list. Returns what each value writes, and what
    /// is left over.
    fn split(text: &str) -> (Vec<String>, &str) {
        let mut input = text;
        let values = list(&mut input).unwrap();
        (values.into_iter().map(written).collect(), input)
    }

    #[test]
    fn test_list() {
        let (values, rest) = split("1 2.5  -3e4 6.02+23");
        assert_eq!(values, ["1 ", "2.5  ", "-3e4 ", "6.02+23"]);
        assert_eq!(rest, "");
    }

    #[test]
    fn test_list_writes_what_was_read() {
        for text in [
            "1",
            "1 2 3\n",
            "1 $ a\n     2",
            "1\nc between\n     2 $ end\n",
            "1\n     2\n     3",
        ] {
            let (values, rest) = split(text);
            assert_eq!(values.concat(), text);
            assert_eq!(rest, "", "{text:?}");
        }
    }

    #[test]
    fn test_list_stops_at_what_is_not_a_number() {
        for (text, count, rest) in [
            ("1 2 imp:n=1", 2, "imp:n=1"),
            // Shortcuts aren't parsed yet.
            ("1 2j 3", 2, "j 3"),
            // A bad number is left over, not reported here.
            ("1 1.2.3 4", 1, "1.2.3 4"),
        ] {
            let (values, left) = split(text);
            assert_eq!((values.len(), left), (count, rest), "{text:?}");
        }
        assert!(list.parse("1 1.2.3 4").is_err());
    }

    #[test]
    fn test_list_needs_a_value() {
        for text in ["", "foo", " 1", "$ only a comment"] {
            assert!(list.parse_next(&mut &*text).is_err(), "{text:?}");
        }
    }

    #[test]
    fn test_list_continues_after_an_ampersand() {
        let (values, rest) = split("1 &\n2");
        assert_eq!((values.len(), rest), (2, ""));
    }
}
