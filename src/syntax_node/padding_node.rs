use crate::syntax_node::constants::BLANK_SPACE_CONTINUE;
use crate::syntax_node::syntax_node::{Node, SyntaxNodeEnum, SyntaxNodeRust};
use crate::syntax_node::value_node::ValueNodeRust;
use pyo3::exceptions::PyValueError;
use pyo3::prelude::*;
use pyo3::types::PyType;
use regex::RegexBuilder;

#[pyclass(subclass)]
pub struct CommentNodeRust {
    _node: SyntaxNodeRust,
    _is_dollar: bool,
}

#[pymethods]
impl CommentNodeRust {
    #[new]
    pub fn new(token: String) -> PyResult<Self> {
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
                ValueNodeRust::new_str(captures.name("delim").unwrap().as_str().to_string(), None);
            let contents = ValueNodeRust::new_str(
                captures.name("contents").unwrap().as_str().to_string(),
                None,
            );
            Ok(Self {
                _node: SyntaxNodeRust::new(
                    vec!["delim", "contents"],
                    vec![
                        SyntaxNodeEnum::ValueNode(delim),
                        SyntaxNodeEnum::ValueNode(contents),
                    ],
                ),
                _is_dollar: is_dollar,
            })
        } else {
            Err(PyErr::new::<PyValueError, _>(format!(
                "Invalid comment given: {}",
                token
            )))
        }
    }
}

impl Node for CommentNodeRust {
    fn format(&self) -> PyResult<String> {
        Ok("".to_string())
    }
}

enum PaddingContentType {
    WhiteSpace(String),
    Comment(CommentNodeRust),
}

#[pyclass(subclass)]
pub struct PaddingNodeRust {
    _nodes: Vec<PaddingContentType>,
}
