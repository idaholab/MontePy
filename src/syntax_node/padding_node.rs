use crate::syntax_node::constants::BLANK_SPACE_CONTINUE;
use crate::syntax_node::syntax_node::{Node, SyntaxNode, SyntaxNodeEnum};
use crate::syntax_node::value_node::ValueNode;
use pyo3::exceptions::PyValueError;
use pyo3::prelude::*;
use pyo3::types::PyType;
use regex::RegexBuilder;

pub struct CommentNode {
    _node: SyntaxNode,
    _is_dollar: bool,
}

impl CommentNode {
    pub fn new(token: String) -> Self {
        let re = RegexBuilder::new(
            format!(
                r"?P<delim>(\s{{0,{}}}C\s?)|(\$\s?))(?P<contents>.*)",
                BLANK_SPACE_CONTINUE - 1
            )
            .as_str(),
        )
        .case_insensitive(true)
        .build()
        .unwrap();
        let is_dollar = token.to_string().contains("$");
        if let Some(captures) = re.captures(&token) {
            let delim =
                ValueNode::new_str(captures.name("delim").unwrap().as_str().to_string(), None);
            let contents = ValueNode::new_str(
                captures.name("contents").unwrap().as_str().to_string(),
                None,
            );
            Self {
                _node: SyntaxNode::new(
                    vec!["delim", "contents"],
                    vec![
                        SyntaxNodeEnum::ValueNode(delim),
                        SyntaxNodeEnum::ValueNode(contents),
                    ],
                ),
                _is_dollar: is_dollar,
            }
        } else {
            panic!("Invalid comment given: {}", token);
        }
    }
}

impl Node for CommentNode {
    fn format(&self) -> String {
        "".to_string()
    }
}

enum PaddingContentType {
    WhiteSpace(String),
    Comment(CommentNode),
}

pub struct PaddingNode {
    _nodes: Vec<PaddingContentType>,
}
