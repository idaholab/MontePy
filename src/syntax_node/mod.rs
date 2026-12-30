use pyo3::prelude::*;
pub(crate) mod classifier_node;
pub(crate) mod geometry_tree;
pub(crate) mod list_node;
pub(crate) mod materials_node;
mod number_format;
pub(crate) mod output;
pub(crate) mod padding_node;
pub(crate) mod parameters_node;
pub(crate) mod particle_node;
pub(crate) mod value_node;

#[pymodule]
pub mod constants {
    pub const BLANK_SPACE_CONTINUE: u8 = 5;
}

#[pymodule]
pub mod syntax_node {

    use crate::syntax_node::classifier_node::ClassifierNode;
    use crate::syntax_node::geometry_tree::GeometryTree;
    use crate::syntax_node::list_node::ListNode;
    use crate::syntax_node::materials_node::MaterialsNode;
    use crate::syntax_node::output::Output;
    use crate::syntax_node::padding_node::{CommentNode, PaddingElement, PaddingNode};
    use crate::syntax_node::parameters_node::ParametersNode;
    use crate::syntax_node::particle_node::ParticleNode;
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
        List(Shared<ListNode>),
        Geometry(Shared<GeometryTree>),
        Materials(Shared<MaterialsNode>),
        Parameters(Shared<ParametersNode>),
        Classifier(Shared<ClassifierNode>),
        Particle(Shared<ParticleNode>),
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

    impl From<ListNode> for SyntaxNodeEnum {
        fn from(node: ListNode) -> Self {
            SyntaxNodeEnum::List(share(node))
        }
    }

    impl From<ParticleNode> for SyntaxNodeEnum {
        fn from(node: ParticleNode) -> Self {
            SyntaxNodeEnum::Particle(share(node))
        }
    }

    impl From<ClassifierNode> for SyntaxNodeEnum {
        fn from(node: ClassifierNode) -> Self {
            SyntaxNodeEnum::Classifier(share(node))
        }
    }

    impl From<ParametersNode> for SyntaxNodeEnum {
        fn from(node: ParametersNode) -> Self {
            SyntaxNodeEnum::Parameters(share(node))
        }
    }

    impl From<MaterialsNode> for SyntaxNodeEnum {
        fn from(node: MaterialsNode) -> Self {
            SyntaxNodeEnum::Materials(share(node))
        }
    }

    impl From<GeometryTree> for SyntaxNodeEnum {
        fn from(node: GeometryTree) -> Self {
            SyntaxNodeEnum::Geometry(share(node))
        }
    }

    impl SyntaxNodeEnum {
        /// Whether the node has nothing to write, so it can't be the end of a tree.
        fn is_blank(&self) -> bool {
            match self {
                SyntaxNodeEnum::SyntaxNode(tree) => tree.nodes.is_empty(),
                SyntaxNodeEnum::ValueNode(value) => !value.lock().unwrap().has_value(),
                SyntaxNodeEnum::PaddingNode(padding) => padding.lock().unwrap().is_empty(),
                SyntaxNodeEnum::List(list) => list.lock().unwrap().is_empty(),
                SyntaxNodeEnum::Geometry(_) => false,
                SyntaxNodeEnum::Materials(node) => node.lock().unwrap().is_empty(),
                SyntaxNodeEnum::Parameters(node) => node.lock().unwrap().is_empty(),
                SyntaxNodeEnum::Classifier(_) => false,
                SyntaxNodeEnum::Particle(_) => false,
            }
        }
    }

    /// Runs `$body` on the node inside a `SyntaxNodeEnum`, locking it if it's shared.
    macro_rules! with_node {
        ($value:expr, $node:ident => $body:expr) => {
            match $value {
                $crate::syntax_node::syntax_node::SyntaxNodeEnum::SyntaxNode($node) => $body,
                $crate::syntax_node::syntax_node::SyntaxNodeEnum::ValueNode(shared) => {
                    #[allow(unused_mut)]
                    let mut $node = shared.lock().unwrap();
                    $body
                }
                $crate::syntax_node::syntax_node::SyntaxNodeEnum::PaddingNode(shared) => {
                    #[allow(unused_mut)]
                    let mut $node = shared.lock().unwrap();
                    $body
                }
                $crate::syntax_node::syntax_node::SyntaxNodeEnum::Particle(shared) => {
                    #[allow(unused_mut)]
                    let mut $node = shared.lock().unwrap();
                    $body
                }
                $crate::syntax_node::syntax_node::SyntaxNodeEnum::Classifier(shared) => {
                    #[allow(unused_mut)]
                    let mut $node = shared.lock().unwrap();
                    $body
                }
                $crate::syntax_node::syntax_node::SyntaxNodeEnum::Parameters(shared) => {
                    #[allow(unused_mut)]
                    let mut $node = shared.lock().unwrap();
                    $body
                }
                $crate::syntax_node::syntax_node::SyntaxNodeEnum::Materials(shared) => {
                    #[allow(unused_mut)]
                    let mut $node = shared.lock().unwrap();
                    $body
                }
                $crate::syntax_node::syntax_node::SyntaxNodeEnum::Geometry(shared) => {
                    #[allow(unused_mut)]
                    let mut $node = shared.lock().unwrap();
                    $body
                }
                $crate::syntax_node::syntax_node::SyntaxNodeEnum::List($node) => {
                    #[allow(unused_mut)]
                    let mut $node = $node.lock().unwrap();
                    $body
                }
            }
        };
    }

    impl Node for SyntaxNodeEnum {
        fn format_into(
            &self,
            out: &mut Output,
            tolerances: Tolerances,
            expansions: &mut Vec<LineExpansion>,
        ) {
            // an unset value writes nothing, not even its padding
            with_node!(self, node => node.format_into(out, tolerances, expansions))
        }

        fn comments(&self) -> Vec<Shared<CommentNode>> {
            with_node!(self, node => node.comments())
        }

        fn trailing_comment(&self) -> Option<Vec<PaddingElement>> {
            with_node!(self, node => node.trailing_comment())
        }

        fn delete_trailing_comment(&mut self) {
            with_node!(self, node => node.delete_trailing_comment())
        }

        fn grab_beginning_comment(
            &mut self,
            extra: Vec<PaddingElement>,
        ) -> Option<Vec<PaddingElement>> {
            with_node!(self, node => node.grab_beginning_comment(extra))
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
    pub(crate) fn collect(write: impl FnOnce(&mut Output, &mut Vec<LineExpansion>)) -> Formatted {
        let mut text = Output::default();
        let mut expansions = Vec::new();
        write(&mut text, &mut expansions);
        (
            text.into_string(),
            (!expansions.is_empty()).then_some(expansions),
        )
    }

    pub trait Node {
        /// Appends the node's text to `out`, and any values that no longer fit to
        /// `expansions`.
        fn format_into(
            &self,
            out: &mut Output,
            tolerances: Tolerances,
            expansions: &mut Vec<LineExpansion>,
        );

        /// Every comment in the node, in written order.
        fn comments(&self) -> Vec<Shared<CommentNode>>;

        /// Everything from the first `c` style comment at the end of the node on.
        fn trailing_comment(&self) -> Option<Vec<PaddingElement>>;

        /// Removes what `trailing_comment` returns.
        fn delete_trailing_comment(&mut self);

        /// Puts `extra` at the start of the node. It is handed back if the node
        /// doesn't start with padding, and so has nowhere to put it.
        fn grab_beginning_comment(
            &mut self,
            extra: Vec<PaddingElement>,
        ) -> Option<Vec<PaddingElement>>;

        /// The node's text on its own. Use `format_into` to write several nodes.
        fn format(&self, tolerances: Tolerances) -> Formatted {
            collect(|out, expansions| self.format_into(out, tolerances, expansions))
        }
    }

    #[derive(Clone, Debug, Default, Serialize, Deserialize)]
    pub struct SyntaxNode {
        #[serde(with = "indexmap::map::serde_seq")]
        nodes: IndexMap<String, SyntaxNodeEnum>,
    }

    impl SyntaxNode {
        /// The child called `key`.
        pub fn get(&self, key: &str) -> Option<&SyntaxNodeEnum> {
            self.nodes.get(key)
        }

        pub fn new(keys: Vec<&str>, values: Vec<SyntaxNodeEnum>) -> Self {
            let mut tree = IndexMap::<String, SyntaxNodeEnum>::new();
            for (key, value) in keys.into_iter().zip(values) {
                tree.insert(key.to_string(), value);
            }
            Self { nodes: tree }
        }
    }

    impl Node for SyntaxNode {
        fn format_into(
            &self,
            out: &mut Output,
            tolerances: Tolerances,
            expansions: &mut Vec<LineExpansion>,
        ) {
            for node in self.nodes.values() {
                node.format_into(out, tolerances, expansions);
            }
        }

        fn comments(&self) -> Vec<Shared<CommentNode>> {
            self.nodes.values().flat_map(Node::comments).collect()
        }

        fn trailing_comment(&self) -> Option<Vec<PaddingElement>> {
            let last = self.nodes.values().rev().find(|node| !node.is_blank());
            last.and_then(Node::trailing_comment)
        }

        fn delete_trailing_comment(&mut self) {
            if let Some(last) = self.nodes.values_mut().rev().find(|node| !node.is_blank()) {
                last.delete_trailing_comment();
            }
        }

        fn grab_beginning_comment(
            &mut self,
            extra: Vec<PaddingElement>,
        ) -> Option<Vec<PaddingElement>> {
            match self.nodes.values_mut().next() {
                Some(first) => first.grab_beginning_comment(extra),
                None => Some(extra),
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
    use crate::syntax_node::list_node::ListNode;
    use crate::syntax_node::padding_node::CommentNode;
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
            SyntaxNodeEnum::List(inner) => assert_node(&*inner.lock().unwrap()),
            SyntaxNodeEnum::Geometry(inner) => assert_node(&*inner.lock().unwrap()),
            SyntaxNodeEnum::Materials(inner) => assert_node(&*inner.lock().unwrap()),
            SyntaxNodeEnum::Parameters(inner) => assert_node(&*inner.lock().unwrap()),
            SyntaxNodeEnum::Classifier(inner) => assert_node(&*inner.lock().unwrap()),
            SyntaxNodeEnum::Particle(inner) => assert_node(&*inner.lock().unwrap()),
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
        assert_eq!(json["token"], "1.50");
    }

    /// `( 1 [2] ) ` with a comment in each padding, and an unset value last.
    fn tree_with_comments() -> SyntaxNode {
        let padding = |dollar: &str, c_line: &str| {
            let mut padding = PaddingNode::new(" ");
            padding.append_comment(dollar);
            padding.append("\n");
            padding.append_comment(c_line);
            padding.append("\n");
            share(padding)
        };
        let value = |text: &str, pad| {
            SyntaxNodeEnum::from(ValueNode::new_as_i64(text, Some(pad), false).unwrap())
        };
        let mut list = ListNode::new(None);
        list.push(
            ValueNode::new_as_i64("2", Some(padding("$ c", "c d")), false)
                .unwrap()
                .into(),
        );
        SyntaxNode::new(
            vec!["start", "value", "list", "jump"],
            vec![
                PaddingNode::new("").into(),
                value("1", padding("$ a", "c b")),
                list.into(),
                value("j", share(PaddingNode::default())),
            ],
        )
    }

    fn texts(comments: Vec<Shared<CommentNode>>) -> Vec<String> {
        comments
            .iter()
            .map(|comment| comment.lock().unwrap().to_string())
            .collect()
    }

    #[test]
    fn comments_are_found_in_written_order() {
        let tree = tree_with_comments();
        assert_eq!(texts(tree.comments()), ["$ a", "c b", "$ c", "c d"]);
    }

    #[test]
    fn trailing_comment_is_taken_from_the_last_written_node() {
        let mut tree = tree_with_comments();
        let trailing = tree.trailing_comment().unwrap();
        assert_eq!(trailing.len(), 2);
        tree.delete_trailing_comment();
        assert!(tree.trailing_comment().is_none());
        assert_eq!(texts(tree.comments()), ["$ a", "c b", "$ c"]);
    }

    #[test]
    fn beginning_comment_goes_into_leading_padding() {
        let mut extra = PaddingNode::default();
        extra.append_comment("c first");
        let extra = extra.elements().to_vec();

        let mut tree = tree_with_comments();
        assert!(tree.grab_beginning_comment(extra.clone()).is_none());
        assert!(
            tree.format(Tolerances::default())
                .0
                .starts_with("c first\n1 ")
        );

        // a value has nowhere to put it
        let mut list = ListNode::new(None);
        list.push(ValueNode::new_as_i64("1", None, false).unwrap().into());
        assert_eq!(list.grab_beginning_comment(extra).unwrap().len(), 1);
    }

    #[test]
    fn a_value_added_after_a_comment_goes_on_the_next_line() {
        let mut padding = PaddingNode::new(" ");
        padding.append_comment("$ hi");
        let first = ValueNode::new_as_i64("1", Some(share(padding)), false).unwrap();
        let mut list = ListNode::new(None);
        list.push(first.into());
        assert_eq!(list.format(Tolerances::default()).0, "1 $ hi");
        list.push(ValueNode::new_as_i64("2", None, false).unwrap().into());
        assert_eq!(list.format(Tolerances::default()).0, "1 $ hi\n     2 ");
    }
}
