use crate::syntax_node::constants::BLANK_SPACE_CONTINUE;
use crate::syntax_node::padding_node::{CommentNode, PaddingElement, PaddingNode};
use crate::syntax_node::syntax_node::{Shared, share};
use crate::syntax_node::value_node::{ValueError, ValueNode};

use winnow::ModalResult;
use winnow::Parser;
use winnow::ascii::{Caseless, digit0, digit1, space1};
use winnow::combinator::{alt, eof, not, opt, peek, repeat, terminated};
use winnow::error::{ContextError, ErrMode, FromExternalError};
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

fn dollar_comment<P: Padding>(input: &mut &str) -> ModalResult<Option<PaddingElement>> {
    ((literal("$"), opt(" ")).take(), take_till(0.., '\n'))
        .map(P::make_comment)
        .parse_next(input)
}

/// A `c` comment. Only valid at the start of a line.
///
/// ```text
/// c_comment = ' '* [cC] ( ' ' | &newline | &eof ) [^\n]*
/// ```
fn c_comment<'s, P: Padding>(input: &mut &'s str) -> ModalResult<Option<PaddingElement>> {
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
///
/// ```text
/// padding        = ( dollar_comment | '&' | [ \t]+ | newline c_comment? )+
/// dollar_comment = '$' ' '? [^\n]*
/// ```
pub fn padding<P: Padding>(input: &mut &str) -> ModalResult<Option<PaddingNode>> {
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

/// Padding that may start with a `c` comment, such as the first line of an input.
///
/// ```text
/// start_padding = c_comment? padding?
/// ```
pub fn start_padding<P: Padding>(input: &mut &str) -> ModalResult<Option<PaddingNode>> {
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
///
/// ```text
/// node(text) = text
/// ```
pub fn node<'s, P: Padding>(
    text: impl Parser<&'s str, &'s str, ErrMode<ContextError>>,
    make: impl Fn(&'s str, Option<Shared<PaddingNode>>) -> std::result::Result<ValueNode, ValueError>,
) -> impl Parser<&'s str, ValueNode, ErrMode<ContextError>> {
    (text, opt(padding::<P>))
        .try_map(move |(text, padding)| make(text, padding.flatten().map(share)))
}

/// The text of a real number: a sign, digits that may have a decimal point, and an
/// exponent. Fortran lets the exponent leave out its `e`, as in `6.02+23`.
///
/// This fails when what follows would have to be part of the number, as in `1.2.3`
/// or `1e`, instead of splitting it.
///
/// ```text
/// real   = sign? ( digit+ ( '.' digit* )? | '.' digit+ ) ( marker digit+ )? ![.eE+-]
/// marker = [eE] sign? | sign
/// ```
pub fn real<'s>(input: &mut &'s str) -> ModalResult<&'s str> {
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
///
/// ```text
/// number = real
/// ```
pub fn number<P: Padding>(input: &mut &str) -> ModalResult<ValueNode> {
    node::<P>(real, ValueNode::from_token_f64).parse_next(input)
}

/// An integer and the padding after it.
///
/// This fails on the start of a real number, such as the `1` of `1.5` or `1+5`,
/// instead of splitting it.
///
/// ```text
/// integer = sign? digit+ ![.eE+-]
/// ```
pub fn integer<P: Padding>(input: &mut &str) -> ModalResult<ValueNode> {
    node::<P>(
        terminated(
            (opt(one_of(['+', '-'])), digit1).take(),
            not(one_of(['.', 'e', 'E', '+', '-'])),
        ),
        ValueNode::from_token_i64,
    )
    .parse_next(input)
}

/// A 0 where an ID is needed, which can't be 0.
#[derive(Debug)]
pub struct ZeroId;

impl std::fmt::Display for ZeroId {
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        f.write_str("this number can't be 0")
    }
}

impl std::error::Error for ZeroId {}

/// Whether a number is 0, with or without a sign.
pub fn is_zero(number: &str) -> bool {
    number
        .trim_start_matches(['+', '-'])
        .bytes()
        .all(|digit| digit == b'0')
}

/// The error for a [`ZeroId`], marked at `start`.
pub fn zero_id<'s>(input: &mut &'s str, start: &'s str) -> ErrMode<ContextError> {
    *input = start;
    ErrMode::Cut(ContextError::from_external_error(input, ZeroId))
}

/// A `(`, `)`, `:` or `#`, and the padding after it.
///
/// The character is kept in every mode, since the text can't be written without it.
///
/// ```text
/// punctuation(mark) = mark
/// ```
pub fn punctuation<'s, P: Padding>(
    mark: &'static str,
) -> impl FnMut(&mut &'s str) -> ModalResult<PaddingNode> {
    move |input| {
        let mut node = PaddingNode::new(literal(mark).parse_next(input)?);
        if let Some(after) = opt(padding::<P>).parse_next(input)?.flatten() {
            node.extend(after);
        }
        Ok(node)
    }
}

/// Something MCNP allows that isn't parsed yet.
#[derive(Debug)]
pub struct Unsupported(pub &'static str);

impl std::fmt::Display for Unsupported {
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        write!(f, "{} aren't supported yet", self.0)
    }
}

impl std::error::Error for Unsupported {}

/// The error for something [`Unsupported`].
pub fn unsupported(input: &&str, what: &'static str) -> ErrMode<ContextError> {
    ErrMode::Cut(ContextError::from_external_error(input, Unsupported(what)))
}

/// A real number whose sign means something, such as a density.
///
/// ```text
/// negatable_float = real
/// ```
pub fn negatable_float<P: Padding>(input: &mut &str) -> ModalResult<ValueNode> {
    node::<P>(real, ValueNode::from_token_negatable_float).parse_next(input)
}

/// What `text` matches, unless it's 0.
///
/// ```text
/// not_zero(text) = text   (* but not all 0 *)
/// ```
pub fn not_zero<'s>(
    mut text: impl Parser<&'s str, &'s str, ErrMode<ContextError>>,
) -> impl Parser<&'s str, &'s str, ErrMode<ContextError>> {
    move |input: &mut &'s str| {
        let start = *input;
        let found = text.parse_next(input)?;
        if is_zero(found) {
            return Err(zero_id(input, start));
        }
        Ok(found)
    }
}

/// The text of an integer whose sign means something.
///
/// ```text
/// signed_digits = sign? digit+ ![.eE+-]
/// ```
fn signed_digits<'s>(input: &mut &'s str) -> ModalResult<&'s str> {
    terminated(
        (opt(one_of(['+', '-'])), digit1).take(),
        not(one_of(['.', 'e', 'E', '+', '-'])),
    )
    .parse_next(input)
}

/// An ID whose sign means something, such as the sense of a surface. It can't be 0.
///
/// ```text
/// negatable_id = sign? digit+ ![.eE+-]   (* not all 0 *)
/// ```
pub fn negatable_id<P: Padding>(input: &mut &str) -> ModalResult<ValueNode> {
    node::<P>(not_zero(signed_digits), ValueNode::from_token_negatable_id).parse_next(input)
}

/// An ID with no sign, which can't be 0. Use [`uinteger`] where 0 is allowed.
///
/// ```text
/// unsigned_id = digit+ ![.eE+-]   (* not all 0 *)
/// ```
pub fn unsigned_id<P: Padding>(input: &mut &str) -> ModalResult<ValueNode> {
    node::<P>(
        not_zero(terminated(digit1, not(one_of(['.', 'e', 'E', '+', '-'])))),
        ValueNode::from_token_i64,
    )
    .parse_next(input)
}

/// The same as [`integer`], but with no sign.
///
/// ```text
/// uinteger = digit+ ![.eE+-]
/// ```
pub fn uinteger<P: Padding>(input: &mut &str) -> ModalResult<ValueNode> {
    node::<P>(
        terminated(digit1, not(one_of(['.', 'e', 'E', '+', '-']))),
        ValueNode::from_token_i64,
    )
    .parse_next(input)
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
    fn test_negatable_id() {
        for (text, value, is_neg) in [("12 $ a\n", 12, false), ("-5", -5, true), ("+5", 5, false)] {
            let node = negatable_id::<Cst>.parse(text).unwrap();
            assert_eq!(node.get_value_as_signed_i64(), Some(value), "{text:?}");
            assert_eq!(node.get_value_as_i64(), Some(value.abs()), "{text:?}");
            assert_eq!(node.is_negative(), Some(is_neg), "{text:?}");
            assert_eq!(written(node), text);
        }
        for zero in ["0", "-0", "+00"] {
            assert!(negatable_id::<Cst>.parse(zero).is_err(), "{zero}");
        }
        assert!(unsigned_id::<Cst>.parse("10 ").is_ok());
        for bad in ["0", "-1"] {
            assert!(unsigned_id::<Cst>.parse(bad).is_err(), "{bad}");
        }
        assert!(uinteger::<Cst>.parse("0").is_ok());
        for bad in ["1.5", "-5.2", "1e5", "j"] {
            assert!(negatable_id::<Cst>.parse(bad).is_err(), "{bad}");
        }
    }

    #[test]
    fn test_uinteger() {
        assert_eq!(written(uinteger::<Cst>.parse("12 ").unwrap()), "12 ");
        for bad in ["-5", "+5", "1.5"] {
            assert!(uinteger::<Cst>.parse(bad).is_err(), "{bad}");
        }
    }

    fn list(input: &mut &str) -> ModalResult<Vec<ValueNode>> {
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
