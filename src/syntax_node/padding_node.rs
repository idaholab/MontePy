use crate::syntax_node::syntax_node::Node;
use pyo3::prelude::*;
use pyo3::types::PyType;

#[pyclass(subclass)]
pub struct CommentNodeRust {}

enum PaddingContentType {
    WhiteSpace(String),
    Comment(CommentNodeRust),
}

#[pyclass(subclass)]
pub struct PaddingNodeRust {}
