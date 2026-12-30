//! The classifier of an input, such as `M4`, `*F104:n,p` or `IMP:n`.

use crate::syntax_node::padding_node::{CommentNode, PaddingElement, PaddingNode};
use crate::syntax_node::particle_node::ParticleNode;
use crate::syntax_node::syntax_node::{LineExpansion, Node, Shared, Tolerances};
use crate::syntax_node::value_node::ValueNode;
use serde::{Deserialize, Serialize};

/// The parts of a classifier, in the order they are written. None of the values
/// have padding of their own.
#[derive(Clone, Debug, Serialize, Deserialize)]
pub struct ClassifierNode {
    _modifier: Option<Shared<ValueNode>>,
    _prefix: Shared<ValueNode>,
    _number: Option<Shared<ValueNode>>,
    _particles: Option<Shared<ParticleNode>>,
    _padding: Option<Shared<PaddingNode>>,
}

impl ClassifierNode {
    /// A classifier with only a prefix.
    pub fn new(prefix: Shared<ValueNode>) -> Self {
        Self {
            _modifier: None,
            _prefix: prefix,
            _number: None,
            _particles: None,
            _padding: None,
        }
    }

    pub fn prefix(&self) -> &Shared<ValueNode> {
        &self._prefix
    }

    /// The `*` or `+` before the prefix.
    pub fn modifier(&self) -> Option<&Shared<ValueNode>> {
        self._modifier.as_ref()
    }

    pub fn set_modifier(&mut self, modifier: Option<Shared<ValueNode>>) {
        self._modifier = modifier;
    }

    /// The number after the prefix.
    pub fn number(&self) -> Option<&Shared<ValueNode>> {
        self._number.as_ref()
    }

    pub fn set_number(&mut self, number: Option<Shared<ValueNode>>) {
        self._number = number;
    }

    /// The particles named after the `:`.
    pub fn particles(&self) -> Option<&Shared<ParticleNode>> {
        self._particles.as_ref()
    }

    pub fn set_particles(&mut self, particles: Option<Shared<ParticleNode>>) {
        self._particles = particles;
    }

    /// What follows the classifier.
    pub fn padding(&self) -> Option<&Shared<PaddingNode>> {
        self._padding.as_ref()
    }

    pub fn set_padding(&mut self, padding: Option<Shared<PaddingNode>>) {
        self._padding = padding;
    }
}

impl Node for ClassifierNode {
    fn format_into(
        &self,
        out: &mut String,
        tolerances: Tolerances,
        expansions: &mut Vec<LineExpansion>,
    ) {
        let values = [&self._modifier, &Some(self._prefix.clone()), &self._number];
        for value in values.into_iter().flatten() {
            value
                .lock()
                .unwrap()
                .format_into(out, tolerances, expansions);
        }
        if let Some(particles) = &self._particles {
            particles
                .lock()
                .unwrap()
                .format_into(out, tolerances, expansions);
        }
        if let Some(padding) = &self._padding {
            padding.lock().unwrap().write_from(0, out);
        }
    }

    fn comments(&self) -> Vec<Shared<CommentNode>> {
        self._padding
            .as_ref()
            .map_or_else(Vec::new, |padding| padding.lock().unwrap().comments())
    }

    fn trailing_comment(&self) -> Option<Vec<PaddingElement>> {
        self._padding.as_ref()?.lock().unwrap().trailing_comment()
    }

    fn delete_trailing_comment(&mut self) {
        if let Some(padding) = &self._padding {
            padding.lock().unwrap().delete_trailing_comment();
        }
    }

    fn grab_beginning_comment(
        &mut self,
        extra: Vec<PaddingElement>,
    ) -> Option<Vec<PaddingElement>> {
        Some(extra)
    }
}

#[cfg(test)]
mod test {
    use super::*;
    use crate::syntax_node::syntax_node::share;

    fn classifier() -> ClassifierNode {
        let word = |text| share(ValueNode::new_as_str(text, None, true));
        let mut padding = PaddingNode::new(" ");
        padding.append_comment("$ hi");
        ClassifierNode {
            _modifier: Some(word("*")),
            _number: Some(share(ValueNode::new_as_i64("104", None, true).unwrap())),
            _particles: Some(share(ParticleNode::new(":n,p"))),
            _padding: Some(share(padding)),
            ..ClassifierNode::new(word("F"))
        }
    }

    #[test]
    fn writes_its_parts_in_order() {
        let node = classifier();
        assert_eq!(node.format(Tolerances::default()).0, "*F104:n,p $ hi");
        assert_eq!(node.comments().len(), 1);
    }

    #[test]
    fn json_round_trip() {
        let json = serde_json::to_string(&classifier()).unwrap();
        let loaded: ClassifierNode = serde_json::from_str(&json).unwrap();
        assert_eq!(loaded.format(Tolerances::default()).0, "*F104:n,p $ hi");
    }
}
