use pyo3::prelude::*;
pub(crate) mod list_node;
mod number_format;
pub(crate) mod padding_node;
pub(crate) mod value_node;

#[pymodule]
pub mod constants {
    pub const BLANK_SPACE_CONTINUE: u8 = 5;
}

#[pymodule]
pub mod syntax_node {

    use crate::syntax_node::padding_node::{CommentNode, PaddingElement, PaddingNode};
    use crate::syntax_node::value_node::{ValueError, ValueNode, ValueType};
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
        ValueNode(Shared<ValueNode>),
        PaddingNode(Shared<PaddingNode>),
    }

    impl From<SyntaxNode> for SyntaxNodeEnum {
        fn from(node: SyntaxNode) -> Self {
            SyntaxNodeEnum::SyntaxNode(node)
        }
    }

    impl From<ValueNode> for SyntaxNodeEnum {
        fn from(node: ValueNode) -> Self {
            SyntaxNodeEnum::ValueNode(share(node))
        }
    }

    impl From<PaddingNode> for SyntaxNodeEnum {
        fn from(node: PaddingNode) -> Self {
            SyntaxNodeEnum::PaddingNode(share(node))
        }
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

    /// Runs `write`, collecting what it writes into a new string.
    pub(crate) fn collect(write: impl FnOnce(&mut String, &mut Vec<LineExpansion>)) -> Formatted {
        let mut text = String::new();
        let mut expansions = Vec::new();
        write(&mut text, &mut expansions);
        (text, (!expansions.is_empty()).then_some(expansions))
    }

    pub trait Node {
        /// Appends the node's text to `out`, and any values that no longer fit to
        /// `expansions`.
        fn format_into(
            &self,
            out: &mut String,
            tolerances: Tolerances,
            expansions: &mut Vec<LineExpansion>,
        );

        /// The node's text on its own. Use `format_into` to write several nodes.
        fn format(&self, tolerances: Tolerances) -> Formatted {
            collect(|out, expansions| self.format_into(out, tolerances, expansions))
        }
    }

    #[derive(Clone, Debug, Default, Serialize, Deserialize)]
    pub struct SyntaxNode {
        #[serde(with = "indexmap::map::serde_seq")]
        _nodes: IndexMap<String, SyntaxNodeEnum>,
    }

    impl SyntaxNode {
        pub fn new(keys: Vec<&str>, values: Vec<SyntaxNodeEnum>) -> Self {
            let mut tree = IndexMap::<String, SyntaxNodeEnum>::new();
            for (key, value) in keys.into_iter().zip(values) {
                tree.insert(key.to_string(), value);
            }
            Self { _nodes: tree }
        }
    }

    impl Node for SyntaxNode {
        fn format_into(
            &self,
            out: &mut String,
            tolerances: Tolerances,
            expansions: &mut Vec<LineExpansion>,
        ) {
            for node in self._nodes.values() {
                match node {
                    SyntaxNodeEnum::ValueNode(value) => {
                        let value = value.lock().unwrap();
                        // a value that isn't set isn't written, nor is its padding
                        if value.has_value() {
                            value.format_into(out, tolerances, expansions);
                        }
                    }
                    SyntaxNodeEnum::SyntaxNode(tree) => {
                        tree.format_into(out, tolerances, expansions)
                    }
                    SyntaxNodeEnum::PaddingNode(padding) => padding
                        .lock()
                        .unwrap()
                        .format_into(out, tolerances, expansions),
                }
            }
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
                        Err(PyValueError::new_err(
                            "Only int, float, and str are allowed types.",
                        ))?
                    };
                    match padding {
                        None => Ok(Self::wrap(ValueNode::blank(kind, never_pad))),
                        Some(_) => Ok(Self::wrap(ValueNode::new_from_value(
                            kind,
                            Self::shared_pad(padding),
                            never_pad,
                        )?)),
                    }
                }
                Some(token) => {
                    if token_type.is(&py_int) {
                        Ok(Self::wrap(ValueNode::new_as_i64(
                            token,
                            Self::shared_pad(padding),
                            never_pad,
                        )?))
                    } else if token_type.is(&py_float) {
                        Ok(Self::wrap(ValueNode::new_as_f64(
                            token,
                            Self::shared_pad(padding),
                            never_pad,
                        )?))
                    } else if token_type.is(&py_str) {
                        Ok(Self::wrap(ValueNode::new_as_str(
                            token,
                            Self::shared_pad(padding),
                            never_pad,
                        )))
                    } else {
                        panic!("Only int, float, and str are allowed types.")
                    }
                }
            }
        }
    }

    impl ValueNodeWrap {
        fn wrap(node: ValueNode) -> Self {
            Self(share(node))
        }
        fn shared_pad(node: Option<PyRef<'_, PaddingNodeWrap>>) -> Option<Shared<PaddingNode>> {
            node.map(|pad| pad.0.clone())
        }
    }

    #[pyclass(name = "PaddingNodeRust")]
    pub struct PaddingNodeWrap(Shared<PaddingNode>);
}

#[cfg(test)]
mod test {
    use super::syntax_node::*;
    use crate::syntax_node::padding_node::PaddingNode;
    use crate::syntax_node::value_node::ValueNode;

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
            SyntaxNodeEnum::ValueNode(inner) => assert_node(&*inner.lock().unwrap()),
            SyntaxNodeEnum::PaddingNode(inner) => assert_node(&*inner.lock().unwrap()),
        };
    }

    #[test]
    fn syntax_node_skips_unset_values() {
        let value = |text: &str| {
            SyntaxNodeEnum::from(
                ValueNode::new_as_i64(text, Some(share(PaddingNode::default())), false).unwrap(),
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

    /// A tree of `count` values, each followed by a comment.
    fn commented_tree(count: usize) -> SyntaxNode {
        let keys: Vec<String> = (0..count).map(|i| i.to_string()).collect();
        let values = (0..count)
            .map(|_| {
                let mut padding = PaddingNode::new(" ");
                padding.append_comment("$ hi");
                padding.append("\n");
                ValueNode::new_as_f64("1.50", Some(share(padding)), false)
                    .unwrap()
                    .into()
            })
            .collect();
        SyntaxNode::new(keys.iter().map(String::as_str).collect(), values)
    }

    #[test]
    fn json_round_trip_writes_the_same_text() {
        let tree = commented_tree(3);
        let json = serde_json::to_string(&tree).unwrap();
        let loaded: SyntaxNode = serde_json::from_str(&json).unwrap();
        let tolerances = Tolerances::default();
        assert_eq!(loaded.format(tolerances), tree.format(tolerances));
        assert_eq!(loaded.format(tolerances).0, "1.50 $ hi\n".repeat(3));
    }

    #[test]
    fn json_size_grows_linearly() {
        let size = |count| serde_json::to_string(&commented_tree(count)).unwrap().len();
        // each node adds the same amount, apart from the longer keys
        assert!(size(1000) < 11 * size(100));
    }

    #[test]
    fn token_serializes_as_a_plain_string() {
        let node = ValueNode::new_as_f64("1.50", None, false).unwrap();
        let json = serde_json::to_value(&node).unwrap();
        assert_eq!(json["_token"], "1.50");
    }
}
