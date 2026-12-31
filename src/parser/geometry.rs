//! The geometry of a cell (manual section 5.2). Binding is tightest first: complement
//! and parentheses, then intersection (a space), then union (`:`). So `1 (3:4)` is `1`
//! and the union, and `#1 2` is the complement of 1, intersected with 2.
//!
//! ```text
//! geometry     = union
//! union        = intersection ( ':' intersection )*
//! intersection = factor ( shortcut | factor )*   (* shortcut first: the 2 of 2r isn't a surface *)
//! factor       = surface | group | complement
//! group        = '(' union ')'
//! complement   = '#' ( group | cell )
//! surface      = sign? digit+ ( '.' digit+ )?    (* a facet with a '.' *)
//! cell         = digit+                          (* not all 0 *)
//! shortcut     = (* see sequences; only after a surface *)
//! ```
//!
//! The trees are shaped as `montepy/input_parser/cell_parser.py` makes them.

use std::sync::Arc;

use crate::parser::primitives::*;
use crate::parser::sequences::*;
use crate::syntax_node::geometry_tree::{GeometryChild, GeometryTree, Operator};
use crate::syntax_node::list_node::{NumberKind, ShortcutKind};
use crate::syntax_node::padding_node::PaddingNode;
use crate::syntax_node::syntax_node::{Shared, share};
use crate::syntax_node::value_node::ValueNode;

use winnow::ModalResult;
use winnow::Parser;
use winnow::ascii::digit1;
use winnow::combinator::{cut_err, not, opt, preceded, terminated};
use winnow::error::{ContextError, ErrMode, StrContext, StrContextValue};
use winnow::token::one_of;

/// A surface number, with its sense.
struct SurfaceNumber;

impl Numeric for SurfaceNumber {
    const KIND: NumberKind = NumberKind::Int;
    const SIGNED: bool = true;
    fn value<P: Padding>(input: &mut &str) -> ModalResult<ValueNode> {
        negatable_id::<P>(input)
    }
}

/// A surface or one facet of it, such as `-5` or `5.2`.
///
/// This fails when it runs into a letter, so the `2` of `2r` isn't a surface.
///
/// ```text
/// surface = sign? digit+ ( '.' digit+ )?   (* not followed by a letter, '.', '+' or '-' *)
/// ```
fn surface<P: Padding>(input: &mut &str) -> ModalResult<GeometryChild> {
    // a number may be half read when this fails, so put all of it back
    let start = *input;
    let (number, facet) = terminated(
        (
            (opt(one_of(['+', '-'])), digit1).take(),
            opt(preceded(".", digit1)),
        ),
        not(one_of(('.', '+', '-', 'a'..='z', 'A'..='Z'))),
    )
    .parse_next(input)
    .inspect_err(|_: &ErrMode<ContextError>| *input = start)?;
    // surfaces and facets both count from 1
    if is_zero(number) || facet.is_some_and(is_zero) {
        return Err(zero_id(input, start));
    }
    let padding = opt(padding::<P>).parse_next(input)?.flatten().map(share);

    let wrong = |_| ErrMode::Cut(ContextError::new());
    Ok(match facet {
        None => GeometryChild::Leaf(share(
            ValueNode::from_token_negatable_id(number, padding).map_err(wrong)?,
        )),
        Some(facet) => GeometryChild::Facet {
            number: share(ValueNode::from_token_negatable_id(number, None).map_err(wrong)?),
            facet: share(ValueNode::from_token_i64(facet, padding).map_err(wrong)?),
        },
    })
}

/// The number of a complemented cell.
///
/// ```text
/// cell = digit+ ![.eE+-]   (* not all 0 *)
/// ```
fn cell_number<P: Padding>(input: &mut &str) -> ModalResult<GeometryChild> {
    let number = node::<P>(
        not_zero(terminated(digit1, not(one_of(['.', 'e', 'E', '+', '-'])))),
        ValueNode::from_token_negatable_id,
    )
    .parse_next(input)?;
    Ok(GeometryChild::Leaf(share(number)))
}

/// Parentheses and what's in them.
///
/// ```text
/// group = '(' union ')'
/// ```
fn group<P: Padding>(input: &mut &str) -> ModalResult<GeometryChild> {
    let open = punctuation::<P>("(").map(share).parse_next(input)?;
    let inner = cut_err(union::<P>)
        .context(StrContext::Label("geometry in parentheses"))
        .parse_next(input)?;
    let close = cut_err(punctuation::<P>(")").map(share))
        .context(StrContext::Label("parentheses"))
        .context(StrContext::Expected(StrContextValue::CharLiteral(')')))
        .parse_next(input)?;
    Ok(tree(
        Operator::Group,
        vec![
            ("start_pad", GeometryChild::Padding(open)),
            ("left", GeometryChild::Tree(shifted(inner))),
            ("end_pad", GeometryChild::Padding(close)),
        ],
    ))
}

/// The complement of a cell or of a group.
///
/// ```text
/// complement = '#' ( group | cell )
/// ```
fn complement<P: Padding>(input: &mut &str) -> ModalResult<GeometryChild> {
    let mark = punctuation::<P>("#").map(share).parse_next(input)?;
    let inner = cut_err(|input: &mut &str| match input.starts_with('(') {
        true => group::<P>(input),
        false => cell_number::<P>(input),
    })
    .context(StrContext::Label("complement"))
    .context(StrContext::Expected(StrContextValue::Description(
        "a cell number or `(`",
    )))
    .parse_next(input)?;
    Ok(tree(
        Operator::Complement,
        vec![("operator", GeometryChild::Padding(mark)), ("left", inner)],
    ))
}

/// One operand: a surface, a group, or a complement.
///
/// ```text
/// factor = surface | group | complement   (* the first character tells which *)
/// ```
fn factor<P: Padding>(input: &mut &str) -> ModalResult<GeometryChild> {
    match input.chars().next() {
        Some('#') => complement::<P>(input),
        Some('(') => group::<P>(input),
        _ => surface::<P>(input),
    }
}

fn tree(operator: Operator, children: Vec<(&str, GeometryChild)>) -> GeometryChild {
    GeometryChild::Tree(share(GeometryTree::new(operator, children)))
}

/// A tree for `child`, wrapping it if it's a single number.
fn shifted(child: GeometryChild) -> Shared<GeometryTree> {
    match child {
        GeometryChild::Tree(tree) => tree,
        leaf => share(GeometryTree::new(Operator::Shift, vec![("left", leaf)])),
    }
}

fn intersect(left: GeometryChild, right: GeometryChild) -> GeometryChild {
    tree(
        Operator::Intersection,
        vec![
            ("left", left),
            // the space is kept by what's before it
            (
                "operator",
                GeometryChild::Padding(share(PaddingNode::default())),
            ),
            ("right", right),
        ],
    )
}

/// The surface a shortcut after `factor` would start from.
fn plain_surface(factor: &GeometryChild) -> Option<Shared<ValueNode>> {
    match factor {
        GeometryChild::Leaf(leaf) => Some(Arc::clone(leaf)),
        _ => None,
    }
}

/// Operands next to each other, which is an intersection. A shortcut may follow a surface.
///
/// ```text
/// intersection = factor ( shortcut | factor )*
/// ```
fn intersection<P: Padding>(input: &mut &str) -> ModalResult<GeometryChild> {
    // nothing is before a shortcut here, so it can only be a mistake
    if let Some(token) = opt(shortcut_token).parse_next(input)? {
        if token.kind == ShortcutKind::Jump {
            return Err(jump_not_allowed(input, &token));
        }
        shortcut::<P, SurfaceNumber>(input, token, None)?;
    }
    let mut term = factor::<P>(input)?;
    let mut previous = plain_surface(&term);
    loop {
        // shortcuts go first, or the `2` of `2r` would be read as a surface
        let start = *input;
        if let Some(token) = opt(shortcut_token).parse_next(input)? {
            if token.kind == ShortcutKind::Jump {
                return Err(jump_not_allowed(input, &token));
            }
            let short = share(shortcut::<P, SurfaceNumber>(input, token, previous.take())?);
            // the first value is the surface before, which is already in the tree
            let values = short.lock().unwrap().expansion();
            // a factor of 0 makes one
            let zero =
                |value: &Shared<ValueNode>| value.lock().unwrap().get_value_as_i64() == Some(0);
            if values.iter().any(zero) {
                return Err(zero_id(input, start));
            }
            for value in values.iter().skip(1) {
                term = intersect(term, GeometryChild::Leaf(Arc::clone(value)));
            }
            previous = values.last().cloned();
            if let GeometryChild::Tree(tree) = &term {
                tree.lock().unwrap().add_shortcut(short);
            }
        } else if let Some(next) = opt(factor::<P>).parse_next(input)? {
            previous = plain_surface(&next);
            term = intersect(term, next);
        } else {
            return Ok(term);
        }
    }
}

/// Intersections separated by `:`.
///
/// ```text
/// union = intersection ( ':' intersection )*
/// ```
fn union<P: Padding>(input: &mut &str) -> ModalResult<GeometryChild> {
    let mut term = intersection::<P>(input)?;
    while let Some(mark) = opt(punctuation::<P>(":").map(share)).parse_next(input)? {
        let right = cut_err(intersection::<P>)
            .context(StrContext::Label("union"))
            .parse_next(input)?;
        term = tree(
            Operator::Union,
            vec![
                ("left", GeometryChild::Tree(shifted(term))),
                ("operator", GeometryChild::Padding(mark)),
                ("right", right),
            ],
        );
    }
    Ok(term)
}

/// The geometry of a cell, up to what can't be part of it.
///
/// ```text
/// geometry = union
/// ```
pub fn geometry<P: Padding>(input: &mut &str) -> ModalResult<Shared<GeometryTree>> {
    union::<P>.map(shifted).parse_next(input)
}

#[cfg(test)]
mod test {
    use super::*;
    use crate::parser::error::{Source, parse};
    use crate::syntax_node::syntax_node::{Node, Tolerances};
    use crate::syntax_node::value_node::ValueType;

    fn read(text: &str) -> Shared<GeometryTree> {
        let source = Source {
            path: "",
            first_line: 1,
        };
        match parse(geometry::<Cst>, text, source) {
            Ok(tree) => tree,
            Err(error) => panic!("{error}"),
        }
    }

    fn written(tree: &Shared<GeometryTree>) -> String {
        tree.lock().unwrap().format(Tolerances::default()).0
    }

    /// The tree written with its grouping shown, to check what binds to what.
    fn shape(child: &GeometryChild) -> String {
        match child {
            GeometryChild::Leaf(leaf) => leaf
                .lock()
                .unwrap()
                .get_value_as_signed_i64()
                .unwrap()
                .to_string(),
            GeometryChild::Facet { number, facet } => format!(
                "{}.{}",
                number.lock().unwrap().get_value_as_signed_i64().unwrap(),
                facet.lock().unwrap().get_value_as_i64().unwrap()
            ),
            GeometryChild::Padding(_) => String::new(),
            GeometryChild::Tree(tree) => shape_of(tree),
        }
    }

    fn shape_of(tree: &Shared<GeometryTree>) -> String {
        let tree = tree.lock().unwrap();
        let left = shape(tree.left().unwrap());
        let right = tree.right().map(shape).unwrap_or_default();
        match tree.operator() {
            Operator::Shift => left,
            Operator::Intersection => format!("[{left} {right}]"),
            Operator::Union => format!("[{left}:{right}]"),
            Operator::Group => format!("({left})"),
            Operator::Complement => format!("#{left}"),
        }
    }

    #[test]
    fn test_geometry_precedence() {
        for (text, expected) in [
            ("1", "1"),
            ("-1 2 +3", "[[-1 2] 3]"),
            ("1:2:3", "[[1:2]:3]"),
            ("1 2:3 4", "[[1 2]:[3 4]]"),
            ("1 (2:3)", "[1 ([2:3])]"),
            ("#1 2:3", "[[#1 2]:3]"),
            ("#(1:2) 3", "[#([1:2]) 3]"),
            ("(1)(2)", "[(1) (2)]"),
            ("-5.2 5.1", "[-5.2 5.1]"),
        ] {
            assert_eq!(shape_of(&read(text)), expected, "{text:?}");
        }
    }

    #[test]
    fn test_geometry_writes_what_was_read() {
        for text in [
            "1",
            "-1 2 +3 ",
            "1 : -2 $ a\n     3",
            "( 1 : 2 ) ( -3 )",
            "(1)(2)",
            "1(2)#3",
            "#5 # ( 1 2 )",
            "((1:2):(3 4)) 5\n",
            "1\nc between\n     2",
            "-5.2 (1000.6:+3.1) 4",
            "1 2r",
            "-1 2i -4 $ a",
            "1 2i 4 2r 8",
            "1 1ilog 100",
            "2 2m 1m",
            "(1 3r:5) 6",
            "1 2r 7.1 8",
        ] {
            assert_eq!(written(&read(text)), text);
        }
    }

    fn surfaces(text: &str) -> Vec<i64> {
        read(text)
            .lock()
            .unwrap()
            .leaves()
            .iter()
            .map(|leaf| leaf.lock().unwrap().get_value_as_signed_i64().unwrap())
            .collect()
    }

    #[test]
    fn test_geometry_shortcuts() {
        for (text, expected) in [
            ("-3 2r", &[-3, -3, -3][..]),
            ("-1 2i -4", &[-1, -2, -3, -4]),
            ("2 2m 7", &[2, 4, 7]),
            ("1 2i 4 2r 8", &[1, 2, 3, 4, 4, 4, 8]),
            ("1 1r 1i 3", &[1, 1, 2, 3]),
        ] {
            assert_eq!(surfaces(text), expected, "{text:?}");
        }
    }

    #[test]
    fn test_geometry_changed_sense_is_written() {
        let tree = read("-1 2i -4");
        let leaves = tree.lock().unwrap().leaves();
        leaves[1]
            .lock()
            .unwrap()
            .set_value(ValueType::NegatableId(Some(2), false))
            .unwrap();
        assert_eq!(written(&tree), "-1 2 -3 -4");
    }

    #[test]
    fn test_geometry_stops_at_parameters() {
        for next in ["imp:n=1", "u=1", "*fill=2", "mat=1", "rho=2"] {
            let text = format!("1 -2 {next}");
            let mut input = text.as_str();
            geometry::<Cst>(&mut input).unwrap();
            assert_eq!(input, next);
        }
    }

    #[test]
    fn test_geometry_errors() {
        for (text, column, message) in [
            ("(1 2", 5, "ended prematurely"),
            ("1 )", 3, "not expected here"),
            ("()", 2, "geometry in parentheses"),
            ("1 : ", 4, "invalid union"),
            ("1 :: 2", 4, "invalid union"),
            ("#-1", 2, "invalid complement"),
            ("1 2j 3", 3, "jumps aren't allowed here"),
            ("2r 1", 1, "needs a number before it"),
            ("(1 2) 2r", 7, "needs a number before it"),
            ("5.1 2r", 5, "needs a number before it"),
            ("1:2r", 3, "needs a number before it"),
            ("-1 1i 3", 4, "ends with the same sign"),
            ("5 1i 5.3", 6, "invalid interpolate end value"),
            ("1.5.2", 1, "not expected here"),
            ("0", 1, "can't be 0"),
            ("1 -0", 3, "can't be 0"),
            ("1:0.1", 3, "can't be 0"),
            ("5.0", 1, "can't be 0"),
            ("#0", 2, "can't be 0"),
            ("1 1i 0", 6, "can't be 0"),
            ("1 0m", 3, "can't be 0"),
            ("(1 2) 3r (4)", 7, "needs a number before it"),
        ] {
            let source = Source {
                path: "",
                first_line: 1,
            };
            let Err(error) = parse(geometry::<Cst>, text, source) else {
                panic!("{text:?} should fail");
            };
            assert!(error.message.contains(message), "{text:?}: {error}");
            assert_eq!(error.column, column, "{text:?}: {error}");
        }
    }

    #[test]
    fn test_geometry_without_padding_kept() {
        let tree = geometry::<Ast>.parse("(1 : 2) 3").unwrap();
        // parentheses keep it apart without a space
        assert_eq!(written(&tree), "(1:2)3");
    }
}
