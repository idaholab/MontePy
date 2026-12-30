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

trait Padding<'s> {
    fn padding(input: &mut &'s str) -> Option<PaddingNode>;
}

fn dollar_comment<'s>(input: &mut &'s str) -> Result<CommentNode> {
    ((literal("$"), opt(" ")).take(), take_till(0.., '\n'))
        .map(CommentNode::parsed)
        .parse_next(input)
}

/// Parses padding: either an inline `$` comment running to the end of the line,
/// or a run of whitespace. Returns the consumed text.
fn padding<'s>(input: &mut &'s str) -> Result<Option<PaddingNode>> {
    // TODO how to c comment
    // TODO how do we construct and then accumulate?
    // TODO allow for AST to drop spaces
    let mut padding = PaddingNode::default();
    while let Some(node) = opt(alt((
        dollar_comment.map(PaddingElement::from_comment),
        alt((space1.take(), newline.take())).map(PaddingElement::from_text),
    )))
    .parse_next(input)?
    {
        padding.append(node);
    }
    Ok(padding)
}
/*
fn number_phrase<'s>(input: &mut &'s str) -> Result<&'s str> {
    (
        float::<_, f64, _>,
        repeat::<_, _, Vec<&str>, _, _>(0.., padding),
    )
        .take()
        .parse_next(input)
}
*/

#[cfg(test)]
mod test {
    use super::*;

    #[test]
    fn test_padding() {
        assert_eq!(padding.parse_next(&mut "$ hi this\n"), Ok("$ hi this"));
        assert_eq!(padding.parse_next(&mut "$ hi this"), Ok("$ hi this"));
        assert_eq!(padding.parse_next(&mut "    "), Ok("    "));
        assert_eq!(padding.parse_next(&mut "    123"), Ok("    "));
        assert!(padding.parse_next(&mut "124  ").is_err());
    }

    #[test]
    fn test_number() {
        assert_eq!(number_phrase.parse_next(&mut "1.23"), Ok("1.23"));
        assert_eq!(
            number_phrase.parse_next(&mut "1.23 $ hi this\n"),
            Ok("1.23 $ hi this")
        );
        assert_eq!(number_phrase.parse_next(&mut "6.02e23"), Ok("6.02e23"));
        assert_eq!(
            number_phrase.parse_next(&mut "-6.02e+23 $hi"),
            Ok("-6.02e+23 $hi")
        );
        assert!(padding.parse_next(&mut "foo").is_err());
    }
}
