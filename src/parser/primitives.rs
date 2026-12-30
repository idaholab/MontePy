use crate::syntax_node::constants::BLANK_SPACE_CONTINUE;
use crate::syntax_node::padding_node::{CommentNode, PaddingElement, PaddingNode};
use crate::syntax_node::syntax_node::Shared;
use crate::syntax_node::value_node::ValueNode;

use std::convert::From;
use std::marker::PhantomData;

use winnow::Parser;
use winnow::Result;
use winnow::ascii::{Caseless, float, newline, space1};
use winnow::combinator::{alt, opt, peek, repeat, terminated};
use winnow::token::{any, literal, take_till};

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
/* Garbage, but reference
fn comment<'s>(input: &'s mut str) -> Result<CommentNode> {
    alt(
        // dollar comment
        (literal("$"), take_till(0.., '\n')),
        (
            // c style comment
            (
                // delimiter
                "\n",
                (repeat(0..BLANK_SPACE_CONTINUE, literal(' '))),
                alt(terimnated(caseless("c"), peek("\n")), caseless("c ")),
            )
                .take(),
            take_till(0.., '\n'),
        ),
    )
    .parse_next(input)
    .try_map(PaddingNode::new)?
}
*/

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

impl Padding for Ast {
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

/// Parses padding: a run of inline `$` comments, whitespace and newlines.
fn padding<P: Padding>(input: &mut &str) -> Result<Option<PaddingNode>> {
    // TODO how to c comment
    repeat(
        1..,
        alt((
            dollar_comment::<P>,
            alt((space1.take(), newline.take())).map(P::make_whitespace),
        )),
    )
    .map(|node: PaddingNode| (!node.is_empty()).then_some(node))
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

    #[test]
    fn test_padding() {
        for text in ["$ hi this\n", "$ hi this", "    "] {
            let node = padding::<Cst>.parse_next(&mut &*text).unwrap();
            assert!(node == *text, "{text:?}");
        }
        let mut input = "    123";
        assert!(padding::<Cst>.parse_next(&mut input).unwrap() == *"    ");
        assert_eq!(input, "123");
        assert!(padding::<Cst>.parse_next(&mut "124  ").is_err());
    }

    #[test]
    fn test_padding_ast() {
        let node = padding::<Ast>.parse_next(&mut "  $ hi\n  ").unwrap();
        assert!(node == *"$ hi");
    }

    #[test]
    fn test_number() {
        for text in ["1.23", "1.23 $ hi this\n", "6.02e23", "-6.02e+23 $hi"] {
            assert_eq!(number_phrase::<Cst>.parse_next(&mut &*text), Ok(text));
        }
        assert!(number_phrase::<Cst>.parse_next(&mut "foo").is_err());
    }
}
