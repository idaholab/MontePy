use crate::syntax_node::constants::BLANK_SPACE_CONTINUE;
use crate::syntax_node::syntax_node::{Formatted, Node, SyntaxNode, SyntaxNodeEnum, Tolerances};
use crate::syntax_node::value_node::{StrSpan, ValueNode};
use regex::{Match, Regex, RegexBuilder};
use std::sync::LazyLock;
use serde::{Deserialize, Serialize};

#[derive(Clone, Debug, Serialize, Deserialize)]
pub struct CommentNode {
    _node: SyntaxNode,
    _is_dollar: bool,
}

impl CommentNode {
    pub fn new(token: StrSpan) -> Self {
        const RE: LazyLock<Regex> = LazyLock::new(|| {
            RegexBuilder::new(
                format!(
                    r"?P<delim>(\s{{0,{}}}C\s?)|(\$\s?))(?P<contents>.*)",
                    BLANK_SPACE_CONTINUE - 1
                )
                .as_str(),
            )
            .case_insensitive(true)
            .build()
            .unwrap()
        });
        let match_to_node = |re_match: Match| -> ValueNode {
            let start = token.start() + re_match.start();
            let end = token.start() + re_match.end();
            ValueNode::new_as_str(token.sub_slice(start, end), None, false)
        };
        let is_dollar = token.to_string().contains("$");
        if let Some(captures) = RE.captures(token.to_str()) {
            let delim = match_to_node(captures.name("delim").unwrap());
            let contents = match_to_node(captures.name("contents").unwrap());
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
            panic!("Invalid comment given: {}", token.to_str());
        }
    }
}

impl Node for CommentNode {
    fn format(&mut self, _tolerances: Tolerances) -> Formatted {
        ("".to_string(), None)
    }
}

#[derive(Clone, Debug, Serialize, Deserialize)]
enum PaddingContentType {
    WhiteSpace(String),
    Comment(CommentNode),
}

#[derive(Clone, Debug, Serialize, Deserialize)]
pub struct PaddingNode {
    _nodes: Vec<PaddingContentType>,
}

// TODO: padding isn't ported yet. These are what `ValueNode::format` needs.
impl PaddingNode {
    pub fn new(_text: &str) -> Self {
        todo!("padding isn't ported yet")
    }

    pub fn append(&mut self, _text: &str) {
        todo!("padding isn't ported yet")
    }

    /// The number of elements.
    pub fn len(&self) -> usize {
        todo!("padding isn't ported yet")
    }

    /// Whether element `i` is only spaces. A newline doesn't count.
    pub fn is_space(&self, _i: usize) -> bool {
        todo!("padding isn't ported yet")
    }

    /// The text of element `i`, or `None` if it's a comment.
    pub fn text(&self, _i: usize) -> Option<&str> {
        todo!("padding isn't ported yet")
    }

    /// The text of every element from `start` on.
    pub fn format_from(&self, _start: usize) -> String {
        todo!("padding isn't ported yet")
    }
}

impl Node for PaddingNode {
    fn format(&mut self, _tolerances: Tolerances) -> Formatted {
        (self.format_from(0), None)
    }
}
