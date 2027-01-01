//! The `key=value` parameters of an input.

use crate::syntax_node::output::Output;
use crate::syntax_node::padding_node::{CommentNode, PaddingElement};
use crate::syntax_node::syntax_node::{
    LineExpansion, Node, Shared, SyntaxNode, SyntaxNodeEnum, Tolerances,
};
use indexmap::{IndexMap, IndexSet};
use serde::{Deserialize, Serialize};
use std::fmt;

/// What a parameter is looked up by.
#[derive(Clone, Debug, PartialEq, Eq, Hash, Serialize, Deserialize)]
pub struct ParameterKey {
    /// The prefix and particles in lower case, such as `fill` or `imp:n,p`. A
    /// modifier isn't part of it, so `fill` and `*fill` can't both be given.
    pub name: String,
    /// The number after the prefix, such as the 1 of `tmp1`.
    pub number: Option<u64>,
}

impl ParameterKey {
    pub fn new(name: &str, number: Option<u64>) -> Self {
        Self {
            name: name.to_lowercase(),
            number,
        }
    }

    /// The key of a parameter's tree, taken from its `classifier`.
    pub fn of(tree: &SyntaxNode) -> Result<Self, ParameterError> {
        let Some(SyntaxNodeEnum::Classifier(classifier)) = tree.get("classifier") else {
            return Err(ParameterError::NoClassifier);
        };
        let classifier = classifier.lock().unwrap();
        let prefix = classifier.prefix().ok_or(ParameterError::NoClassifier)?;
        let prefix = prefix.lock().unwrap();
        let mut name = prefix.get_value_as_str().unwrap_or_default().to_string();
        if let Some(particles) = classifier.particles() {
            name.push_str(&particles.lock().unwrap().format(Tolerances::default()).0);
        }
        let number = classifier
            .number()
            .and_then(|number| number.lock().unwrap().get_value_as_i64())
            .and_then(|number| u64::try_from(number).ok());
        Ok(Self::new(&name, number))
    }
}

impl fmt::Display for ParameterKey {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        f.write_str(&self.name)?;
        match self.number {
            Some(number) => write!(f, " number {number}"),
            None => Ok(()),
        }
    }
}

#[derive(Clone, Debug, PartialEq, Eq)]
pub enum ParameterError {
    /// The tree has no `classifier`, so it can't be named.
    NoClassifier,
    /// The parameter was already given.
    Redundant(ParameterKey),
}

impl fmt::Display for ParameterError {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        match self {
            ParameterError::NoClassifier => f.write_str("a parameter needs a classifier"),
            ParameterError::Redundant(key) => {
                write!(f, "multiple values given for parameter: {key}")
            }
        }
    }
}

impl std::error::Error for ParameterError {}

/// Parameters in the order written, found by their [`ParameterKey`].
#[derive(Clone, Debug, Default, Serialize, Deserialize)]
pub struct ParametersNode {
    #[serde(with = "indexmap::map::serde_seq")]
    parameters: IndexMap<ParameterKey, Shared<SyntaxNode>>,
    /// Those added as defaults, rather than read from the input.
    defaults: IndexSet<ParameterKey>,
}

impl ParametersNode {
    /// Adds a parameter at the end.
    pub fn append(
        &mut self,
        tree: Shared<SyntaxNode>,
        is_default: bool,
    ) -> Result<(), ParameterError> {
        let key = ParameterKey::of(&tree.lock().unwrap())?;
        self.append_keyed(key, tree, is_default)
    }

    /// Adds a parameter at the end, under a key the parser has already worked out.
    ///
    /// A key can differ from the spelling in the tree: `i` is the `inp` of a message
    /// block, for example.
    pub fn append_keyed(
        &mut self,
        key: ParameterKey,
        tree: Shared<SyntaxNode>,
        is_default: bool,
    ) -> Result<(), ParameterError> {
        if self.parameters.contains_key(&key) {
            return Err(ParameterError::Redundant(key));
        }
        if is_default {
            self.defaults.insert(key.clone());
        }
        self.parameters.insert(key, tree);
        Ok(())
    }

    pub fn clear(&mut self) {
        self.parameters.clear();
        self.defaults.clear();
    }

    pub fn get(&self, key: &ParameterKey) -> Option<&Shared<SyntaxNode>> {
        self.parameters.get(key)
    }

    /// Every parameter called `name`, ordered by number, such as all of the `tmp`s.
    pub fn get_all(&self, name: &str) -> Vec<(Option<u64>, &Shared<SyntaxNode>)> {
        let name = name.to_lowercase();
        let mut found: Vec<_> = self
            .parameters
            .iter()
            .filter(|(key, _)| key.name == name)
            .map(|(key, tree)| (key.number, tree))
            .collect();
        found.sort_by_key(|(number, _)| *number);
        found
    }

    pub fn keys(&self) -> impl Iterator<Item = &ParameterKey> {
        self.parameters.keys()
    }

    pub fn len(&self) -> usize {
        self.parameters.len()
    }

    pub fn is_empty(&self) -> bool {
        self.parameters.is_empty()
    }

    /// The last parameter that was read from the input.
    fn last_written(&self) -> Option<&Shared<SyntaxNode>> {
        self.parameters
            .iter()
            .rev()
            .find(|(key, _)| !self.defaults.contains(*key))
            .map(|(_, tree)| tree)
    }
}

impl Node for ParametersNode {
    fn format_into(
        &self,
        out: &mut Output,
        tolerances: Tolerances,
        expansions: &mut Vec<LineExpansion>,
    ) {
        for tree in self.parameters.values() {
            tree.lock()
                .unwrap()
                .format_into(out, tolerances, expansions);
        }
    }

    fn comments(&self) -> Vec<Shared<CommentNode>> {
        self.parameters
            .values()
            .flat_map(|tree| tree.lock().unwrap().comments())
            .collect()
    }

    fn trailing_comment(&self) -> Option<Vec<PaddingElement>> {
        self.last_written()?.lock().unwrap().trailing_comment()
    }

    fn delete_trailing_comment(&mut self) {
        if let Some(tree) = self.last_written() {
            tree.lock().unwrap().delete_trailing_comment();
        }
    }

    fn grab_beginning_comment(
        &mut self,
        extra: Vec<PaddingElement>,
    ) -> Option<Vec<PaddingElement>> {
        match self.parameters.values().next() {
            Some(tree) => tree.lock().unwrap().grab_beginning_comment(extra),
            None => Some(extra),
        }
    }
}

#[cfg(test)]
pub(crate) mod test {
    use super::*;
    use crate::syntax_node::classifier_node::ClassifierNode;
    use crate::syntax_node::padding_node::PaddingNode;
    use crate::syntax_node::syntax_node::share;
    use crate::syntax_node::value_node::ValueNode;

    /// The tree of `<prefix><number>=<value> `.
    pub(crate) fn parameter(prefix: &str, number: Option<u64>, value: &str) -> Shared<SyntaxNode> {
        let prefix = share(ValueNode::new_as_str(prefix, None, true));
        let mut classifier = ClassifierNode::new(prefix);
        classifier.set_number(
            number.map(|number| {
                share(ValueNode::new_as_i64(&number.to_string(), None, true).unwrap())
            }),
        );
        share(SyntaxNode::new(
            vec!["classifier", "seperator", "data"],
            vec![
                classifier.into(),
                PaddingNode::new("=").into(),
                ValueNode::new_as_str(value, None, false).into(),
            ],
        ))
    }

    fn text(node: &ParametersNode) -> String {
        node.format(Tolerances::default()).0
    }

    #[test]
    fn numbered_parameters_are_found_together_and_keep_their_places() {
        let mut node = ParametersNode::default();
        for (prefix, number, value) in [
            ("TMP", Some(2), "b"),
            ("vol", None, "1"),
            ("tmp", Some(1), "a"),
        ] {
            node.append(parameter(prefix, number, value), false)
                .unwrap();
        }
        let numbers: Vec<_> = node.get_all("Tmp").iter().map(|(n, _)| *n).collect();
        assert_eq!(numbers, [Some(1), Some(2)]);
        assert!(node.get(&ParameterKey::new("vol", None)).is_some());
        assert!(node.get(&ParameterKey::new("tmp", None)).is_none());
        assert_eq!(text(&node), "TMP2=b vol=1 tmp1=a ");
    }

    #[test]
    fn a_repeated_parameter_is_rejected() {
        let mut node = ParametersNode::default();
        node.append(parameter("fill", None, "1"), false).unwrap();
        assert_eq!(
            node.append(parameter("FILL", None, "2"), false),
            Err(ParameterError::Redundant(ParameterKey::new("fill", None)))
        );
        assert_eq!(node.len(), 1);
    }

    #[test]
    fn defaults_are_skipped_for_trailing_comments() {
        let tree = parameter("vol", None, "1");
        let mut padding = PaddingNode::new("\n");
        padding.append_comment("c end");
        let mut node = ParametersNode::default();
        node.append(tree, false).unwrap();
        node.append(parameter("u", None, "2"), true).unwrap();
        assert!(node.trailing_comment().is_none());
        let commented = share(SyntaxNode::new(vec!["end"], vec![padding.into()]));
        node.parameters[0] = commented;
        assert_eq!(node.trailing_comment().map(|c| c.len()), Some(1));
    }

    #[test]
    fn json_round_trip() {
        let mut node = ParametersNode::default();
        node.append(parameter("tmp", Some(1), "a"), false).unwrap();
        let json = serde_json::to_string(&node).unwrap();
        let loaded: ParametersNode = serde_json::from_str(&json).unwrap();
        assert_eq!(text(&loaded), "tmp1=a ");
        assert!(loaded.get(&ParameterKey::new("tmp", Some(1))).is_some());
    }
}
