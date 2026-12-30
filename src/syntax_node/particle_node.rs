//! The particle designator of a classifier, such as `:n,p`.

use crate::syntax_node::output::Output;
use crate::syntax_node::padding_node::{CommentNode, PaddingElement};
use crate::syntax_node::syntax_node::{LineExpansion, Node, Shared, Tolerances};
use indexmap::IndexSet;
use serde::{Deserialize, Serialize};

/// The particles named by a classifier.
///
/// Each is held as its symbol in upper case, such as `N` or `-H`. What the symbols
/// mean is left to Python's `Particle`.
#[derive(Clone, Debug, Serialize, Deserialize)]
pub struct ParticleNode {
    token: Box<str>,
    particles: IndexSet<Box<str>>,
}

impl ParticleNode {
    pub fn new(token: &str) -> Self {
        let particles = token
            .replace(':', "")
            .split(',')
            .filter(|symbol| !symbol.is_empty())
            .map(|symbol| symbol.to_uppercase().into())
            .collect();
        Self {
            token: token.into(),
            particles,
        }
    }

    /// The text this was parsed from.
    pub fn token(&self) -> &str {
        &self.token
    }

    /// The symbols, in the order written.
    pub fn particles(&self) -> impl Iterator<Item = &str> {
        self.particles.iter().map(|symbol| &**symbol)
    }

    pub fn contains(&self, symbol: &str) -> bool {
        self.particles.contains(symbol.to_uppercase().as_str())
    }

    /// Makes these the particles, in this order.
    pub fn set_particles<'a>(&mut self, symbols: impl IntoIterator<Item = &'a str>) {
        self.particles = symbols
            .into_iter()
            .map(|symbol| symbol.to_uppercase().into())
            .collect();
    }

    /// Adds a particle at the end, unless it is already there.
    pub fn add(&mut self, symbol: &str) {
        self.particles.insert(symbol.to_uppercase().into());
    }

    /// Removes a particle, keeping the order of the rest. Returns whether it was there.
    pub fn remove(&mut self, symbol: &str) -> bool {
        self.particles.shift_remove(symbol.to_uppercase().as_str())
    }

    /// Whether at least half of the letters were written in upper case.
    fn is_upper(&self) -> bool {
        let letters = self.token.chars().filter(char::is_ascii_alphabetic);
        let (upper, total) = letters.fold((0, 0), |(upper, total), letter| {
            (upper + usize::from(letter.is_ascii_uppercase()), total + 1)
        });
        total > 0 && 2 * upper >= total
    }
}

impl Node for ParticleNode {
    fn format_into(
        &self,
        out: &mut Output,
        _tolerances: Tolerances,
        _expansions: &mut Vec<LineExpansion>,
    ) {
        let upper = self.is_upper();
        out.push(':');
        for (i, symbol) in self.particles().enumerate() {
            if i > 0 {
                out.push(',');
            }
            if upper {
                out.push_str(symbol);
            } else {
                out.push_str(&symbol.to_lowercase());
            }
        }
    }

    fn comments(&self) -> Vec<Shared<CommentNode>> {
        Vec::new()
    }

    fn trailing_comment(&self) -> Option<Vec<PaddingElement>> {
        None
    }

    fn delete_trailing_comment(&mut self) {}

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

    fn text(node: &ParticleNode) -> String {
        node.format(Tolerances::default()).0
    }

    #[test]
    fn writes_in_the_case_it_was_read() {
        for (token, expected) in [
            (":n,p", ":n,p"),
            (":N,P", ":N,P"),
            (":N,p", ":N,P"),
            (":n,p,E", ":n,p,e"),
            (":h,-h", ":h,-h"),
            (":|", ":|"),
        ] {
            assert_eq!(text(&ParticleNode::new(token)), expected, "{token}");
        }
    }

    #[test]
    fn keeps_order_and_has_no_duplicates() {
        let mut node = ParticleNode::new(":n,p,N");
        assert!(node.contains("n"));
        node.add("e");
        node.add("P");
        assert!(node.remove("n"));
        assert!(!node.remove("n"));
        assert_eq!(text(&node), ":p,e");
        assert_eq!(node.token(), ":n,p,N");
    }

    #[test]
    fn json_round_trip() {
        let node = ParticleNode::new(":P,N");
        let json = serde_json::to_string(&node).unwrap();
        let loaded: ParticleNode = serde_json::from_str(&json).unwrap();
        assert_eq!(text(&loaded), ":P,N");
    }
}
