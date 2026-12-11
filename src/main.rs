use monteparser::syntax_node::syntax_node::Node;
use pyo3::types::{PyFloat, PyInt, PyType};
use pyo3::prelude::*;

fn main() {
    use monteparser::syntax_node::syntax_node::ValueNodeRust;
    Python::attach(|py| {
        let Int: Bound<'_, PyType> = PyType::new::<PyInt>(py);
        let mut node = ValueNodeRust::new("123".to_string(), &Int).unwrap();
        node.convert_to_int().unwrap();
        println!("{}", node.format());
    });
}
