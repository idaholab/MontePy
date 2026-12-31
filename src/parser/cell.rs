//! A cell input (manual section 5.2).
//!
//! ```text
//! cell     = start_padding? unsigned_id ( like_but | material geometry parameters )
//!            (* at JIT depth, stops at the material *)
//! like_but = 'like' unsigned_id 'but' parameters   (* names from LikeParameter *)
//! material = uinteger negatable_float?             (* no density if the material is 0 *)
//! ```

use crate::enums::{CellParameter, LikeParameter};
use crate::parser::geometry::geometry;
use crate::parser::parameters::parameters;
use crate::parser::primitives::*;
use crate::syntax_node::syntax_node::{SyntaxNode, SyntaxNodeEnum};
use crate::syntax_node::value_node::{ValueNode, ValueType};

use winnow::ModalResult;
use winnow::Parser;
use winnow::ascii::Caseless;
use winnow::combinator::{cut_err, opt, peek};
use winnow::error::{StrContext, StrContextValue};

/// A word the text can't be written without, such as `like`.
///
/// ```text
/// keyword(word) = word   (* in either case *)
/// ```
fn keyword<P: Padding>(word: &'static str) -> impl FnMut(&mut &str) -> ModalResult<ValueNode> {
    move |input| {
        node::<P>(Caseless(word), |found, padding| {
            Ok(ValueNode::from_token_str(found, padding))
        })
        .parse_next(input)
    }
}

/// The `like n but` part of a cell, after its number.
///
/// What the cell takes from cell `n` is left to whoever has both.
///
/// ```text
/// like_but = 'like' unsigned_id 'but' parameters
/// ```
fn like_but<P: Padding>(input: &mut &str, node: &mut SyntaxNode) -> ModalResult<()> {
    let like = keyword::<P>("like").parse_next(input)?;
    node.insert("like", like.into());
    let parent = cut_err(unsigned_id::<P>)
        .context(StrContext::Label("cell number after `like`"))
        .parse_next(input)?;
    node.insert("parent_num", parent.into());
    let but = cut_err(keyword::<P>("but"))
        .context(StrContext::Label("`like n but` cell"))
        .context(StrContext::Expected(StrContextValue::StringLiteral("but")))
        .parse_next(input)?;
    node.insert("but", but.into());
    let parameters = parameters::<LikeParameter, P>(input)?;
    node.insert("parameters", parameters.into());
    Ok(())
}

/// A cell, keyed as `montepy/input_parser/cell_parser.py` does.
///
/// At [`Jit`] depth only the cell and material numbers are read, and the rest of the
/// input is left. A `like n but` cell then has no material.
///
/// A `like n but` cell has the keys `like`, `parent_num`, `but` and `parameters` after
/// its number, and no material or geometry.
///
///
/// ```text
/// cell = start_padding? unsigned_id ( like_but | material geometry parameters )
/// ```
pub fn cell<P: Padding, D: Depth>(input: &mut &str) -> ModalResult<SyntaxNode> {
    let mut node = SyntaxNode::default();
    let start_pad = opt(start_padding::<P>).parse_next(input)?.flatten();
    node.insert("start_pad", start_pad.unwrap_or_default().into());
    let number = cut_err(unsigned_id::<P>)
        .context(StrContext::Label("cell number"))
        .parse_next(input)?;
    node.insert("cell_num", number.into());

    if opt(peek(Caseless("like"))).parse_next(input)?.is_some() {
        if D::FULL_PARSE {
            like_but::<P>(input, &mut node)?;
        }
        return Ok(node);
    }

    let mat_number = cut_err(uinteger::<P>)
        .context(StrContext::Label("material number"))
        .parse_next(input)?;
    let void = mat_number.get_value_as_i64() == Some(0);
    let mut material = SyntaxNode::default();
    material.insert("mat_number", mat_number.into());
    if !D::FULL_PARSE {
        node.insert("material", material.into());
        return Ok(node);
    }

    // a void has no density
    let density = if void {
        ValueNode::blank(ValueType::NegatableFloat(None, false), false)
    } else {
        cut_err(negatable_float::<P>)
            .context(StrContext::Label("density"))
            .parse_next(input)?
    };
    material.insert("density", density.into());
    node.insert("material", material.into());

    let geometry = cut_err(geometry::<P>)
        .context(StrContext::Label("geometry"))
        .parse_next(input)?;
    node.insert("geometry", SyntaxNodeEnum::Geometry(geometry));
    let parameters = parameters::<CellParameter, P>(input)?;
    node.insert("parameters", parameters.into());
    Ok(node)
}

#[cfg(test)]
mod test {
    use super::*;
    use crate::parser::error::{ParsingError, Source, parse};
    use crate::syntax_node::syntax_node::{Node, Shared, Tolerances};

    fn read(text: &str) -> Result<SyntaxNode, ParsingError> {
        let source = Source {
            path: "",
            first_line: 1,
        };
        parse(cell::<Cst, Full>, text, source)
    }

    fn written(node: &SyntaxNode) -> String {
        node.format(Tolerances::default()).0
    }

    fn material(node: &SyntaxNode) -> Shared<SyntaxNode> {
        let Some(SyntaxNodeEnum::SyntaxNode(material)) = node.get("material") else {
            panic!("no material");
        };
        material.clone()
    }

    fn value(node: &SyntaxNode, key: &str) -> Shared<ValueNode> {
        let Some(SyntaxNodeEnum::ValueNode(value)) = node.get(key) else {
            panic!("no value at {key}");
        };
        value.clone()
    }

    #[test]
    fn test_cell_writes_what_was_read() {
        for text in [
            "1 0 -1",
            "c a cell\n10 5 -2.7 -1 2 (3:4) #5 imp:n=1 u=2 $ end\n",
            "2 1 6.02-2 -1.1 : 2\n     imp:n,p=1\n     vol=3.5",
            "3 0 -1 *trcl=(0 0 1) fill=2 (1) lat=1 imp:n=0",
            "4 0 1 2i 4 fill=0:1 0:0 0:0 1 2 ext:n=s",
            "5 0 #(1 -2) tmp1=2.5-8 wwn1:n=1 pd1=0.5 nonu=1",
        ] {
            let node = read(text).unwrap_or_else(|error| panic!("{error}"));
            assert_eq!(written(&node), text);
        }
    }

    #[test]
    fn test_cell_like_but() {
        for text in [
            "2 like 1 but u=3",
            "c a\n2 LIKE 1 BUT mat=3 rho=-2.7 imp:n=1 $ end\n",
            "3 like 2 but\n     *trcl=(1 0 0) mat 0",
            "4 like 1 but",
        ] {
            let node = read(text).unwrap_or_else(|error| panic!("{error}"));
            assert_eq!(written(&node), text);
            assert!(node.get("material").is_none());
        }
        let node = read("2 like 1 but rho=-2.7").unwrap();
        let parent = value(&node, "parent_num");
        assert_eq!(parent.lock().unwrap().get_value_as_i64(), Some(1));
    }

    #[test]
    fn test_cell_values() {
        let node = read("7 3 -2.7 1 imp:n=1").unwrap();
        assert_eq!(
            value(&node, "cell_num").lock().unwrap().get_value_as_i64(),
            Some(7)
        );
        let material_node = material(&node);
        let material_node = material_node.lock().unwrap();
        let density = value(&material_node, "density");
        let density = density.lock().unwrap();
        assert_eq!(density.is_negative(), Some(true));
        assert_eq!(density.get_value_as_f64(), Some(2.7));

        let void = read("7 0 1").unwrap();
        let material_node = material(&void);
        let material_node = material_node.lock().unwrap();
        assert!(!value(&material_node, "density").lock().unwrap().has_value());
    }

    #[test]
    fn test_cell_errors() {
        for (text, message) in [
            ("0 0 1", "can't be 0"),
            ("a 0 1", "invalid cell number"),
            ("1 x 1", "invalid material number"),
            ("1 2 x", "invalid density"),
            ("1 0", "invalid geometry"),
            ("1 0 1 foo=2", "not expected here"),
            ("1 0 1 u=1 u=2", "multiple values"),
            ("1 0 1 mat=2", "not expected here"),
            ("1 0 1 rho=-2", "not expected here"),
            ("2 like x but u=3", "invalid cell number after `like`"),
            ("2 like 0 but u=3", "can't be 0"),
            ("2 like 1 u=3", "invalid `like n but` cell"),
            ("2 like 1 but 3", "not expected here"),
            ("2 like 1 but mat=1 mat=2", "multiple values"),
        ] {
            let Err(error) = read(text) else {
                panic!("{text:?} should fail");
            };
            assert!(error.message.contains(message), "{text:?}: {error}");
        }
    }

    #[test]
    fn test_cell_jit() {
        for (text, rest, has_material) in [
            ("c a\n12 3 -1.0 not parsed", "-1.0 not parsed", true),
            ("12 like 1 but u=1", "like 1 but u=1", false),
        ] {
            let mut input = text;
            let node = cell::<Cst, Jit>(&mut input).unwrap();
            assert_eq!(input, rest);
            assert_eq!(node.get("material").is_some(), has_material);
            assert!(node.get("geometry").is_none());
        }
    }
}
