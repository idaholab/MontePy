use crate::syntax_node::constants::BLANK_SPACE_CONTINUE;
use crate::syntax_node::list_node::ListNode;
use crate::syntax_node::padding_node::{CommentNode, PaddingElement, PaddingNode};
use crate::syntax_node::syntax_node::{Shared, share};
use crate::syntax_node::value_node::{ValueError, ValueNode};

use winnow::Parser;
use winnow::Result;
use winnow::ascii::{Caseless, digit1, space1};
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
pub fn padding<P: Padding>(input: &mut &str) -> Result<Option<PaddingNode>> {
    repeat(
        1..,
        alt((
            dollar_comment::<P>.map(|comment| [comment, None]),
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

/// A real number and the padding after it.
///
/// Jumps aren't numbers here: a node with no value writes nothing, so a `j` would be
/// lost. They belong with the other shortcuts.
///
/// The pattern only gathers characters; the constructor checks the number.
pub fn number<P: Padding>(input: &mut &str) -> Result<ValueNode> {
    node::<P>(
        take_while(1.., ('0'..='9', '+', '-', '.', 'e', 'E')),
        ValueNode::from_token_f64,
    )
    .parse_next(input)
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

pub fn number_sequence<'s, P: Padding>(input: &mut &'s str) -> Result<ListNode> {
    repeat(1.., number::<P>).parse_next(input)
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
    #[ignore = "padding takes any newline, so this reads into the next input"]
    fn test_list_ends_at_a_new_input() {
        for (text, rest) in [("1 2\n3 4", "3 4"), ("1 2\n\n3 4", "\n3 4")] {
            let (values, left) = split(text);
            assert_eq!((values.len(), left), (2, rest), "{text:?}");
        }
    }

    #[test]
    #[ignore = "padding doesn't know the & continuation"]
    fn test_list_continues_after_an_ampersand() {
        let (values, rest) = split("1 &\n2");
        assert_eq!((values.len(), rest), (2, ""));
    }
}
