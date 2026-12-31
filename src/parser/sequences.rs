//! Lists of numbers, with their shortcuts.

use crate::parser::primitives::*;
use crate::syntax_node::list_node::{
    ListItem, ListNode, NumberKind, ShortcutError, ShortcutKind, ShortcutNode,
};
use crate::syntax_node::syntax_node::{Shared, share};
use crate::syntax_node::value_node::ValueNode;

use std::fmt;

use winnow::ModalResult;
use winnow::Parser;
use winnow::combinator::{cut_err, not, opt, terminated};
use winnow::error::{ContextError, ErrMode, FromExternalError, StrContext};
use winnow::stream::AsChar;
use winnow::token::{one_of, take_while};

/// The kind of number a list holds.
pub trait Numeric {
    const KIND: NumberKind;
    const SIGNED: bool;

    /// One value and the padding after it.
    fn value<P: Padding>(input: &mut &str) -> ModalResult<ValueNode>;
}

pub struct Real;
pub struct Integer;
pub struct UInteger;

impl Numeric for Real {
    const KIND: NumberKind = NumberKind::Float;
    const SIGNED: bool = true;
    fn value<P: Padding>(input: &mut &str) -> ModalResult<ValueNode> {
        number::<P>(input)
    }
}

impl Numeric for Integer {
    const KIND: NumberKind = NumberKind::Int;
    const SIGNED: bool = true;
    fn value<P: Padding>(input: &mut &str) -> ModalResult<ValueNode> {
        integer::<P>(input)
    }
}

impl Numeric for UInteger {
    const KIND: NumberKind = NumberKind::Int;
    const SIGNED: bool = false;
    fn value<P: Padding>(input: &mut &str) -> ModalResult<ValueNode> {
        uinteger::<P>(input)
    }
}

/// Why a shortcut couldn't be parsed.
#[derive(Debug)]
pub enum ShortcutParseError {
    JumpNotAllowed,
    /// The count of `nR`, `nI`, `nILOG` or `nJ` must be a positive integer.
    BadCount(String),
    MissingFactor,
    NegativeFactor,
    Node(ShortcutError),
}

impl fmt::Display for ShortcutParseError {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        match self {
            Self::JumpNotAllowed => f.write_str("jumps aren't allowed here"),
            Self::BadCount(count) => {
                write!(f, "a shortcut's count must be a positive integer: {count}")
            }
            Self::MissingFactor => f.write_str("a multiply needs a factor, as in 2M"),
            Self::NegativeFactor => f.write_str("this list can't hold negative numbers"),
            Self::Node(error) => error.fmt(f),
        }
    }
}

impl std::error::Error for ShortcutParseError {}

/// An error that stops the parse: what was read is a shortcut, but it's wrong.
fn error(input: &&str, error: ShortcutParseError) -> ErrMode<ContextError> {
    ErrMode::Cut(ContextError::from_external_error(input, error))
}

/// The error for a jump where there can't be one, marked at the jump.
pub fn jump_not_allowed<'s>(
    input: &mut &'s str,
    token: &ShortcutToken<'s>,
) -> ErrMode<ContextError> {
    *input = token.start;
    error(input, ShortcutParseError::JumpNotAllowed)
}

/// A shortcut as written, without what follows it.
#[derive(Clone, Copy, Debug)]
pub struct ShortcutToken<'s> {
    pub kind: ShortcutKind,
    count: Option<&'s str>,
    letters: &'s str,
    /// The input from the start of the shortcut, to mark errors at.
    start: &'s str,
}

/// Recognizes a shortcut, such as `2R`, `1.5m` or `j`.
///
/// The letters are read as a whole word, so the `i` of `imp` isn't an interpolate.
///
/// ```text
/// shortcut_token = real? letters ![0-9.+-]
/// letters        = 'r' | 'm' | 'j' | 'i' | 'ilog' | 'log'   (* the whole word, in either case *)
/// ```
pub fn shortcut_token<'s>(input: &mut &'s str) -> ModalResult<ShortcutToken<'s>> {
    let kind_of = |letters: &str| match letters.to_ascii_lowercase().as_str() {
        "r" => Some(ShortcutKind::Repeat),
        "m" => Some(ShortcutKind::Multiply),
        "j" => Some(ShortcutKind::Jump),
        "i" => Some(ShortcutKind::Interpolate),
        "ilog" | "log" => Some(ShortcutKind::LogInterpolate),
        _ => None,
    };
    let start = *input;
    let (count, (letters, kind)) = terminated(
        (
            opt(real),
            take_while(1.., AsChar::is_alpha)
                .verify_map(move |letters| kind_of(letters).map(|kind| (letters, kind))),
        ),
        not(one_of(('0'..='9', '.', '+', '-'))),
    )
    .parse_next(input)?;
    Ok(ShortcutToken {
        kind,
        count,
        letters,
        start,
    })
}

/// The node for `token`, reading what follows it from `input`.
///
/// `previous` is the value before the shortcut, which all but a jump start from.
///
/// ```text
/// shortcut = shortcut_token              (* r, m and j *)
///          | shortcut_token value        (* i and ilog; value is that of N *)
/// ```
pub fn shortcut<'s, P: Padding, N: Numeric>(
    input: &mut &'s str,
    token: ShortcutToken<'s>,
    previous: Option<Shared<ValueNode>>,
) -> ModalResult<ShortcutNode> {
    use ShortcutParseError::*;

    // errors in the shortcut itself are marked at its start
    let fail = |input: &mut &'s str, problem| {
        *input = token.start;
        error(input, problem)
    };

    let count = match (token.kind, token.count) {
        (ShortcutKind::Multiply, None) => return Err(fail(input, MissingFactor)),
        (ShortcutKind::Multiply, Some(factor)) => {
            if !N::SIGNED && factor.starts_with('-') {
                return Err(fail(input, NegativeFactor));
            }
            Some(ValueNode::from_token_f64(factor, None))
        }
        (_, None) => None,
        (_, Some(count)) => {
            if !count.bytes().all(|b| b.is_ascii_digit()) || count.bytes().all(|b| b == b'0') {
                return Err(fail(input, BadCount(count.to_string())));
            }
            Some(ValueNode::from_token_i64(count, None))
        }
    };
    let count = count
        .transpose()
        .map_err(|e| ErrMode::Cut(ContextError::from_external_error(input, e)))?
        .map(share);
    let letter = share(ValueNode::from_token_str(token.letters, None));
    let padding = opt(padding::<P>).parse_next(input)?.flatten().map(share);

    // an interpolate's padding is before its end value, which has the padding after it
    let (end, letter_padding, end_pad) = match token.kind {
        ShortcutKind::Interpolate | ShortcutKind::LogInterpolate => {
            // a value may be half read when it fails, so mark all of it
            let start = *input;
            let end = cut_err(N::value::<P>)
                .context(StrContext::Label("interpolate end value"))
                .parse_next(input)
                .inspect_err(|_| *input = start)?;
            (Some(share(end)), padding, None)
        }
        _ => (None, None, padding),
    };

    ShortcutNode::from_parse(
        token.kind,
        count,
        letter,
        previous,
        end,
        letter_padding,
        end_pad,
        N::KIND,
    )
    .map_err(|e| fail(input, Node(e)))
}

/// One or more values and shortcuts.
///
/// Without `JUMPS`, a jump is an error rather than the end of the list.
///
/// ```text
/// sequence = ( shortcut | value )+   (* shortcut first: the 2 of 2r isn't a value *)
/// ```
///
/// A jump is an error unless `JUMPS` is set.
pub fn sequence<P: Padding, N: Numeric, const JUMPS: bool>(
    input: &mut &str,
) -> ModalResult<ListNode> {
    let mut list = ListNode::new(None);
    loop {
        // shortcuts go first, or the `2` of `2r` would be read as a value
        if let Some(token) = opt(shortcut_token).parse_next(input)? {
            if token.kind == ShortcutKind::Jump {
                if !JUMPS {
                    return Err(jump_not_allowed(input, &token));
                }
                let node = shortcut::<P, N>(input, token, None)?;
                list.push(node.into());
                continue;
            }
            // A value moves into the shortcut. A shortcut keeps its last value, and
            // shares it.
            let mut chained = false;
            let previous = match list.len().checked_sub(1).and_then(|last| list.get(last)) {
                Some(ListItem::Shortcut(before)) => {
                    chained = true;
                    before.lock().unwrap().expansion().pop()
                }
                Some(ListItem::Value(_)) => list.remove(list.len() - 1).as_value().cloned(),
                _ => None,
            };
            let mut node = shortcut::<P, N>(input, token, previous)?;
            if chained {
                node.give_up_start();
            }
            list.push(node.into());
        } else if let Some(value) = opt(N::value::<P>).parse_next(input)? {
            list.push(value.into());
        } else {
            break;
        }
    }
    if list.is_empty() {
        return Err(ErrMode::Backtrack(ContextError::new()));
    }
    Ok(list)
}

/// A [`sequence`] of real numbers, without jumps.
///
/// ```text
/// real_sequence = sequence(number)
/// ```
pub fn real_sequence<P: Padding>(input: &mut &str) -> ModalResult<ListNode> {
    sequence::<P, Real, false>(input)
}

/// A [`sequence`] of integers, without jumps.
///
/// ```text
/// integer_sequence = sequence(integer)
/// ```
pub fn integer_sequence<P: Padding>(input: &mut &str) -> ModalResult<ListNode> {
    sequence::<P, Integer, false>(input)
}

/// A [`sequence`] of unsigned integers, without jumps.
///
/// ```text
/// uinteger_sequence = sequence(uinteger)
/// ```
pub fn uinteger_sequence<P: Padding>(input: &mut &str) -> ModalResult<ListNode> {
    sequence::<P, UInteger, false>(input)
}

#[cfg(test)]
mod test {
    use super::*;
    use crate::syntax_node::syntax_node::{Node, Tolerances};

    fn parse(text: &str) -> ListNode {
        match sequence::<Cst, Real, true>.parse(text) {
            Ok(list) => list,
            Err(error) => panic!("{text:?}: {error}"),
        }
    }

    /// Every value of a list, with the shortcuts expanded.
    fn values(list: &ListNode) -> Vec<Option<f64>> {
        let mut values: Vec<Shared<ValueNode>> = Vec::new();
        let mut shared = false;
        for item in list.iter() {
            match item {
                ListItem::Value(value) => values.push(value.clone()),
                ListItem::Shortcut(short) => {
                    values.extend(short.lock().unwrap().expansion());
                }
                _ => shared = true,
            }
        }
        assert!(!shared);
        values
            .iter()
            .map(|value| value.lock().unwrap().get_value_as_f64())
            .collect()
    }

    /// The examples of the MCNP 6.3.1 manual, section 4.4.
    #[test]
    fn test_shortcut_values() {
        for (text, expected) in [
            ("2 4r", &[2., 2., 2., 2., 2.][..]),
            ("1.5 2i 3", &[1.5, 2., 2.5, 3.]),
            ("0.01 2ilog 10", &[0.01, 0.1, 1., 10.]),
            ("0.01 2log 10", &[0.01, 0.1, 1., 10.]),
            ("-0.01 2ilog -10", &[-0.01, -0.1, -1., -10.]),
            ("1 3M 2r", &[1., 3., 3., 3.]),
            ("1 3M I 4", &[1., 3., 3.5, 4.]),
            ("1 3M 3M", &[1., 3., 9.]),
            ("1 2R 2I 2.5", &[1., 1., 1., 1.5, 2., 2.5]),
            ("1 R 2M", &[1., 1., 2.]),
        ] {
            let found = values(&parse(text));
            assert_eq!(found.len(), expected.len(), "{text:?}: {found:?}");
            for (found, expected) in found.iter().zip(expected) {
                assert!((found.unwrap() - expected).abs() < 1e-9, "{text:?}");
            }
        }
        assert_eq!(values(&parse("j 2j 3")), [None, None, None, Some(3.)]);
    }

    #[test]
    fn test_shortcuts_write_what_was_read() {
        for text in [
            "2 4r",
            "2 r ",
            "2 1R",
            "1.5 2i 3\n",
            "0.01 2ILOG 10",
            "0.01 log 10",
            "-0.01 2ilog -10",
            "-1 r 2ilog -1000 $ a\n",
            "1 3M 2r",
            "1 3m i 4",
            "1 3M 3M",
            "1 2R 2I 2.5",
            "1 2i 4 2r",
            "0.1 3m",
            "j",
            "2J 3",
            "1 $ a\n     2r $ b\nc d\n     i\n     5 $ e\n",
        ] {
            assert_eq!(parse(text).format(Tolerances::default()).0, text);
        }
    }

    #[test]
    fn test_bad_shortcuts() {
        for text in [
            "r",
            "m",
            "i 3",
            "1 m",
            "j r",
            "j 2m",
            "1 i",
            "1 0r",
            "1 0j",
            "1 1.5r",
            "1 -1r",
            "1 2r3",
            "1 2i4",
            "0 ilog 10",
            "-1 ilog 10",
        ] {
            assert!(sequence::<Cst, Real, true>.parse(text).is_err(), "{text:?}");
        }
    }

    #[test]
    fn test_jumps_not_allowed() {
        for text in ["j", "1 2j 3"] {
            let error = real_sequence::<Cst>.parse_next(&mut &*text).unwrap_err();
            let ErrMode::Cut(error) = error else {
                panic!("a jump should stop the parse: {error}");
            };
            assert_eq!(error.to_string(), "jumps aren't allowed here", "{text:?}");
        }
    }

    #[test]
    fn test_integer_shortcuts() {
        assert!(integer_sequence::<Cst>.parse("-1 2r 2i -4").is_ok());
        assert!(integer_sequence::<Cst>.parse("1 -2m").is_ok());
        assert!(uinteger_sequence::<Cst>.parse("1 2m").is_ok());
        assert!(uinteger_sequence::<Cst>.parse("1 -2m").is_err());
        // not whole
        assert!(integer_sequence::<Cst>.parse("1 2i 2").is_err());
        assert!(integer_sequence::<Cst>.parse("1 2i 2.5").is_err());
    }

    #[test]
    fn test_sequence_stops_at_a_word() {
        for next in ["imp:n=1", "mat=1", "rho=2", "u=1"] {
            let text = format!("1 2 {next}");
            let mut input = text.as_str();
            real_sequence::<Cst>(&mut input).unwrap();
            assert_eq!(input, next);
        }
    }

    #[test]
    fn test_real_sequence() {
        for text in ["1", "1 2.5 -3e4\n", "1 $ a\n     2"] {
            assert_eq!(parse(text).format(Tolerances::default()).0, text);
        }
        for bad in ["", "a", " 1"] {
            assert!(real_sequence::<Cst>.parse(bad).is_err(), "{bad:?}");
        }
    }

    #[test]
    fn test_integer_sequences() {
        for (text, unsigned) in [("1", true), ("1 2 $ a\n     3\n", true), ("-1 +2", false)] {
            let list = integer_sequence::<Cst>.parse(text).unwrap();
            assert_eq!(list.format(Tolerances::default()).0, text);
            assert_eq!(uinteger_sequence::<Cst>.parse(text).is_ok(), unsigned);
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
}
