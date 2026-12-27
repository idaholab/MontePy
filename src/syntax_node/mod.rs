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

    pub trait Node {
        fn format(&self) -> String;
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
