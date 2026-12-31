use crate::enums::SurfaceType;
use crate::parser::primitives::*;
use crate::syntax_node::syntax_node::SyntaxNode;
use crate::syntax_node::value_node::{ValueNode, ValueType};

use winnow::Parser;
use winnow::Result;
use winnow::ascii::alpha1;
use winnow::combinator::{alt, opt, repeat};
use winnow::stream::AsChar;
use winnow::token::take_while;

fn surface_type<P: Padding>(input: &mut &str) -> Result<ValueNode> {
    node::<P>(
        take_while(1..=3, (AsChar::is_alpha, '\\')),
        ValueNode::from_token_surface_type,
    )
    .parse_next(input)
}

fn surface<P: Padding, D: Depth>(input: &mut &str) -> Result<SyntaxNode> {
    let mut node = SyntaxNode::default();
    // start pad
    let start_pad = opt(padding::<P>).parse_next(input)?.flatten();
    node.insert("start_pad", start_pad.unwrap_or_default().into());
    //surf num
    node.insert("surf_num", uinteger::<P>.parse_next(input)?.into());
    let pointer = opt(integer::<P>).parse_next(input)?;
    node.insert(
        "pointer",
        pointer
            .unwrap_or_else(|| ValueNode::blank(ValueType::Int(None), false))
            .into(),
    );
    // surf type
    node.insert("surface_type", surface_type::<P>.parse_next(input)?.into());
    if D::FULL_PARSE {
        let data = number_sequence::<P>.parse_next(input)?;
        node.insert("data", data.into());
    }

    Ok(node)
}
