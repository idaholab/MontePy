use pyo3::prelude::*;
mod padding_node;
mod value_node;

#[pymodule]
pub mod syntax_node {

    pub use crate::syntax_node::padding_node::{CommentNodeRust, PaddingNodeRust};
    pub use crate::syntax_node::value_node::ValueNodeRust;
    use pyo3::prelude::*;
    use pyo3::types::PyType;
    use std::collections::HashMap;

    pub enum SyntaxNodeEnum {
        SyntaxNodeRust,
        ValueNodeRust,
        PaddingNodeRust,
    }

    pub trait Node {
        fn format(self) -> String;
    }

    #[pyclass(subclass)]
    pub struct SyntaxNodeRust {
        nodes: HashMap<String, SyntaxNodeEnum>,
    }
}
