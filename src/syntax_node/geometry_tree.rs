//! A cell's geometry: a binary tree of surface and cell numbers.
//!
//! The leaves are the source of truth. A shortcut only says how a run of adjacent
//! leaves was written. It shares their values, and it is ignored once it no longer
//! describes them.

use crate::syntax_node::list_node::ShortcutNode;
use crate::syntax_node::output::Output;
use crate::syntax_node::padding_node::{CommentNode, PaddingElement, PaddingNode};
use crate::syntax_node::syntax_node::{LineExpansion, Node, Shared, Tolerances, share};
use crate::syntax_node::value_node::ValueNode;
use indexmap::IndexMap;
use serde::{Deserialize, Serialize};
use std::sync::Arc;

/// How the sides of a tree are combined.
#[derive(Clone, Copy, Debug, PartialEq, Eq, Serialize, Deserialize)]
pub enum Operator {
    Intersection,
    Union,
    Complement,
    /// Parentheses.
    Group,
    /// A tree that only wraps a single leaf.
    Shift,
}

#[derive(Clone, Debug, Serialize, Deserialize)]
pub enum GeometryChild {
    Tree(Shared<GeometryTree>),
    Leaf(Shared<ValueNode>),
    /// A facet of a macrobody, such as `-5.2`. No shortcut covers one.
    Facet {
        /// A negatable ID, so it holds the sense.
        number: Shared<ValueNode>,
        /// What follows the point, and the padding after it.
        facet: Shared<ValueNode>,
    },
    Padding(Shared<PaddingNode>),
}

/// What a tree writes, flattened into order.
enum Piece {
    Leaf {
        value: Shared<ValueNode>,
        /// Whether only intersections join this to the leaf before, so one shortcut
        /// could write both.
        joined: bool,
    },
    Facet {
        number: Shared<ValueNode>,
        facet: Shared<ValueNode>,
    },
    Padding(Shared<PaddingNode>),
}

/// Writes `number.facet` and the padding after it.
fn write_facet(
    number: &Shared<ValueNode>,
    facet: &Shared<ValueNode>,
    out: &mut Output,
    tolerances: Tolerances,
    expansions: &mut Vec<LineExpansion>,
) {
    number
        .lock()
        .unwrap()
        .format_into(out, tolerances, expansions);
    out.push('.');
    facet
        .lock()
        .unwrap()
        .format_into(out, tolerances, expansions);
}

/// A shortcut and the pieces it is written in place of.
struct Run {
    first: usize,
    last: usize,
    /// The shortcut held by the tree.
    source: Shared<ShortcutNode>,
    /// What to write: the source, over only the leaves it still fits.
    shortcut: ShortcutNode,
    /// The number before it, if that was written by another shortcut.
    leading: Option<f64>,
}

#[derive(Clone, Debug, Serialize, Deserialize)]
#[serde(from = "SavedTree", into = "SavedTree")]
pub struct GeometryTree {
    /// In written order, keyed as Python does: `start_pad`, `left`, `operator`,
    /// `right` and `end_pad`.
    children: IndexMap<String, GeometryChild>,
    operator: Operator,
    /// Those of this tree's leaves. A tree shares the shortcuts of its children, so that
    /// the root can write them and each child can still write its own.
    shortcuts: Vec<Shared<ShortcutNode>>,
}

impl GeometryTree {
    pub fn new(operator: Operator, children: Vec<(&str, GeometryChild)>) -> Self {
        let mut tree = Self {
            children: IndexMap::new(),
            operator,
            shortcuts: Vec::new(),
        };
        for (key, child) in children {
            tree.insert(key, child);
        }
        tree
    }

    /// Replaces the operator and every child. The shortcuts are kept.
    pub fn reset(&mut self, operator: Operator, children: Vec<(&str, GeometryChild)>) {
        self.operator = operator;
        self.children.clear();
        for (key, child) in children {
            self.insert(key, child);
        }
    }

    pub fn shortcuts(&self) -> &[Shared<ShortcutNode>] {
        &self.shortcuts
    }

    pub fn operator(&self) -> Operator {
        self.operator
    }

    pub fn get(&self, key: &str) -> Option<&GeometryChild> {
        self.children.get(key)
    }

    /// Replaces the child at `key`, or adds it at the end.
    pub fn insert(&mut self, key: &str, child: GeometryChild) {
        if let GeometryChild::Tree(tree) = &child {
            for shortcut in tree.lock().unwrap().shortcuts.clone() {
                self.hold(shortcut);
            }
        }
        self.children.insert(key.to_string(), child);
    }

    pub fn left(&self) -> Option<&GeometryChild> {
        self.get("left")
    }

    pub fn right(&self) -> Option<&GeometryChild> {
        self.get("right")
    }

    /// Records how a run of leaves was written. Shortcuts are added in written order.
    ///
    /// One that starts on the last value of the shortcut before gives that value up.
    pub fn add_shortcut(&mut self, shortcut: Shared<ShortcutNode>) {
        let mut new = shortcut.lock().unwrap();
        let shares_start = self.shortcuts.last().is_some_and(|before| {
            let before = before.lock().unwrap().expansion();
            matches!(
                (before.last(), new.expansion().first()),
                (Some(end), Some(start)) if Arc::ptr_eq(end, start)
            )
        });
        if shares_start {
            new.give_up_start();
        }
        drop(new);
        self.hold(shortcut);
    }

    /// Keeps a shortcut, unless one already held is for any of the same values.
    fn hold(&mut self, shortcut: Shared<ShortcutNode>) {
        // the same one again must not be locked twice
        if self
            .shortcuts
            .iter()
            .any(|held| Arc::ptr_eq(held, &shortcut))
        {
            return;
        }
        let values = shortcut.lock().unwrap().expansion();
        let overlaps = self.shortcuts.iter().any(|held| {
            let held = held.lock().unwrap().expansion();
            values
                .iter()
                .any(|value| held.iter().any(|other| Arc::ptr_eq(value, other)))
        });
        if !overlaps {
            self.shortcuts.push(shortcut);
        }
    }

    /// Forgets the shortcuts that no longer describe any leaves. Their comments are
    /// kept at the end.
    pub fn drop_invalid_shortcuts(&mut self) {
        let runs = self.runs(&self.pieces());
        let moved = self.lost_comments(&runs);
        self.shortcuts
            .retain(|shortcut| runs.iter().any(|run| Arc::ptr_eq(&run.source, shortcut)));
        if let Some(moved) = moved {
            let mut padding = match self.get("end_pad") {
                Some(GeometryChild::Padding(old)) => old.lock().unwrap().clone(),
                _ => PaddingNode::default(),
            };
            padding.extend(moved);
            self.insert("end_pad", GeometryChild::Padding(share(padding)));
        }
    }

    /// The comments of the shortcuts that no run is written for.
    fn lost_comments(&self, runs: &[Run]) -> Option<PaddingNode> {
        let mut padding = PaddingNode::default();
        for shortcut in &self.shortcuts {
            if !runs.iter().any(|run| Arc::ptr_eq(&run.source, shortcut)) {
                for comment in shortcut.lock().unwrap().own_comments() {
                    padding.push_moved_comment(comment);
                }
            }
        }
        (!padding.is_empty()).then_some(padding)
    }

    /// The leaf values, in written order.
    pub fn leaves(&self) -> Vec<Shared<ValueNode>> {
        self.pieces()
            .into_iter()
            .filter_map(|piece| match piece {
                Piece::Leaf { value, .. } => Some(value),
                Piece::Facet { .. } | Piece::Padding(_) => None,
            })
            .collect()
    }

    fn pieces(&self) -> Vec<Piece> {
        let mut out = Vec::new();
        self.collect_pieces(&mut out, &mut false);
        out
    }

    /// `joined` says whether the next leaf is still only intersected with the last.
    fn collect_pieces(&self, out: &mut Vec<Piece>, joined: &mut bool) {
        // parentheses and complements set their contents apart from what's around them
        let encloses = matches!(self.operator, Operator::Group | Operator::Complement);
        *joined &= !encloses;
        for (key, child) in &self.children {
            if key == "operator" && self.operator == Operator::Union {
                *joined = false;
            }
            match child {
                GeometryChild::Tree(tree) => tree.lock().unwrap().collect_pieces(out, joined),
                GeometryChild::Leaf(leaf) => {
                    out.push(Piece::Leaf {
                        value: Arc::clone(leaf),
                        joined: *joined,
                    });
                    *joined = true;
                }
                GeometryChild::Facet { number, facet } => {
                    out.push(Piece::Facet {
                        number: Arc::clone(number),
                        facet: Arc::clone(facet),
                    });
                    *joined = false;
                }
                GeometryChild::Padding(padding) => {
                    // a shortcut has nowhere to write a comment between its values
                    *joined &= padding.lock().unwrap().comments().is_empty();
                    out.push(Piece::Padding(Arc::clone(padding)));
                }
            }
        }
        *joined &= !encloses;
    }

    /// The shortcuts that still apply, and where.
    fn runs(&self, pieces: &[Piece]) -> Vec<Run> {
        let mut runs: Vec<Run> = Vec::new();
        // in written order, which children taken one at a time needn't arrive in
        let mut sources: Vec<_> = self.shortcuts.iter().collect();
        sources.sort_by_cached_key(|source| {
            let values = source.lock().unwrap().expansion();
            values.first().and_then(|start| {
                pieces.iter().position(
                    |piece| matches!(piece, Piece::Leaf { value, .. } if Arc::ptr_eq(value, start)),
                )
            })
        });
        for source in sources {
            let guard = source.lock().unwrap();
            let found = find_run(pieces, &guard.expansion());
            let Some((&first, _)) = found.split_first() else {
                continue;
            };
            // the shortcut before leads into this one if this one carries on from it
            let leading = runs
                .last()
                .filter(|before| {
                    let next = pieces[before.last + 1..]
                        .iter()
                        .position(Piece::is_leaf)
                        .map(|offset| before.last + 1 + offset);
                    next == Some(first) && matches!(pieces[first], Piece::Leaf { joined: true, .. })
                })
                .and_then(|before| before.shortcut.last_number());
            let fitting = (1..=found.len()).rev().find_map(|length| {
                let shortcut = guard.truncated(length);
                shortcut
                    .fits(leading)
                    .then_some((found[length - 1], shortcut))
            });
            if let Some((last, shortcut)) = fitting {
                runs.push(Run {
                    first,
                    last,
                    source: Arc::clone(source),
                    shortcut,
                    leading,
                });
            }
        }
        runs
    }
}

impl Piece {
    fn is_leaf(&self) -> bool {
        matches!(self, Piece::Leaf { .. })
    }
}

/// Where the leading `values` are, for as long as they are still leaves next to each
/// other.
fn find_run(pieces: &[Piece], values: &[Shared<ValueNode>]) -> Vec<usize> {
    let is = |piece: &Piece, wanted| matches!(piece, Piece::Leaf { value, .. } if Arc::ptr_eq(value, wanted));
    let Some(start) = values.first() else {
        return Vec::new();
    };
    let Some(mut last) = pieces.iter().position(|piece| is(piece, start)) else {
        return Vec::new();
    };
    let mut found = vec![last];
    for wanted in &values[1..] {
        let Some(offset) = pieces[last + 1..].iter().position(Piece::is_leaf) else {
            break;
        };
        last += 1 + offset;
        match &pieces[last] {
            Piece::Leaf {
                value,
                joined: true,
            } if Arc::ptr_eq(value, wanted) => found.push(last),
            _ => break,
        }
    }
    found
}

impl Node for GeometryTree {
    fn format_into(
        &self,
        out: &mut Output,
        tolerances: Tolerances,
        expansions: &mut Vec<LineExpansion>,
    ) {
        let pieces = self.pieces();
        let found = self.runs(&pieces);
        let moved = self.lost_comments(&found);
        let mut runs = found.into_iter().peekable();
        // set after a number, which the next one mustn't run into
        let mut after_number = false;
        let mut i = 0;
        while i < pieces.len() {
            let run = runs.next_if(|run| run.first == i);
            let start = out.len();
            let is_number = match (&run, &pieces[i]) {
                (Some(run), _) => {
                    run.shortcut
                        .format_after_into(run.leading, out, tolerances, expansions);
                    i = run.last;
                    true
                }
                (None, Piece::Leaf { value, .. }) => {
                    value
                        .lock()
                        .unwrap()
                        .format_into(out, tolerances, expansions);
                    true
                }
                (None, Piece::Facet { number, facet }) => {
                    write_facet(number, facet, out, tolerances, expansions);
                    true
                }
                (None, Piece::Padding(padding)) => {
                    padding.lock().unwrap().write_from(0, out);
                    false
                }
            };
            let wrote = out.len() > start;
            if is_number && wrote {
                if after_number
                    && !out[..start].ends_with(char::is_whitespace)
                    && !out[start..].starts_with(char::is_whitespace)
                {
                    out.insert_space(start);
                }
                after_number = true;
            } else if wrote {
                after_number = false;
            }
            i += 1;
        }
        if let Some(moved) = moved {
            moved.write_from(0, out);
        }
    }

    fn comments(&self) -> Vec<Shared<CommentNode>> {
        let pieces = self.pieces();
        let found = self.runs(&pieces);
        let moved = self.lost_comments(&found);
        let mut runs = found.into_iter().peekable();
        let mut out = Vec::new();
        let mut i = 0;
        while i < pieces.len() {
            if let Some(run) = runs.next_if(|run| run.first == i) {
                out.extend(run.shortcut.comments());
                i = run.last;
            } else {
                match &pieces[i] {
                    Piece::Leaf { value, .. } => out.extend(value.lock().unwrap().comments()),
                    Piece::Facet { number, facet } => {
                        out.extend(number.lock().unwrap().comments());
                        out.extend(facet.lock().unwrap().comments());
                    }
                    Piece::Padding(padding) => out.extend(padding.lock().unwrap().comments()),
                }
            }
            i += 1;
        }
        if let Some(moved) = moved {
            out.extend(moved.comments());
        }
        out
    }

    fn trailing_comment(&self) -> Option<Vec<PaddingElement>> {
        match self.children.values().next_back()? {
            GeometryChild::Tree(tree) => tree.lock().unwrap().trailing_comment(),
            GeometryChild::Leaf(leaf) => leaf.lock().unwrap().trailing_comment(),
            GeometryChild::Facet { facet, .. } => facet.lock().unwrap().trailing_comment(),
            GeometryChild::Padding(padding) => padding.lock().unwrap().trailing_comment(),
        }
    }

    fn delete_trailing_comment(&mut self) {
        match self.children.values().next_back() {
            Some(GeometryChild::Tree(tree)) => tree.lock().unwrap().delete_trailing_comment(),
            Some(GeometryChild::Leaf(leaf)) => leaf.lock().unwrap().delete_trailing_comment(),
            Some(GeometryChild::Facet { facet, .. }) => {
                facet.lock().unwrap().delete_trailing_comment()
            }
            Some(GeometryChild::Padding(padding)) => {
                padding.lock().unwrap().delete_trailing_comment()
            }
            None => (),
        }
    }

    fn grab_beginning_comment(
        &mut self,
        extra: Vec<PaddingElement>,
    ) -> Option<Vec<PaddingElement>> {
        match self.children.values().next() {
            Some(GeometryChild::Tree(tree)) => tree.lock().unwrap().grab_beginning_comment(extra),
            Some(GeometryChild::Leaf(leaf)) => leaf.lock().unwrap().grab_beginning_comment(extra),
            Some(GeometryChild::Facet { number, .. }) => {
                number.lock().unwrap().grab_beginning_comment(extra)
            }
            Some(GeometryChild::Padding(padding)) => {
                padding.lock().unwrap().grab_beginning_comment(extra)
            }
            None => Some(extra),
        }
    }
}

/// A tree as saved. A shortcut's values are left out, since they are leaves: only
/// where they start and how many there are is kept.
#[derive(Serialize, Deserialize)]
struct SavedTree {
    #[serde(with = "indexmap::map::serde_seq")]
    children: IndexMap<String, GeometryChild>,
    operator: Operator,
    shortcuts: Vec<SavedShortcut>,
}

#[derive(Serialize, Deserialize)]
struct SavedShortcut {
    /// The index of the first leaf it covers.
    first_leaf: usize,
    leaf_count: usize,
    shortcut: ShortcutNode,
}

impl From<GeometryTree> for SavedTree {
    fn from(tree: GeometryTree) -> Self {
        let mut tree = tree;
        // one that no longer applies has no leaves to point to, but keeps its comments
        tree.drop_invalid_shortcuts();
        let leaves = tree.leaves();
        let shortcuts = tree
            .runs(&tree.pieces())
            .into_iter()
            .filter_map(|run| {
                let mut shortcut = run.shortcut;
                let values = shortcut.expansion();
                let first_leaf = leaves
                    .iter()
                    .position(|leaf| Arc::ptr_eq(leaf, &values[0]))?;
                shortcut.set_expansion(Vec::new());
                Some(SavedShortcut {
                    first_leaf,
                    leaf_count: values.len(),
                    shortcut,
                })
            })
            .collect();
        Self {
            children: tree.children,
            operator: tree.operator,
            shortcuts,
        }
    }
}

impl From<SavedTree> for GeometryTree {
    fn from(saved: SavedTree) -> Self {
        let mut tree = Self {
            children: saved.children,
            operator: saved.operator,
            shortcuts: Vec::new(),
        };
        let leaves = tree.leaves();
        for mut entry in saved.shortcuts {
            let range = entry.first_leaf..entry.first_leaf.saturating_add(entry.leaf_count);
            if let Some(values) = leaves.get(range) {
                entry.shortcut.set_expansion(values.to_vec());
                tree.shortcuts.push(share(entry.shortcut));
            }
        }
        tree
    }
}

#[cfg(test)]
mod test {
    use super::*;
    use crate::syntax_node::list_node::{NumberKind, ShortcutKind};
    use crate::syntax_node::value_node::ValueType;

    fn pad(text: &str) -> Option<Shared<PaddingNode>> {
        Some(share(PaddingNode::new(text)))
    }

    /// A parsed leaf, followed by `after`.
    fn leaf(token: &str, after: &str) -> Shared<ValueNode> {
        let padding = (!after.is_empty()).then(|| PaddingNode::new(after));
        let never_pad = padding.is_none();
        share(ValueNode::new_as_i64(token, padding.map(share), never_pad).unwrap())
    }

    fn word(text: &str) -> Shared<ValueNode> {
        share(ValueNode::new_as_str(text, None, true))
    }

    fn shortcut(
        kind: ShortcutKind,
        count: &str,
        letter: &str,
        previous: &Shared<ValueNode>,
        end: Option<&Shared<ValueNode>>,
        after_letter: &str,
    ) -> Shared<ShortcutNode> {
        let node = ShortcutNode::from_parse(
            kind,
            (!count.is_empty()).then(|| leaf(count, "")),
            word(letter),
            Some(Arc::clone(previous)),
            end.cloned(),
            pad(after_letter),
            None,
            NumberKind::Int,
        );
        share(node.unwrap())
    }

    /// The left leaning tree the parser makes of `leaves`, each joined by `operators`.
    fn tree(leaves: &[Shared<ValueNode>], operators: &[(Operator, &str)]) -> GeometryTree {
        let mut tree = GeometryTree::new(
            Operator::Shift,
            vec![("left", GeometryChild::Leaf(Arc::clone(&leaves[0])))],
        );
        for (leaf, &(operator, text)) in leaves[1..].iter().zip(operators) {
            tree = GeometryTree::new(
                operator,
                vec![
                    ("left", GeometryChild::Tree(share(tree))),
                    (
                        "operator",
                        GeometryChild::Padding(share(PaddingNode::new(text))),
                    ),
                    ("right", GeometryChild::Leaf(Arc::clone(leaf))),
                ],
            );
        }
        tree
    }

    const AND: (Operator, &str) = (Operator::Intersection, "");
    const SPACE: (Operator, &str) = (Operator::Intersection, " ");
    const OR: (Operator, &str) = (Operator::Union, ":");

    fn text(tree: &GeometryTree) -> String {
        tree.format(Tolerances::default()).0
    }

    fn set(value: &Shared<ValueNode>, number: i64) {
        value
            .lock()
            .unwrap()
            .set_value(ValueType::Int(Some(number)))
            .unwrap();
    }

    /// `1  2i  4`, and its leaves.
    fn interpolate() -> (GeometryTree, Vec<Shared<ValueNode>>) {
        let start = leaf("1", "  ");
        let end = leaf("4", "");
        let short = shortcut(
            ShortcutKind::Interpolate,
            "2",
            "i",
            &start,
            Some(&end),
            "  ",
        );
        let leaves = short.lock().unwrap().expansion();
        let mut tree = tree(&leaves, &[AND; 3]);
        tree.add_shortcut(short);
        (tree, leaves)
    }

    #[test]
    fn a_tree_shares_its_childs_shortcuts() {
        let (inner, _) = interpolate();
        let inner = share(inner);
        let mut outer = GeometryTree::new(
            Operator::Shift,
            vec![("left", GeometryChild::Tree(Arc::clone(&inner)))],
        );
        // and taking it again doesn't repeat them
        outer.insert("left", GeometryChild::Tree(Arc::clone(&inner)));
        assert_eq!(outer.shortcuts().len(), 1);
        assert_eq!(text(&outer), "1  2i  4");
        assert_eq!(text(&inner.lock().unwrap()), "1  2i  4");
    }

    #[test]
    fn an_unchanged_shortcut_is_written_as_it_was() {
        let (inner, _) = interpolate();
        let group = GeometryTree::new(
            Operator::Group,
            vec![
                (
                    "start_pad",
                    GeometryChild::Padding(share(PaddingNode::new("("))),
                ),
                ("left", GeometryChild::Tree(share(inner))),
                (
                    "end_pad",
                    GeometryChild::Padding(share(PaddingNode::new(")"))),
                ),
            ],
        );
        // shortcuts belong to the root
        assert_eq!(group.shortcuts().len(), 1);
        assert_eq!(text(&group), "(1  2i  4)");
    }

    #[test]
    fn repeats_and_multiplies_keep_their_text() {
        let start = leaf("1", " ");
        let short = shortcut(ShortcutKind::Repeat, "2", "r", &start, None, "");
        let mut leaves = short.lock().unwrap().expansion();
        leaves.push(leaf("7", ""));
        let mut repeat = tree(&leaves, &[AND, AND, OR]);
        repeat.add_shortcut(short);
        assert_eq!(text(&repeat), "1 2r:7");

        let start = leaf("2", " ");
        let short = shortcut(ShortcutKind::Multiply, "2", "m", &start, None, "");
        let mut leaves = short.lock().unwrap().expansion();
        leaves.push(leaf("-8", ""));
        let mut multiply = tree(&leaves, &[AND, SPACE]);
        multiply.add_shortcut(short);
        assert_eq!(text(&multiply), "2 2m -8");
    }

    #[test]
    fn a_shortcut_follows_its_leaves() {
        let (tree, leaves) = interpolate();
        for (leaf, number) in leaves.iter().zip([11, 12, 13, 14]) {
            set(leaf, number);
        }
        assert_eq!(text(&tree), "11 2i  14");
    }

    #[test]
    fn a_shortcut_that_no_longer_fits_is_dropped() {
        let (mut tree, leaves) = interpolate();
        set(&leaves[1], 20);
        assert_eq!(text(&tree), "1  20 3 4");
        tree.drop_invalid_shortcuts();
        assert!(tree.shortcuts.is_empty());
    }

    #[test]
    fn a_shortcut_is_dropped_when_its_leaves_are_replaced_or_separated() {
        let (tree, leaves) = interpolate();
        let mut replaced = tree.clone();
        replaced.insert("right", GeometryChild::Leaf(leaf("4", "")));
        // what is left of it still fits
        assert_eq!(text(&replaced), "1  1i  3 4");

        let mut union = self::tree(&leaves, &[AND, OR, AND]);
        union.shortcuts = tree.shortcuts.clone();
        assert_eq!(text(&union), "1  2 :3 4");
    }

    #[test]
    fn the_operator_decides_not_its_text() {
        let (tree, leaves) = interpolate();
        let mut union = self::tree(&leaves, &[AND, (Operator::Union, ""), AND]);
        union.shortcuts = tree.shortcuts.clone();
        assert!(union.runs(&union.pieces()).is_empty());
    }

    #[test]
    fn a_shortcut_shrinks_to_the_leaves_it_still_fits() {
        let start = leaf("1", " ");
        let short = shortcut(ShortcutKind::Repeat, "2", "r", &start, None, "");
        let leaves = short.lock().unwrap().expansion();
        let mut repeat = tree(&leaves, &[AND; 2]);
        repeat.add_shortcut(short);
        set(&leaves[2], 9);
        assert_eq!(text(&repeat).trim_end(), "1 1r 9");

        let (tree, leaves) = interpolate();
        set(&leaves[3], 20);
        assert_eq!(text(&tree), "1  1i  3 20");
        let loaded: GeometryTree =
            serde_json::from_str(&serde_json::to_string(&tree).unwrap()).unwrap();
        assert_eq!(text(&loaded), "1  1i  3 20");
        // the shortcut itself is kept whole, so it grows back
        set(&leaves[3], 4);
        assert_eq!(text(&tree), "1  2i  4");
    }

    #[test]
    fn a_shortcut_that_evaporates_leaves_its_comment_at_the_end() {
        let (mut tree, leaves) = interpolate();
        let mut note = PaddingNode::new(" ");
        note.append_comment("$ note");
        note.append_text("\n     ");
        tree.shortcuts[0]
            .lock()
            .unwrap()
            .set_letter_padding(share(note));
        set(&leaves[1], 20);

        let expected = "1  20 3 4 $ note";
        assert_eq!(text(&tree), expected);
        assert_eq!(tree.comments().len(), 1);
        let loaded: GeometryTree =
            serde_json::from_str(&serde_json::to_string(&tree).unwrap()).unwrap();
        assert_eq!(text(&loaded), expected);
        tree.drop_invalid_shortcuts();
        assert!(tree.shortcuts.is_empty());
        assert_eq!(text(&tree), expected);
        assert_eq!(tree.comments().len(), 1);
    }

    #[test]
    fn a_comment_on_a_hidden_value_drops_the_shortcut() {
        let (tree, leaves) = interpolate();
        let mut padding = PaddingNode::new(" ");
        padding.append_comment("$ middle");
        padding.append_text("\n     ");
        let mut commented = ValueNode::new_as_i64("2", Some(share(padding)), false).unwrap();
        commented.convert_to_int().unwrap();
        let commented = share(commented);
        let mut leaves = leaves;
        leaves[1] = Arc::clone(&commented);
        let short = tree.shortcuts[0].clone();
        short.lock().unwrap().set_expansion(leaves.clone());
        let mut tree = self::tree(&leaves, &[AND; 3]);
        tree.add_shortcut(short);
        assert_eq!(text(&tree), "1  2 $ middle\n     3 4");
    }

    #[test]
    fn a_comment_between_values_is_not_lost() {
        let (tree, leaves) = interpolate();
        let mut padding = PaddingNode::new(" ");
        padding.append_comment("$ hi");
        padding.append_text("\n     ");
        let mut commented = self::tree(&leaves, &[AND; 3]);
        commented.insert("operator", GeometryChild::Padding(share(padding)));
        commented.shortcuts = tree.shortcuts.clone();
        assert_eq!(commented.comments().len(), 1);
        assert!(text(&commented).contains("$ hi\n"));
    }

    #[test]
    fn shortcuts_may_share_a_value() {
        let (mut tree, mut leaves) = interpolate();
        let second = shortcut(ShortcutKind::Repeat, "2", "r", &leaves[3], None, "");
        let copies = second.lock().unwrap().expansion();
        leaves.extend_from_slice(&copies[1..]);
        let shortcuts = tree.shortcuts.clone();
        tree = self::tree(&leaves, &[AND; 5]);
        tree.shortcuts = shortcuts;
        tree.add_shortcut(second);
        assert_eq!(text(&tree), "1  2i  4 2r");
    }

    #[test]
    fn json_links_shortcuts_back_to_their_leaves() {
        let (tree, _) = interpolate();
        let json = serde_json::to_string(&tree).unwrap();
        let loaded: GeometryTree = serde_json::from_str(&json).unwrap();
        assert_eq!(text(&loaded), "1  2i  4");
        let leaves = loaded.leaves();
        let held = loaded.shortcuts[0].lock().unwrap().expansion();
        assert!(leaves.iter().zip(&held).all(|(a, b)| Arc::ptr_eq(a, b)));
    }
}
