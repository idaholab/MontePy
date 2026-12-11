use pyo3::prelude::*;

mod syntax_node;

#[pymodule]
mod monteparser {
    #[pymodule_export]
    use super::syntax_node::syntax_node;

}
