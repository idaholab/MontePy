use crate::syntax_node::padding_node::PaddingNode;
use crate::syntax_node::syntax_node::Shared;
use crate::syntax_node::value_node::ValueNode;
use serde::{Deserialize, Serialize};

/// Placeholder until `ShortcutNode` is ported. Replace this with the real type.
///
/// TODO: Shortcuts are stored where they first occur. Geometry (`cell_parser.py`
/// `geometry_term`, and `GeometryTree.mark_last_leaf_shortcut`) also keeps them,
/// so this isn't only a list item. Decide whether `ListItem::Shortcut` and the
/// geometry leaf share one type, and where the expansion is stored.
#[derive(Clone, Debug, Serialize, Deserialize)]
pub struct ShortcutNode {}

/// An ordered run of tally items. Structural tokens (parentheses, brackets, `<`,
/// `,`, `:`) and padding are never items; they live in the node that owns them.
#[derive(Clone, Debug, Serialize, Deserialize)]
pub struct ListNode {
    _items: Vec<ListItem>,
    /// Whitespace after the last item, kept on the list rather than as an item.
    _padding: Option<Shared<PaddingNode>>,
}

/// One entry of a `ListNode`.
#[derive(Clone, Debug, Serialize, Deserialize)]
pub enum ListItem {
    Value(Shared<ValueNode>),
    Shortcut(Shared<ShortcutNode>),
    Group(Shared<GroupNode>),
    Lattice(Shared<LatticeNode>),
}

/// A parenthesized group. Its existence is what makes it grouped (`is_grouped`),
/// so there is no separate flag. Groups can nest in both `F` and `FM` tallies.
#[derive(Clone, Debug, Serialize, Deserialize)]
pub struct GroupNode {
    _open: Shared<ValueNode>,
    _body: GroupBody,
    _close: Shared<ValueNode>,
}

/// What a group holds.
#[derive(Clone, Debug, Serialize, Deserialize)]
pub enum GroupBody {
    /// Entries that share one bin. The manual calls this a union.
    Union(Shared<ListNode>),
    /// A `<` chain, with its levels in written order.
    Path { levels: Vec<PathLevel> },
}

/// One level of a `<` chain, and the `<` after it. The last level has no `<`.
#[derive(Clone, Debug, Serialize, Deserialize)]
pub struct PathLevel {
    _list: Shared<ListNode>,
    _sep: Option<Shared<ValueNode>>,
}

/// A lattice cell and its index brackets, e.g. `c2[i1 . . . i2]`. Only valid on
/// a level after a `<` (manual section 5.9.1.5.2); the parser checks that.
#[derive(Clone, Debug, Serialize, Deserialize)]
pub struct LatticeNode {
    _cell: LatticeCell,
    _open: Shared<ValueNode>,
    _elements: Vec<LatticeElement>,
    _close: Shared<ValueNode>,
}

/// One comma-separated element of a lattice bracket, e.g. `i1 i2 i3,`.
#[derive(Clone, Debug, Serialize, Deserialize)]
pub struct LatticeElement {
    _indices: Vec<LatticeIndex>,
    /// The comma after this element. `None` on the last element.
    _comma: Option<Shared<ValueNode>>,
}

/// The cell a lattice applies to. A group can't be a lattice cell.
#[derive(Clone, Debug, Serialize, Deserialize)]
pub enum LatticeCell {
    Value(Shared<ValueNode>),
    Shortcut(Shared<ShortcutNode>),
}

/// One index in a lattice bracket: a single element, or a `start:end` range.
#[derive(Clone, Debug, Serialize, Deserialize)]
pub enum LatticeIndex {
    Single(Shared<ValueNode>),
    Range {
        _start: Shared<ValueNode>,
        _sep: Shared<ValueNode>,
        _end: Shared<ValueNode>,
    },
}
