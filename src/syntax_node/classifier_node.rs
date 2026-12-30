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
    pub modifier: Option<Shared<ValueNode>>,
    pub prefix: Shared<ValueNode>,
    pub number: Option<Shared<ValueNode>>,
    pub particles: Option<Shared<ParticleNode>>,
    pub padding: Option<Shared<PaddingNode>>,
}

impl ClassifierNode {
    /// A classifier with only a prefix.
    pub fn new(prefix: Shared<ValueNode>) -> Self {
        Self {
            modifier: None,
            prefix,
            number: None,
            particles: None,
            padding: None,
        }
    }
}

impl Node for ClassifierNode {
    fn format_into(
        &self,
        out: &mut String,
        tolerances: Tolerances,
        expansions: &mut Vec<LineExpansion>,
    ) {
        let values = [&self.modifier, &Some(self.prefix.clone()), &self.number];
        for value in values.into_iter().flatten() {
            value
                .lock()
                .unwrap()
                .format_into(out, tolerances, expansions);
        }
        if let Some(particles) = &self.particles {
            particles
                .lock()
                .unwrap()
                .format_into(out, tolerances, expansions);
        }
        if let Some(padding) = &self.padding {
            padding.lock().unwrap().write_from(0, out);
        }
    }

    fn comments(&self) -> Vec<Shared<CommentNode>> {
        self.padding
            .as_ref()
            .map_or_else(Vec::new, |padding| padding.lock().unwrap().comments())
    }

    fn trailing_comment(&self) -> Option<Vec<PaddingElement>> {
        self.padding.as_ref()?.lock().unwrap().trailing_comment()
    }

    fn delete_trailing_comment(&mut self) {
        if let Some(padding) = &self.padding {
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
            modifier: Some(word("*")),
            number: Some(share(ValueNode::new_as_i64("104", None, true).unwrap())),
            particles: Some(share(ParticleNode::new(":n,p"))),
            padding: Some(share(padding)),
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
