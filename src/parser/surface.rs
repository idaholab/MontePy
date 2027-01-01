use crate::enums::SurfaceType;
use crate::parser::primitives::*;
use crate::parser::sequences::*;
use crate::syntax_node::syntax_node::SyntaxNode;
use crate::syntax_node::value_node::{ValueNode, ValueType};

use winnow::ModalResult;
use winnow::Parser;
use winnow::ascii::alpha1;
use winnow::combinator::{alt, cut_err, opt, repeat};
use winnow::error::StrContext;
use winnow::stream::AsChar;
use winnow::token::{one_of, take_while};

/// The mnemonic of a surface's type, such as `px`.
///
/// ```text
/// surface_type = [a-zA-Z/]+
/// ```
fn surface_type<P: Padding>(input: &mut &str) -> ModalResult<ValueNode> {
    node::<P>(
        take_while(1.., (AsChar::is_alpha, '/')),
        ValueNode::from_token_surface_type,
    )
    .parse_next(input)
}

/// The surface number, with the `*` or `+` before it that makes it reflecting or white.
///
/// ```text
/// surface_id = [*+]? unsigned_id
/// ```
fn surface_id<P: Padding>(input: &mut &str) -> ModalResult<SyntaxNode> {
    let mut node = SyntaxNode::default();
    let modifier = match opt(one_of(['*', '+']).take()).parse_next(input)? {
        Some(token) => ValueNode::new_as_str(token, None, true),
        None => ValueNode::blank(ValueType::Str(None), true),
    };
    node.insert("modifier", modifier.into());
    node.insert("number", unsigned_id::<P>.parse_next(input)?.into());
    Ok(node)
}

/// A surface input: its number, its transform or periodic pointer, its type, and its
/// data at full depth.
///
/// ```text
/// surface = start_padding? surface_id negatable_id? surface_type real_sequence?
///           (* real_sequence only at full depth *)
/// ```
pub fn surface<P: Padding, D: Depth>(input: &mut &str) -> ModalResult<SyntaxNode> {
    let mut node = SyntaxNode::default();
    // start pad
    let start_pad = opt(start_padding::<P>).parse_next(input)?.flatten();
    node.insert("start_pad", start_pad.unwrap_or_default().into());
    //surf num
    let number = surface_id::<P>
        .context(StrContext::Label("surface number"))
        .parse_next(input)?;
    node.insert("surface_num", number.into());
    // positive is a transform, negative a periodic surface
    let pointer = opt(negatable_id::<P>).parse_next(input)?;
    node.insert(
        "pointer",
        pointer
            .unwrap_or_else(|| ValueNode::blank(ValueType::NegatableId(None, false), false))
            .into(),
    );
    // surf type
    let kind = cut_err(surface_type::<P>)
        .context(StrContext::Label("surface type"))
        .parse_next(input)?;
    node.insert("surface_type", kind.into());
    if D::FULL_PARSE {
        let data = cut_err(real_sequence::<P>)
            .context(StrContext::Label("surface data"))
            .parse_next(input)?;
        node.insert("data", data.into());
    }

    Ok(node)
}

#[cfg(test)]
mod test {
    use super::*;
    use crate::syntax_node::syntax_node::{Node, Shared, SyntaxNodeEnum, Tolerances};

    /// The text a node writes.
    fn written(node: &impl Node) -> String {
        node.format(Tolerances::default()).0
    }

    /// The `ValueNode` at `key`, as its integer and string values.
    fn value(tree: &SyntaxNode, key: &str) -> (Option<i64>, Option<String>) {
        let Some(SyntaxNodeEnum::ValueNode(node)) = tree.get(key) else {
            panic!("no value node at {key}");
        };
        let node = node.lock().unwrap();
        (
            node.get_value_as_i64(),
            node.get_value_as_str().map(str::to_string),
        )
    }

    /// The child tree at `key`.
    fn child(tree: &SyntaxNode, key: &str) -> Shared<SyntaxNode> {
        let Some(SyntaxNodeEnum::SyntaxNode(node)) = tree.get(key) else {
            panic!("no syntax node at {key}");
        };
        node.clone()
    }

    fn number_of(tree: &SyntaxNode) -> Option<i64> {
        value(&child(tree, "surface_num").lock().unwrap(), "number").0
    }

    fn full(text: &str) -> SyntaxNode {
        surface::<Cst, Full>
            .parse(text)
            .unwrap_or_else(|error| panic!("{text:?}: {error}"))
    }

    #[test]
    fn test_surface_type() {
        for (text, mnemonic) in [
            ("px", "PX"),
            ("PX ", "PX"),
            ("So  $ a\n", "SO"),
            ("s\nc b", "S"),
            ("box", "BOX"),
        ] {
            let node = surface_type::<Cst>.parse(text).unwrap();
            assert_eq!(node.get_value_as_str(), Some(mnemonic), "{text:?}");
            assert_eq!(written(&node), text);
        }
        for bad in ["", "q", "boxx", "pxpy", "5", " px"] {
            assert!(surface_type::<Cst>.parse(bad).is_err(), "{bad:?}");
        }
    }

    #[test]
    fn test_surface_type_with_a_slash() {
        for text in ["c/x", "C/Y ", "c/z", "k/x", "K/Y", "k/z "] {
            let node = surface_type::<Cst>.parse(text).unwrap();
            assert_eq!(written(&node), text);
        }
    }

    #[test]
    fn test_surface_id_number() {
        for text in ["1", "12 ", "99999999  $ a\n"] {
            let tree = surface_id::<Cst>.parse(text).unwrap();
            assert_eq!(
                value(&tree, "number").0,
                text.split_whitespace().next().map(|n| n.parse().unwrap())
            );
            assert_eq!(written(&tree), text);
        }
        for bad in ["", "*", "-1", "1.5", "px", "**1"] {
            assert!(surface_id::<Cst>.parse(bad).is_err(), "{bad:?}");
        }
    }

    #[test]
    fn test_surface_id_modifier() {
        for (text, modifier) in [("*1 ", Some("*")), ("+1 ", Some("+")), ("1 ", None)] {
            let tree = surface_id::<Cst>.parse(text).unwrap();
            assert_eq!(value(&tree, "modifier").1.as_deref(), modifier, "{text:?}");
            assert_eq!(written(&tree), text);
        }
    }

    #[test]
    fn test_surface() {
        let tree = full("1 px 5.0");
        assert_eq!(number_of(&tree), Some(1));
        assert_eq!(value(&tree, "pointer"), (None, None));
        assert_eq!(value(&tree, "surface_type").1.as_deref(), Some("PX"));
        let Some(SyntaxNodeEnum::List(data)) = tree.get("data") else {
            panic!("no data");
        };
        assert_eq!(written(&*data.lock().unwrap()), "5.0");
        assert!(matches!(
            tree.get("start_pad"),
            Some(SyntaxNodeEnum::PaddingNode(padding)) if padding.lock().unwrap().is_empty()
        ));
    }

    #[test]
    fn test_surface_pointer() {
        // positive is a transform, negative a periodic surface
        for (text, number, is_neg) in [("1 2 px 5", 2, false), ("1 -2 px 5", 2, true)] {
            let tree = full(text);
            assert_eq!(value(&tree, "pointer").0, Some(number), "{text:?}");
            let Some(SyntaxNodeEnum::ValueNode(pointer)) = tree.get("pointer") else {
                panic!("no pointer");
            };
            assert_eq!(pointer.lock().unwrap().is_negative(), Some(is_neg));
            assert_eq!(number_of(&tree), Some(1));
        }
    }

    #[test]
    fn test_surface_writes_what_was_read() {
        for text in [
            "1 px 5",
            "1 PX 5\n",
            "  1 so 4 $ hi\n",
            "10 2 s 1 2.5 -3e4 6.02+23",
            "1 -2 pz 0\n",
            "1 gq 1 2 3 4 5\n     6 7 8 9 10\n",
            "1\nc between\n     px\n     5",
            "c note\n1 px 5",
            "c one\nc two\n1 px 5 $ end",
            "$ note\n1 px 5",
        ] {
            assert_eq!(written(&full(text)), text);
        }
    }

    #[test]
    fn test_surface_writes_modifiers_and_slashes() {
        for text in ["*1 px 5", "+1 px 5", "1 c/x 1 2 3", "*2 1 k/z 0 0 0 1 1"] {
            assert_eq!(written(&full(text)), text);
        }
    }

    #[test]
    fn test_surface_bad() {
        for text in [
            "",
            "px 5",
            "1",
            "1 5",
            "1 zz 5",
            "1 px",
            "-1 px 5",
            "1.5 px 5",
            "1 2 3 px 5",
            "1 px 5 foo",
        ] {
            assert!(surface::<Cst, Full>.parse(text).is_err(), "{text:?}");
        }
    }

    #[test]
    fn test_surface_jit() {
        let mut input = "c note\n1 -2 px $ a\n 5";
        let tree = surface::<Ast, Jit>.parse_next(&mut input).unwrap();
        assert_eq!(number_of(&tree), Some(1));
        assert_eq!(value(&tree, "pointer").0, Some(2));
        assert_eq!(value(&tree, "surface_type").1.as_deref(), Some("PX"));
        // the data is neither built nor consumed
        assert!(tree.get("data").is_none());
        assert_eq!(input, "5");
        // so it isn't checked either
        for text in ["1 px", "1 px not numbers"] {
            assert!(
                surface::<Ast, Jit>.parse_next(&mut &*text).is_ok(),
                "{text:?}"
            );
        }
    }

    #[test]
    fn test_surface_ast_keeps_values() {
        let tree = surface::<Ast, Full>.parse("c a\n1 2 px 5 $ b\n").unwrap();
        assert_eq!(number_of(&tree), Some(1));
        assert_eq!(value(&tree, "pointer").0, Some(2));
        assert!(tree.comments().is_empty());

        let tree = surface::<AstComment, Full>
            .parse("c a\n1 2 px 5 $ b\n")
            .unwrap();
        assert_eq!(tree.comments().len(), 2);
    }
}
