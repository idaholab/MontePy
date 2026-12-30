//! The nuclides and parameters of a material.

use crate::syntax_node::output::Output;
use crate::syntax_node::padding_node::{CommentNode, PaddingElement};
use crate::syntax_node::parameters_node::{ParameterError, ParameterKey};
use crate::syntax_node::syntax_node::{LineExpansion, Node, Shared, SyntaxNode, Tolerances};
use crate::syntax_node::value_node::ValueNode;
use indexmap::IndexMap;
use serde::{Deserialize, Serialize};

/// What an entry of a material is looked up by.
#[derive(Clone, Debug, PartialEq, Eq, Hash, Serialize, Deserialize)]
pub enum MaterialKey {
    /// An ID given by the node, since the same ZAID may be listed twice.
    Nuclide(u64),
    Parameter(ParameterKey),
}

#[derive(Clone, Debug, Serialize, Deserialize)]
pub enum MaterialEntry {
    Nuclide {
        zaid: Shared<ValueNode>,
        fraction: Shared<ValueNode>,
    },
    Parameter(Shared<SyntaxNode>),
}

/// Nuclides and parameters, which may be mixed, in the order written.
#[derive(Clone, Debug, Default, Serialize, Deserialize)]
pub struct MaterialsNode {
    #[serde(with = "indexmap::map::serde_seq")]
    entries: IndexMap<MaterialKey, MaterialEntry>,
    next_id: u64,
}

impl MaterialsNode {
    /// Adds a nuclide at the end, returning its key.
    pub fn push_nuclide(
        &mut self,
        zaid: Shared<ValueNode>,
        fraction: Shared<ValueNode>,
    ) -> MaterialKey {
        self.insert_nuclide(self.len(), zaid, fraction)
    }

    /// Adds a nuclide before the entry at `index`, returning its key.
    ///
    /// # Panics
    ///
    /// If `index` is greater than the length.
    pub fn insert_nuclide(
        &mut self,
        index: usize,
        zaid: Shared<ValueNode>,
        fraction: Shared<ValueNode>,
    ) -> MaterialKey {
        let key = MaterialKey::Nuclide(self.next_id);
        self.next_id += 1;
        let entry = MaterialEntry::Nuclide { zaid, fraction };
        self.entries.shift_insert(index, key.clone(), entry);
        key
    }

    /// Adds a parameter at the end.
    pub fn push_parameter(&mut self, tree: Shared<SyntaxNode>) -> Result<(), ParameterError> {
        self.insert_parameter(self.len(), tree)
    }

    /// Adds a parameter before the entry at `index`.
    ///
    /// # Panics
    ///
    /// If `index` is greater than the length.
    pub fn insert_parameter(
        &mut self,
        index: usize,
        tree: Shared<SyntaxNode>,
    ) -> Result<(), ParameterError> {
        let key = ParameterKey::of(&tree.lock().unwrap())?;
        let entry_key = MaterialKey::Parameter(key.clone());
        if self.entries.contains_key(&entry_key) {
            return Err(ParameterError::Redundant(key));
        }
        self.entries
            .shift_insert(index, entry_key, MaterialEntry::Parameter(tree));
        Ok(())
    }

    pub fn get(&self, key: &MaterialKey) -> Option<&MaterialEntry> {
        self.entries.get(key)
    }

    pub fn parameter(&self, key: &ParameterKey) -> Option<&Shared<SyntaxNode>> {
        match self.get(&MaterialKey::Parameter(key.clone()))? {
            MaterialEntry::Parameter(tree) => Some(tree),
            MaterialEntry::Nuclide { .. } => None,
        }
    }

    /// Where the entry is, counting from the start.
    pub fn index_of(&self, key: &MaterialKey) -> Option<usize> {
        self.entries.get_index_of(key)
    }

    /// Removes an entry, keeping the order of the rest.
    pub fn remove(&mut self, key: &MaterialKey) -> Option<MaterialEntry> {
        self.entries.shift_remove(key)
    }

    pub fn iter(&self) -> impl Iterator<Item = (&MaterialKey, &MaterialEntry)> {
        self.entries.iter()
    }

    pub fn len(&self) -> usize {
        self.entries.len()
    }

    pub fn is_empty(&self) -> bool {
        self.entries.is_empty()
    }
}

impl Node for MaterialEntry {
    fn format_into(
        &self,
        out: &mut Output,
        tolerances: Tolerances,
        expansions: &mut Vec<LineExpansion>,
    ) {
        match self {
            MaterialEntry::Nuclide { zaid, fraction } => {
                for value in [zaid, fraction] {
                    value
                        .lock()
                        .unwrap()
                        .format_into(out, tolerances, expansions);
                }
            }
            MaterialEntry::Parameter(tree) => tree
                .lock()
                .unwrap()
                .format_into(out, tolerances, expansions),
        }
    }

    fn comments(&self) -> Vec<Shared<CommentNode>> {
        match self {
            MaterialEntry::Nuclide { zaid, fraction } => {
                let mut out = zaid.lock().unwrap().comments();
                out.extend(fraction.lock().unwrap().comments());
                out
            }
            MaterialEntry::Parameter(tree) => tree.lock().unwrap().comments(),
        }
    }

    fn trailing_comment(&self) -> Option<Vec<PaddingElement>> {
        match self {
            MaterialEntry::Nuclide { fraction, .. } => fraction.lock().unwrap().trailing_comment(),
            MaterialEntry::Parameter(tree) => tree.lock().unwrap().trailing_comment(),
        }
    }

    fn delete_trailing_comment(&mut self) {
        match self {
            MaterialEntry::Nuclide { fraction, .. } => {
                fraction.lock().unwrap().delete_trailing_comment()
            }
            MaterialEntry::Parameter(tree) => tree.lock().unwrap().delete_trailing_comment(),
        }
    }

    fn grab_beginning_comment(
        &mut self,
        extra: Vec<PaddingElement>,
    ) -> Option<Vec<PaddingElement>> {
        match self {
            MaterialEntry::Nuclide { .. } => Some(extra),
            MaterialEntry::Parameter(tree) => tree.lock().unwrap().grab_beginning_comment(extra),
        }
    }
}

impl Node for MaterialsNode {
    fn format_into(
        &self,
        out: &mut Output,
        tolerances: Tolerances,
        expansions: &mut Vec<LineExpansion>,
    ) {
        for entry in self.entries.values() {
            entry.format_into(out, tolerances, expansions);
        }
    }

    fn comments(&self) -> Vec<Shared<CommentNode>> {
        self.entries.values().flat_map(Node::comments).collect()
    }

    fn trailing_comment(&self) -> Option<Vec<PaddingElement>> {
        self.entries
            .last()
            .and_then(|(_, entry)| entry.trailing_comment())
    }

    fn delete_trailing_comment(&mut self) {
        if let Some(mut last) = self.entries.last_entry() {
            last.get_mut().delete_trailing_comment();
        }
    }

    fn grab_beginning_comment(
        &mut self,
        extra: Vec<PaddingElement>,
    ) -> Option<Vec<PaddingElement>> {
        match self.entries.values_mut().next() {
            Some(first) => first.grab_beginning_comment(extra),
            None => Some(extra),
        }
    }
}

#[cfg(test)]
mod test {
    use super::*;
    use crate::syntax_node::parameters_node::test::parameter;
    use crate::syntax_node::syntax_node::share;

    fn nuclide(node: &mut MaterialsNode, zaid: &str, fraction: &str) -> MaterialKey {
        node.push_nuclide(
            share(ValueNode::new_as_str(zaid, None, false)),
            share(ValueNode::new_as_f64(fraction, None, false).unwrap()),
        )
    }

    fn material() -> MaterialsNode {
        let mut node = MaterialsNode::default();
        nuclide(&mut node, "1001.80c", "2.0");
        node.push_parameter(parameter("plib", None, "84p")).unwrap();
        nuclide(&mut node, "8016.80c", "1.0");
        node
    }

    fn text(node: &MaterialsNode) -> String {
        node.format(Tolerances::default()).0
    }

    #[test]
    fn keeps_mixed_entries_in_order() {
        let node = material();
        assert_eq!(text(&node), "1001.80c 2.0 plib=84p 8016.80c 1.0 ");
        assert!(node.parameter(&ParameterKey::new("PLIB", None)).is_some());
    }

    #[test]
    fn entries_are_inserted_and_removed_without_reordering() {
        let mut node = material();
        let repeat = nuclide(&mut node, "1001.80c", "3.0");
        assert_eq!(node.index_of(&repeat), Some(3));
        let first = node.iter().next().unwrap().0.clone();
        node.remove(&first).unwrap();
        node.insert_nuclide(
            1,
            share(ValueNode::new_as_str("6000.80c", None, false)),
            share(ValueNode::new_as_f64("4.0", None, false).unwrap()),
        );
        assert_eq!(
            text(&node),
            "plib=84p 6000.80c 4.0 8016.80c 1.0 1001.80c 3.0 "
        );
    }

    #[test]
    fn a_repeated_parameter_is_rejected() {
        let mut node = material();
        assert!(node.push_parameter(parameter("plib", None, "04p")).is_err());
        assert_eq!(node.len(), 3);
    }

    #[test]
    fn json_round_trip() {
        let node = material();
        let json = serde_json::to_string(&node).unwrap();
        let mut loaded: MaterialsNode = serde_json::from_str(&json).unwrap();
        assert_eq!(text(&loaded), text(&node));
        // a loaded node doesn't hand out an ID it already used
        let added = nuclide(&mut loaded, "1002.80c", "1.0");
        assert_eq!(loaded.index_of(&added), Some(3));
    }
}
