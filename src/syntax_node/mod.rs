use pyo3::prelude::*;
mod list_node;
mod number_format;
mod padding_node;
mod value_node;

#[pymodule]
pub mod constants {
    pub const BLANK_SPACE_CONTINUE: u8 = 5;
}

#[pymodule]
pub mod syntax_node {

    pub use crate::syntax_node::padding_node::{CommentNode, PaddingElement, PaddingNode};
    pub use crate::syntax_node::value_node::{StrSpan, ValueError, ValueNode, ValueType};
    use indexmap::IndexMap;
    use pyo3::exceptions::PyValueError;
    use pyo3::prelude::*;
    use pyo3::types::{PyFloat, PyInt, PyString, PyType};
    use serde::{Deserialize, Serialize};
    use std::sync::{Arc, Mutex};

    pub type Shared<T> = Arc<Mutex<T>>;

    pub fn share<T>(value: T) -> Shared<T> {
        Arc::new(Mutex::new(value))
    }

    #[derive(Clone, Debug, Serialize, Deserialize)]
    pub enum SyntaxNodeEnum {
        SyntaxNode(SyntaxNode),
        ValueNode(ValueNode),
        PaddingNode(Shared<PaddingNode>),
    }

    /// The tolerances used while formatting. They're passed in because Python can
    /// change them at runtime.
    #[derive(Clone, Copy, Debug)]
    pub struct Tolerances {
        /// How far a value must move to count as changed.
        pub rel_tol: f64,
        pub abs_tol: f64,
        /// How closely the written text must match the value.
        pub format_rel_tol: f64,
    }

    impl Default for Tolerances {
        fn default() -> Self {
            Self {
                rel_tol: 1e-9,
                abs_tol: 0.0,
                format_rel_tol: 1e-15,
            }
        }
    }

    /// A value that no longer fits where it was, to be reported as a
    /// `LineExpansionWarning`.
    #[derive(Clone, Debug, PartialEq, Eq)]
    pub struct LineExpansion {
        pub og_value: String,
        pub new_value: String,
    }

    pub type Formatted = (String, Option<Vec<LineExpansion>>);

    pub trait Node {
        fn format(&self, tolerances: Tolerances) -> Formatted;
    }

    #[derive(Clone, Debug, Default, Serialize, Deserialize)]
    pub struct SyntaxNode {
        #[serde(with = "indexmap::map::serde_seq")]
        _nodes: IndexMap<String, SyntaxNodeEnum>,
    }

    impl SyntaxNode {
        //pub fn new(nodes: IndexMap<String, SyntaxNodeEnum>) -> Self {
        //    Self { _nodes: nodes }
        //}
        pub fn new(keys: Vec<&str>, values: Vec<SyntaxNodeEnum>) -> Self {
            let mut tree = IndexMap::<String, SyntaxNodeEnum>::new();
            for (key, value) in keys.into_iter().zip(values) {
                tree.insert(key.to_string(), value);
            }
            Self { _nodes: tree }
        }
    }

    impl Node for SyntaxNode {
        fn format(&self, tolerances: Tolerances) -> Formatted {
            let mut text = String::new();
            let mut expansions = Vec::new();
            for node in self._nodes.values() {
                let (part, warnings) = match node {
                    // a value that isn't set isn't written, nor is its padding
                    SyntaxNodeEnum::ValueNode(value) if !value.has_value() => continue,
                    SyntaxNodeEnum::ValueNode(value) => value.format(tolerances),
                    SyntaxNodeEnum::SyntaxNode(tree) => tree.format(tolerances),
                    SyntaxNodeEnum::PaddingNode(padding) => {
                        padding.lock().unwrap().format(tolerances)
                    }
                };
                text.push_str(&part);
                expansions.extend(warnings.into_iter().flatten());
            }
            (text, (!expansions.is_empty()).then_some(expansions))
        }
    }

    /// Python sees a rejected value as a `ValueError`.
    impl From<ValueError> for PyErr {
        fn from(error: ValueError) -> PyErr {
            PyValueError::new_err(error.to_string())
        }
    }

    #[pyclass(name = "ValueNodeRust")]
    pub struct ValueNodeWrap(Shared<ValueNode>);

    #[pymethods]
    impl ValueNodeWrap {
        #[new]
        #[pyo3(signature=(token, token_type, padding=None, never_pad=false))]
        pub fn new(
            token: Option<&str>,
            token_type: Bound<'_, PyType>,
            padding: Option<PyRef<'_, PaddingNodeWrap>>,
            never_pad: bool,
        ) -> PyResult<Self> {
            let py = token_type.py();
            let py_int = py.get_type::<PyInt>();
            let py_float = py.get_type::<PyFloat>();
            let py_str = py.get_type::<PyString>();
            match token {
                None => {
                    let kind = if token_type.is(&py_int) {
                        ValueType::Int(None)
                    } else if token_type.is(&py_float) {
                        ValueType::Float(None)
                    } else if token_type.is(&py_str) {
                        ValueType::Str(None)
                    } else {
                        panic!("Only int, float, and str are allowed types.")
                    };
                    match padding {
                        None => Ok(Self::wrap(ValueNode::blank(kind, never_pad))),
                        Some(ref pad) => Ok(Self::wrap(ValueNode::new_from_value(
                            kind,
                            Self::rewrap_pad(padding),
                            never_pad,
                        )?)),
                    }
                }
                Some(token) => {
                    if token_type.is(&py_int) {
                        Ok(Self::wrap(ValueNode::new_as_i64(
                            whole_span(token),
                            Self::rewrap_pad(padding),
                            never_pad,
                        )?))
                    } else if token_type.is(&py_float) {
                        Ok(Self::wrap(ValueNode::new_as_f64(
                            whole_span(token),
                            Self::rewrap_pad(padding),
                            never_pad,
                        )?))
                    } else if token_type.is(&py_str) {
                        Ok(Self::wrap(ValueNode::new_as_str(
                            whole_span(token),
                            Self::rewrap_pad(padding),
                            never_pad,
                        )))
                    } else {
                        panic!("Only int, float, and str are allowed types.")
                    }
                }
            }
        }
    }

    fn whole_span(text: &str) -> StrSpan {
        StrSpan::new(&Arc::from(text), 0, text.len())
    }

    impl ValueNodeWrap {
        fn wrap(node: ValueNode) -> Self {
            Self(Arc::<Mutex<ValueNode>>::new(Mutex::new(node)))
        }
        fn rewrap_pad(node: Option<PyRef<'_, PaddingNodeWrap>>) -> Option<Shared<PaddingNode>> {
            match node {
                Some(node) => Some(node.0.clone()),
                None => None,
            }
        }
    }

    #[pyclass(name = "PaddingNodeRust")]
    pub struct PaddingNodeWrap(Shared<PaddingNode>);
}

#[cfg(test)]
mod test {
    use super::syntax_node::*;
    use std::sync::Arc;

    fn assert_node<T: Node>(_: &T) {}

    #[test]
    fn syntax_node_new_takes_new_keys() {
        let inner = SyntaxNodeEnum::SyntaxNode(SyntaxNode::new(vec![], vec![]));
        SyntaxNode::new(vec!["a"], vec![inner]);
    }

    #[test]
    fn every_variant_is_a_node() {
        // This checks at compile time: a new variant doesn't build until it's
        // listed here, and listing it requires it to be a `Node`.
        let _check = |node: &SyntaxNodeEnum| match node {
            SyntaxNodeEnum::SyntaxNode(inner) => assert_node(inner),
            SyntaxNodeEnum::ValueNode(inner) => assert_node(inner),
            SyntaxNodeEnum::PaddingNode(inner) => assert_node(&*inner.lock().unwrap()),
        };
    }

    #[test]
    fn syntax_node_skips_unset_values() {
        let value = |text: &str| {
            let token = StrSpan::new(&Arc::from(text), 0, text.len());
            SyntaxNodeEnum::ValueNode(
                ValueNode::new_as_i64(token, Some(share(PaddingNode::default())), false).unwrap(),
            )
        };
        let inner = SyntaxNode::new(vec!["c"], vec![value("3")]);
        let tree = SyntaxNode::new(
            vec!["a", "b", "inner"],
            vec![value("1"), value("j"), SyntaxNodeEnum::SyntaxNode(inner)],
        );
        assert_eq!(tree.format(Tolerances::default()), ("13".to_string(), None));
    }

    #[test]
    fn syntax_node_writes_padding() {
        let tree = SyntaxNode::new(
            vec!["start_pad", "end_pad"],
            vec![
                SyntaxNodeEnum::PaddingNode(share(PaddingNode::new("( "))),
                SyntaxNodeEnum::PaddingNode(share(PaddingNode::new(" )"))),
            ],
        );
        assert_eq!(tree.format(Tolerances::default()).0, "(  )");
    }
}
