use crate::syntax_node::constants::BLANK_SPACE_CONTINUE;
use crate::syntax_node::padding_node::{CommentNode, PaddingElement, PaddingNode};
use crate::syntax_node::syntax_node::Shared;
use crate::syntax_node::value_node::ValueNode;

use std::convert::From;
use std::marker::PhantomData;

use winnow::Parser;
use winnow::Result;
use winnow::stream::Accumulate;
use winnow::ascii::{Caseless, float, space1};
use winnow::combinator::{alt, eof, opt, peek, repeat, terminated};
use winnow::token::{any, literal, take_till, take_while};

struct Token<'s, T> {
    text: &'s str,
    padding: Option<Shared<PaddingNode>>,
    kind: PhantomData<T>,
}

impl<'s, T> From<(&'s str, Option<Shared<PaddingNode>>)> for Token<'s, T> {
    fn from((text, padding): (&'s str, Option<Shared<PaddingNode>>)) -> Self {
        Self {
            text,
            padding,
            kind: PhantomData,
        }
    }
}
/// What a parse keeps from padding. `None` drops that piece.
trait Padding {
    fn make_whitespace(input: &str) -> Option<PaddingElement>;
    fn make_comment(input: (&str, &str)) -> Option<PaddingElement>;
}

/// Keeps everything, so the input can be written back out.
struct Cst;

impl Padding for Cst {
    fn make_whitespace(input: &str) -> Option<PaddingElement> {
        Some(PaddingElement::from_text(input))
    }
    fn make_comment(input: (&str, &str)) -> Option<PaddingElement> {
        Some(PaddingElement::from_comment(CommentNode::parsed(input)))
    }
}

/// Keeps only the comments.
struct Ast;

impl Padding for Ast {
    fn make_whitespace(_input: &str) -> Option<PaddingElement> {
        None
    }
    fn make_comment(input: (&str, &str)) -> Option<PaddingElement> {
        None
    }
}

struct AstComment;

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
fn padding<P: Padding>(input: &mut &str) -> Result<Option<PaddingNode>> {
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

/// A number and any padding after it. Returns the consumed text.
fn number_phrase<'s, P: Padding>(input: &mut &'s str) -> Result<&'s str> {
    (
        float::<_, f64, _>,
        repeat::<_, _, (), _, _>(0.., padding::<P>),
    )
        .take()
        .parse_next(input)
}

#[cfg(test)]
mod test {
    use super::*;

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
        for (text, rest) in [("    123", "123"), ("\n     c five", "c five"), ("\ncz 5", "cz 5")] {
            let mut input = text;
            padding::<Cst>.parse_next(&mut input).unwrap();
            assert_eq!(input, rest, "{text:?}");
        }
    }

    #[test]
    fn test_padding_ast() {
        assert!(kept::<AstComment>(&mut "  $ hi\n  ") == *"$ hi");
        assert!(kept::<AstComment>(&mut "\nc hi\n") == *"c hi");
        assert!(padding::<Ast>.parse_next(&mut "  $ hi\nc two\n").unwrap().is_none());
    }

    #[test]
    fn test_number() {
        for text in ["1.23", "1.23 $ hi this\n", "6.02e23", "-6.02e+23 $hi"] {
            assert_eq!(number_phrase::<Cst>.parse_next(&mut &*text), Ok(text));
        }
        assert!(number_phrase::<Cst>.parse_next(&mut "foo").is_err());
    }
}
