use pyo3::prelude::*;
mod padding_node;
mod value_node;

#[pymodule]
pub mod constants {
    pub const BLANK_SPACE_CONTINUE: u8 = 5;
}

#[pymodule]
pub mod syntax_node {

    pub use crate::syntax_node::padding_node::{CommentNodeRust, PaddingNodeRust};
    pub use crate::syntax_node::value_node::ValueNodeRust;
    use indexmap::IndexMap;
    use pyo3::prelude::*;
    use pyo3::types::PyType;
    use std::collections::HashMap;

    pub enum SyntaxNodeEnum {
        SyntaxNode(SyntaxNodeRust),
        ValueNode(ValueNodeRust),
        PaddingNode(PaddingNodeRust),
    }

    pub trait Node {
        fn format(&self) -> PyResult<String>;
    }

    #[pyclass(subclass)]
    pub struct SyntaxNodeRust {
        _nodes: IndexMap<String, SyntaxNodeEnum>,
    }

    #[pymethods]
    impl SyntaxNodeRust {}

    impl SyntaxNodeRust {
        //pub fn new(nodes: IndexMap<String, SyntaxNodeEnum>) -> Self {
        //    Self { _nodes: nodes }
        //}
        pub fn new(keys: Vec<&str>, values: Vec<SyntaxNodeEnum>) -> Self {
            let mut tree = IndexMap::<String, SyntaxNodeEnum>::new();
            for (key, value) in keys.into_iter().zip(values) {
                tree.insert(key.to_string(), value).unwrap();
            }
            Self { _nodes: tree }
        }
    }
}
