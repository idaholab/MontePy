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

    pub use crate::syntax_node::padding_node::{CommentNode, PaddingNode};
    pub use crate::syntax_node::value_node::ValueNode;
    use indexmap::IndexMap;
    use serde::{Serialize, Deserialize};

    #[derive(Clone, Debug, Serialize, Deserialize)]
    pub enum SyntaxNodeEnum {
        SyntaxNode(SyntaxNode),
        ValueNode(ValueNode),
        PaddingNode(PaddingNode),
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
        fn format(&mut self, tolerances: Tolerances) -> Formatted;
    }

    #[derive(Clone, Debug, Serialize, Deserialize)]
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
}

#[cfg(test)]
mod test {
    use super::syntax_node::*;

    #[test]
    fn syntax_node_new_takes_new_keys() {
        let inner = SyntaxNodeEnum::SyntaxNode(SyntaxNode::new(vec![], vec![]));
        SyntaxNode::new(vec!["a"], vec![inner]);
    }
}
