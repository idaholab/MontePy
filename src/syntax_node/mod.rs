use pyo3::prelude::*;
mod value_node;

// TODO: this is proof of concept code. Drop this allow once it is used.
#[allow(dead_code)]
#[pymodule]
pub mod syntax_node {

    pub use crate::syntax_node::value_node::ValueNodeRust;
    use pyo3::prelude::*;
    use pyo3::types::PyType;
    use std::collections::HashMap;

    pub enum SyntaxNodeEnum {
        SyntaxNodeRust,
        ValueNodeRust,
    }

    pub trait Node {
        fn format(self) -> String;
    }

    #[pyclass(subclass)]
    pub struct SyntaxNodeRust {
        nodes: HashMap<String, SyntaxNodeEnum>,
    }
}
