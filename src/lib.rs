use pyo3::prelude::*;

mod enums;
//mod file_reader;
mod mcnp_input;
mod parser;
mod syntax_node;

// Python code using MontePy is not yet safe to run without the GIL.
#[pymodule(gil_used = true)]
mod monteparser {
    #[pymodule_export]
    use super::syntax_node::syntax_node;
}
