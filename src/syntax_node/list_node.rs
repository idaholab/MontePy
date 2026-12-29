use crate::syntax_node::number_format::is_close;
use crate::syntax_node::padding_node::{CommentNode, PaddingNode};
use crate::syntax_node::syntax_node::{Formatted, Node, Shared, Tolerances, share};
use crate::syntax_node::value_node::{ValueError, ValueNode, ValueType};
use serde::{Deserialize, Serialize};
use std::collections::VecDeque;
use std::sync::Arc;

/// The five shortcuts MCNP allows: `nR`, `xM`, `nI`, `nILOG` and `nJ`.
#[derive(Clone, Copy, Debug, PartialEq, Eq, Serialize, Deserialize)]
pub enum ShortcutKind {
    Repeat,
    Multiply,
    Jump,
    Interpolate,
    LogInterpolate,
}

/// Whether the values a shortcut stands for are integers or floats.
#[derive(Clone, Copy, Debug, PartialEq, Eq, Serialize, Deserialize)]
pub enum NumberKind {
    Int,
    Float,
}

/// A shortcut that could not be built from its tokens.
#[derive(Debug)]
pub enum ShortcutError {
    /// A repeat, multiply or interpolate needs a value before it, and there was none,
    /// because the value before it was a jump.
    AfterJump(ShortcutKind),
    /// A multiply by zero can't be undone, since the factor would be a division by zero.
    ZeroBase,
    /// A log interpolate needs positive end points.
    NonPositiveLog,
    /// An interpolate needs an end value with a value.
    UnsetEnd,
    /// The factor, count or a generated value couldn't be read or built.
    BadNumber(String),
    Value(ValueError),
}

impl From<ValueError> for ShortcutError {
    fn from(error: ValueError) -> Self {
        ShortcutError::Value(error)
    }
}

/// The end points and step of an interpolate. For a log interpolate, `begin`, `end`
/// and `spacing` are in base-10 logarithms.
#[derive(Clone, Copy, Debug, Serialize, Deserialize)]
pub struct InterpolateRange {
    begin: f64,
    end: f64,
    spacing: f64,
}

/// A shortcut, e.g. `2R`, `3M`, `2I` or `3J`, with the values it stands for.
///
/// The expansion holds the values the shortcut absorbed, in order. The previous value
/// a shortcut repeats, multiplies or interpolates from is absorbed too, so it isn't a
/// separate item of its list. A shortcut's position is where it first occurs.
///
/// TODO: Shortcuts are stored where they first occur. Geometry (`cell_parser.py`
/// `geometry_term`, and `GeometryTree.mark_last_leaf_shortcut`) also keeps them,
/// so this isn't only a list item. Decide whether `ListItem::Shortcut` and the
/// geometry leaf share one type, and where the expansion is stored.
#[derive(Clone, Debug, Serialize, Deserialize)]
pub struct ShortcutNode {
    _kind: ShortcutKind,
    _data_type: NumberKind,
    /// Whether it was parsed, rather than made from its kind. Only an orphan jump
    /// (not parsed) is dropped from the end of a list.
    _parsed: bool,
    /// The count as written, e.g. `3` in `3I`, or the factor of a multiply. Unset
    /// when left out.
    _count: Shared<ValueNode>,
    /// The letter as written, e.g. `I` in `3I`, or `ILOG` in `3ILOG`.
    _letter: Shared<ValueNode>,
    /// The padding between the letter and the end value of an interpolate.
    _letter_padding: Shared<PaddingNode>,
    _expansion: VecDeque<Shared<ValueNode>>,
    /// Whether the expansion starts with the value before the shortcut.
    _owns_start: bool,
    /// The range of an interpolate. `None` for other shortcuts, and for an interpolate
    /// made from its kind alone.
    _range: Option<InterpolateRange>,
    /// Set by a multiply when it takes its first value. It stops a second value from
    /// being taken, when the first was already taken from a neighbouring shortcut.
    _full: bool,
    _end_pad: Option<Shared<PaddingNode>>,
}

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

/// The number a value holds, if it holds one.
fn number(value: &ValueType) -> Option<f64> {
    match value {
        ValueType::Int(value) => value.map(|value| value as f64),
        ValueType::Float(value) | ValueType::NegatableFloat(value, _) => *value,
        ValueType::NegatableId(value, _) => value.map(|value| value as f64),
        ValueType::Str(_) | ValueType::EnumStr(_) => None,
    }
}

/// The text a value holds, if it is a string.
fn text(value: &ValueType) -> Option<&str> {
    match value {
        ValueType::Str(value) | ValueType::EnumStr(value) => value.as_deref(),
        _ => None,
    }
}

/// Which family a value belongs to. Int and float values are different types, so a
/// repeat won't take a float after an int.
fn type_class(value: &ValueType) -> u8 {
    match value {
        ValueType::Int(_) | ValueType::NegatableId(..) => 0,
        ValueType::Float(_) | ValueType::NegatableFloat(..) => 1,
        ValueType::Str(_) | ValueType::EnumStr(_) => 2,
    }
}

fn number_of(value: &Shared<ValueNode>) -> Option<f64> {
    number(&value.lock().unwrap().value_type())
}

/// A value of the given kind, holding `number`.
fn make_number(number: f64, kind: NumberKind) -> Result<ValueNode, ValueError> {
    let value = match kind {
        NumberKind::Int => ValueType::Int(Some(number as i64)),
        NumberKind::Float => ValueType::Float(Some(number)),
    };
    ValueNode::from_value(value, false)
}

/// Joins formatted parts in order, keeping every line expansion.
fn join(parts: impl IntoIterator<Item = Formatted>) -> Formatted {
    let mut text = String::new();
    let mut expansions = Vec::new();
    for (part, warnings) in parts {
        text.push_str(&part);
        expansions.extend(warnings.into_iter().flatten());
    }
    (text, (!expansions.is_empty()).then_some(expansions))
}

/// Formats a value. An unset value isn't written, and neither is its padding.
fn format_value(value: &Shared<ValueNode>, tolerances: Tolerances) -> Formatted {
    let guard = value.lock().unwrap();
    if guard.has_value() {
        guard.format(tolerances)
    } else {
        (String::new(), None)
    }
}

fn format_optional_value(value: Option<&Shared<ValueNode>>, tolerances: Tolerances) -> Formatted {
    value.map_or_else(
        || (String::new(), None),
        |value| format_value(value, tolerances),
    )
}

fn format_padding(padding: Option<&Shared<PaddingNode>>, tolerances: Tolerances) -> Formatted {
    padding.map_or_else(
        || (String::new(), None),
        |padding| padding.lock().unwrap().format(tolerances),
    )
}

/// The comments a value writes. An unset value writes none, so none are listed.
fn value_comments(value: &Shared<ValueNode>) -> Vec<Shared<CommentNode>> {
    let guard = value.lock().unwrap();
    if guard.has_value() {
        guard.comments()
    } else {
        Vec::new()
    }
}

fn optional_value_comments(value: Option<&Shared<ValueNode>>) -> Vec<Shared<CommentNode>> {
    value.map_or_else(Vec::new, value_comments)
}

/// Whether two values match for a repeat: the same type, and equal numbers within the
/// tolerances, or equal text.
fn repeat_matches(edge: &ValueType, node: &ValueType, tolerances: Tolerances) -> bool {
    if !edge.has_value() || !node.has_value() || type_class(edge) != type_class(node) {
        return false;
    }
    match (number(edge), number(node)) {
        (Some(a), Some(b)) => is_close(a, b, tolerances.rel_tol, tolerances.abs_tol),
        _ => text(edge).is_some() && text(edge) == text(node),
    }
}

/// A letter node, as written, e.g. `I` or `ILOG`. Letters are never padded.
fn letter_node(text: &str) -> Shared<ValueNode> {
    share(
        ValueNode::from_value(ValueType::Str(Some(text.to_string())), true)
            .expect("a string is always a valid value"),
    )
}

/// A count node holding `value`, or unset when `value` has no number.
fn count_node(value: ValueType) -> Shared<ValueNode> {
    share(ValueNode::from_value(value, true).expect("a whole or float count is always valid"))
}

/// The count of a parsed shortcut, if it was written.
fn int_count(count: &Shared<ValueNode>) -> Option<usize> {
    count
        .lock()
        .unwrap()
        .get_value_as_i64()
        .and_then(|value| usize::try_from(value).ok())
}

/// The count to write for `derived`.
///
/// A count that was left out stays left out while it is 1, when `omit_one` is set. A
/// count that is still the parsed value is written as it was, so its token is kept.
fn format_count(
    count: &Shared<ValueNode>,
    derived: f64,
    kind: NumberKind,
    omit_one: bool,
    tolerances: Tolerances,
) -> Formatted {
    let guard = count.lock().unwrap();
    if omit_one && derived == 1.0 && !guard.has_value() {
        return (String::new(), None);
    }
    if guard.has_value() && number(&guard.value_type()) == Some(derived) {
        return guard.format(tolerances);
    }
    let fresh = match kind {
        NumberKind::Int => ValueType::Int(Some(derived as i64)),
        NumberKind::Float => ValueType::Float(Some(derived)),
    };
    match ValueNode::from_value(fresh, true) {
        Ok(value) => value.format(tolerances),
        Err(_) => (derived.to_string(), None),
    }
}

impl ShortcutNode {
    /// A shortcut with no tokens and no values yet: an orphan jump, or one made from a
    /// kind alone.
    pub fn from_kind(kind: ShortcutKind, data_type: NumberKind) -> Self {
        let (count, letter) = match kind {
            ShortcutKind::Repeat => (ValueType::Int(None), "R"),
            ShortcutKind::Multiply => (ValueType::Float(None), "M"),
            ShortcutKind::Jump => (ValueType::Int(None), "J"),
            ShortcutKind::Interpolate => (ValueType::Int(None), "I"),
            ShortcutKind::LogInterpolate => (ValueType::Int(None), "ILOG"),
        };
        Self {
            _kind: kind,
            _data_type: data_type,
            _parsed: false,
            _count: count_node(count),
            _letter: letter_node(letter),
            _letter_padding: share(PaddingNode::new(" ")),
            _expansion: VecDeque::new(),
            _owns_start: false,
            _range: None,
            _full: false,
            _end_pad: Some(share(PaddingNode::new(" "))),
        }
    }

    /// A shortcut as it was written.
    ///
    /// `count` is the number in the token, if there was one, and `letter` the letters
    /// after it. `previous` is the value before the token. A repeat, multiply and
    /// interpolate absorb it. `end` is the value after an interpolate's token, and it is
    /// absorbed too. `letter_padding` is the padding between the letter and `end`.
    #[allow(clippy::too_many_arguments)]
    pub fn from_parse(
        kind: ShortcutKind,
        count: Option<Shared<ValueNode>>,
        letter: Shared<ValueNode>,
        previous: Option<Shared<ValueNode>>,
        end: Option<Shared<ValueNode>>,
        letter_padding: Option<Shared<PaddingNode>>,
        end_pad: Option<Shared<PaddingNode>>,
        data_type: NumberKind,
    ) -> Result<Self, ShortcutError> {
        let mut short = Self::from_kind(kind, data_type);
        short._parsed = true;
        short._letter = letter;
        if let Some(count) = count {
            short._count = count;
        }
        if let Some(padding) = letter_padding {
            short._letter_padding = padding;
        }
        short._end_pad = end_pad;
        match kind {
            ShortcutKind::Jump => {
                let count = int_count(&short._count).unwrap_or(1);
                for _ in 0..count {
                    let jump = ValueNode::blank(ValueType::Float(None), false);
                    short._expansion.push_back(share(jump));
                }
            }
            ShortcutKind::Repeat => {
                let previous = Self::previous_value(kind, previous)?;
                let count = int_count(&short._count).unwrap_or(1);
                let base = previous.lock().unwrap().unpadded_copy()?;
                short._expansion.push_back(Arc::clone(&previous));
                for _ in 0..count {
                    short._expansion.push_back(share(base.unpadded_copy()?));
                }
            }
            ShortcutKind::Multiply => {
                let previous = Self::previous_value(kind, previous)?;
                let factor = number(&short._count.lock().unwrap().value_type())
                    .ok_or_else(|| ShortcutError::BadNumber("a multiply needs a factor".into()))?;
                let base = number_of(&previous).ok_or(ShortcutError::AfterJump(kind))?;
                if base == 0.0 {
                    return Err(ShortcutError::ZeroBase);
                }
                short._expansion.push_back(Arc::clone(&previous));
                let product = make_number(base * factor, data_type)?;
                short._expansion.push_back(share(product));
            }
            ShortcutKind::Interpolate | ShortcutKind::LogInterpolate => {
                let previous = Self::previous_value(kind, previous)?;
                let end = end.ok_or(ShortcutError::UnsetEnd)?;
                let mut begin = number_of(&previous).ok_or(ShortcutError::AfterJump(kind))?;
                let mut end_number = number_of(&end).ok_or(ShortcutError::UnsetEnd)?;
                let is_log = kind == ShortcutKind::LogInterpolate;
                if is_log {
                    if begin <= 0.0 || end_number <= 0.0 {
                        return Err(ShortcutError::NonPositiveLog);
                    }
                    begin = begin.log10();
                    end_number = end_number.log10();
                }
                let count = int_count(&short._count).unwrap_or(1);
                let spacing = (end_number - begin) / (count as f64 + 1.0);
                short._range = Some(InterpolateRange {
                    begin,
                    end: end_number,
                    spacing,
                });
                short._owns_start = true;
                short._expansion.push_back(Arc::clone(&previous));
                for i in 0..count {
                    let mut new_val = begin + spacing * (i as f64 + 1.0);
                    if is_log {
                        new_val = 10f64.powf(new_val);
                    }
                    short
                        ._expansion
                        .push_back(share(make_number(new_val, data_type)?));
                }
                short._expansion.push_back(end);
            }
        }
        Ok(short)
    }

    /// The previous value a shortcut needs, or an error if there isn't one with a value.
    fn previous_value(
        kind: ShortcutKind,
        previous: Option<Shared<ValueNode>>,
    ) -> Result<Shared<ValueNode>, ShortcutError> {
        match previous {
            Some(previous) if previous.lock().unwrap().has_value() => Ok(previous),
            _ => Err(ShortcutError::AfterJump(kind)),
        }
    }

    pub fn kind(&self) -> ShortcutKind {
        self._kind
    }

    /// The letter as written, e.g. `I` in `3I`.
    pub fn letter(&self) -> Shared<ValueNode> {
        Arc::clone(&self._letter)
    }

    /// The values this shortcut stands for, in order.
    pub fn expansion(&self) -> Vec<Shared<ValueNode>> {
        self._expansion.iter().cloned().collect()
    }

    /// The range of an interpolate, if this is one that was parsed.
    pub fn range(&self) -> Option<InterpolateRange> {
        self._range
    }

    pub fn owns_start(&self) -> bool {
        self._owns_start
    }

    pub fn end_padding(&self) -> Option<Shared<PaddingNode>> {
        self._end_pad.clone()
    }

    pub fn set_end_padding(&mut self, padding: Option<Shared<PaddingNode>>) {
        self._end_pad = padding;
    }

    /// A jump that was never written, which a list drops when it ends on one.
    pub fn is_bare_jump(&self) -> bool {
        self._kind == ShortcutKind::Jump && !self._parsed
    }

    /// The number of the last value, used when a shortcut follows another.
    pub fn last_number(&self) -> Option<f64> {
        self._expansion.back().and_then(number_of)
    }

    /// Takes `node` into the expansion, if it fits, at the front or the back. `value` is
    /// `node`'s value, passed in so the caller holds no lock on `node` here.
    ///
    /// `last_edge` is whether the neighbour before this value was another shortcut's.
    pub fn consume(
        &mut self,
        node: &Shared<ValueNode>,
        value: &ValueType,
        direction: i8,
        last_edge: bool,
        tolerances: Tolerances,
    ) -> bool {
        let accepts = match self._kind {
            // a jump takes a value with no value, and nothing else
            ShortcutKind::Jump => !value.has_value(),
            _ if !value.has_value() => false,
            ShortcutKind::Repeat => self.repeat_accepts(value, direction, tolerances),
            ShortcutKind::Multiply => self.multiply_accepts(value, last_edge),
            ShortcutKind::Interpolate | ShortcutKind::LogInterpolate => {
                self.interpolate_accepts(value, direction, tolerances)
            }
        };
        if accepts {
            if direction == 1 {
                self._expansion.push_back(Arc::clone(node));
            } else {
                self._expansion.push_front(Arc::clone(node));
            }
        }
        accepts
    }

    /// The value at the edge the direction faces, copied out so no lock is held.
    fn edge_value(&self, direction: i8) -> Option<ValueType> {
        let edge = if direction == 1 {
            self._expansion.back()
        } else {
            self._expansion.front()
        }?;
        Some(edge.lock().unwrap().value_type())
    }

    fn repeat_accepts(&self, value: &ValueType, direction: i8, tolerances: Tolerances) -> bool {
        if self._expansion.is_empty() {
            return true;
        }
        match self.edge_value(direction) {
            Some(edge) => repeat_matches(&edge, value, tolerances),
            None => false,
        }
    }

    fn multiply_accepts(&mut self, value: &ValueType, last_edge: bool) -> bool {
        if self._expansion.is_empty() {
            // a zero can't be the base: the factor would divide by it
            if number(value) == Some(0.0) {
                return false;
            }
            self._full = last_edge;
            return true;
        }
        self._expansion.len() == 1 && !self._full
    }

    fn interpolate_accepts(
        &self,
        value: &ValueType,
        direction: i8,
        tolerances: Tolerances,
    ) -> bool {
        let Some(node_number) = number(value) else {
            return false;
        };
        let Some(range) = self._range else {
            return false;
        };
        let is_log = self._kind == ShortcutKind::LogInterpolate;
        let predicted = if self._expansion.is_empty() {
            let begin_or_end = if direction == 1 {
                range.begin
            } else {
                range.end
            };
            if is_log {
                10f64.powf(begin_or_end)
            } else {
                begin_or_end
            }
        } else {
            let Some(edge) = self.edge_value(direction).as_ref().and_then(number) else {
                return false;
            };
            let step = f64::from(direction) * range.spacing;
            if is_log {
                10f64.powf(edge.log10() + step)
            } else {
                edge + step
            }
        };
        is_close(
            predicted,
            node_number,
            tolerances.rel_tol,
            tolerances.abs_tol,
        )
    }

    /// Writes the shortcut as it should be written after `leading`, the number of the
    /// value before it when that was another shortcut.
    pub fn format(&self, leading: Option<f64>, tolerances: Tolerances) -> Formatted {
        let body = match self._kind {
            ShortcutKind::Jump => self.format_jump(tolerances),
            ShortcutKind::Repeat => self.format_repeat(leading, tolerances),
            ShortcutKind::Multiply => self.format_multiply(leading, tolerances),
            ShortcutKind::Interpolate | ShortcutKind::LogInterpolate => {
                self.format_interpolate(leading, tolerances)
            }
        };
        join([body, format_padding(self._end_pad.as_ref(), tolerances)])
    }

    fn format_jump(&self, tolerances: Tolerances) -> Formatted {
        let count = self._expansion.len();
        if count == 0 {
            return (String::new(), None);
        }
        join([
            format_count(
                &self._count,
                count as f64,
                NumberKind::Int,
                true,
                tolerances,
            ),
            format_value(&self._letter, tolerances),
        ])
    }

    fn format_repeat(&self, leading: Option<f64>, tolerances: Tolerances) -> Formatted {
        let Some(front) = self._expansion.front() else {
            return (String::new(), None);
        };
        let leading_matches = match (leading, number_of(front)) {
            (Some(leading), Some(front)) => {
                is_close(front, leading, tolerances.rel_tol, tolerances.abs_tol)
            }
            _ => false,
        };
        let (first, extra) = if leading_matches {
            ((String::new(), None), 0)
        } else {
            (format_value(front, tolerances), 1)
        };
        let count = self._expansion.len().saturating_sub(extra);
        join([
            first,
            format_count(
                &self._count,
                count as f64,
                NumberKind::Int,
                true,
                tolerances,
            ),
            format_value(&self._letter, tolerances),
        ])
    }

    fn format_multiply(&self, leading: Option<f64>, tolerances: Tolerances) -> Formatted {
        let (Some(front), Some(back)) = (self._expansion.front(), self._expansion.back()) else {
            return (String::new(), None);
        };
        // a zero leading value can't be the base, so the front is used instead
        let leading_base = leading.filter(|base| *base != 0.0 && self._expansion.len() == 1);
        let (first, base) = match leading_base {
            Some(base) => ((String::new(), None), Some(base)),
            None => (format_value(front, tolerances), number_of(front)),
        };
        let (Some(base), Some(product)) = (base, number_of(back)) else {
            return (String::new(), None);
        };
        let factor = product / base;
        join([
            first,
            format_count(&self._count, factor, NumberKind::Float, false, tolerances),
            format_value(&self._letter, tolerances),
        ])
    }

    fn format_interpolate(&self, leading: Option<f64>, tolerances: Tolerances) -> Formatted {
        let (Some(front), Some(back)) = (self._expansion.front(), self._expansion.back()) else {
            return (String::new(), None);
        };
        let is_log = self._kind == ShortcutKind::LogInterpolate;
        let leading_matches = match (self._range, leading) {
            (Some(range), Some(leading)) => {
                let begin = if is_log {
                    10f64.powf(range.begin)
                } else {
                    range.begin
                };
                is_close(begin, leading, tolerances.rel_tol, tolerances.abs_tol)
            }
            _ => false,
        };
        let (start, extra) = if !self._owns_start && leading_matches {
            ((String::new(), None), 1)
        } else {
            (format_value(front, tolerances), 2)
        };
        let count = self._expansion.len().saturating_sub(extra);
        join([
            start,
            format_count(
                &self._count,
                count as f64,
                NumberKind::Int,
                true,
                tolerances,
            ),
            format_value(&self._letter, tolerances),
            format_padding(Some(&self._letter_padding), tolerances),
            format_value(back, tolerances),
        ])
    }

    pub fn comments(&self) -> Vec<Shared<CommentNode>> {
        let mut out = value_comments(&self._count);
        out.extend(value_comments(&self._letter));
        for value in &self._expansion {
            out.extend(value_comments(value));
        }
        out.extend(self._letter_padding.lock().unwrap().comments());
        if let Some(padding) = &self._end_pad {
            out.extend(padding.lock().unwrap().comments());
        }
        out
    }
}

/// What an update needs to know about each new value: whether a shortcut claims it.
#[derive(Clone)]
enum Claim {
    Value,
    Shortcut(Shared<ShortcutNode>),
}

/// The state of one update: the new values, their claims, and the expansion walk.
struct Update<'a> {
    values: &'a [Shared<ValueNode>],
    claims: Vec<Claim>,
    tolerances: Tolerances,
}

impl Update<'_> {
    fn snapshot(&self, i: usize) -> ValueType {
        self.values[i].lock().unwrap().value_type()
    }

    /// Whether the shortcut takes value `i`, looking forward from the shortcut.
    fn try_expansion(
        &mut self,
        shortcut: &Shared<ShortcutNode>,
        i: usize,
        last_end: usize,
    ) -> bool {
        let last_edge = i == last_end + 1 && last_end != 0;
        let value = self.snapshot(i);
        let status = shortcut.lock().unwrap().consume(
            &self.values[i],
            &value,
            1,
            last_edge,
            self.tolerances,
        );
        self.claims[i] = if status {
            Claim::Shortcut(Arc::clone(shortcut))
        } else {
            Claim::Value
        };
        status
    }

    /// Takes the values before `i` that the shortcut will have, walking back from `i`.
    /// Index 0 is included when nothing claimed before `i`.
    fn try_reverse_expansion(
        &mut self,
        shortcut: &Shared<ShortcutNode>,
        i: usize,
        last_end: usize,
    ) {
        let lowest = if last_end == 0 { 0 } else { last_end + 1 };
        for j in (lowest..i).rev() {
            let value = self.snapshot(j);
            let status = shortcut.lock().unwrap().consume(
                &self.values[j],
                &value,
                -1,
                false,
                self.tolerances,
            );
            if status {
                self.claims[j] = Claim::Shortcut(Arc::clone(shortcut));
            } else {
                self.claims[j] = Claim::Value;
                return;
            }
        }
    }

    /// Starts a jump for an unset value no shortcut has claimed.
    fn check_for_orphan_jump(&mut self, i: usize, shortcut: &mut Option<Shared<ShortcutNode>>) {
        if shortcut.is_some() || self.snapshot(i).has_value() {
            return;
        }
        let orphan = share(ShortcutNode::from_kind(
            ShortcutKind::Jump,
            NumberKind::Float,
        ));
        *shortcut = Some(Arc::clone(&orphan));
        let value = self.snapshot(i);
        if orphan
            .lock()
            .unwrap()
            .consume(&self.values[i], &value, 1, false, self.tolerances)
        {
            self.claims[i] = Claim::Shortcut(orphan);
        }
    }

    /// Lets each shortcut take its neighbours, left to right.
    fn expand(&mut self) {
        let mut shortcut: Option<Shared<ShortcutNode>> = None;
        let mut last_end = 0;
        for i in 0..self.claims.len() {
            match self.claims[i].clone() {
                Claim::Shortcut(found) => {
                    if shortcut.is_some() {
                        last_end = i - 1;
                    }
                    shortcut = Some(Arc::clone(&found));
                    if self.try_expansion(&found, i, last_end) {
                        self.try_reverse_expansion(&found, i, last_end);
                    } else {
                        shortcut = None;
                    }
                }
                Claim::Value => match shortcut.clone() {
                    Some(current) => {
                        if !self.try_expansion(&current, i, last_end) {
                            last_end = i - 1;
                            shortcut = None;
                            self.check_for_orphan_jump(i, &mut shortcut);
                        }
                    }
                    None => self.check_for_orphan_jump(i, &mut shortcut),
                },
            }
        }
    }
}

impl ListNode {
    pub fn new(padding: Option<Shared<PaddingNode>>) -> Self {
        Self {
            _items: Vec::new(),
            _padding: padding,
        }
    }

    pub fn is_empty(&self) -> bool {
        self._items.is_empty()
    }

    pub fn get(&self, index: usize) -> Option<&ListItem> {
        self._items.get(index)
    }

    pub fn iter(&self) -> impl Iterator<Item = &ListItem> {
        self._items.iter()
    }

    pub fn push(&mut self, item: ListItem) {
        self._items.push(item);
    }

    /// # Panics
    ///
    /// If `index` is greater than the length.
    pub fn insert(&mut self, index: usize, item: ListItem) {
        self._items.insert(index, item);
    }

    /// # Panics
    ///
    /// If `index` is out of bounds.
    pub fn remove(&mut self, index: usize) -> ListItem {
        self._items.remove(index)
    }

    /// Replaces the item at `index`, returning the old one.
    ///
    /// # Panics
    ///
    /// If `index` is out of bounds.
    pub fn replace(&mut self, index: usize, item: ListItem) -> ListItem {
        std::mem::replace(&mut self._items[index], item)
    }

    /// The whitespace after the last item.
    pub fn padding(&self) -> Option<Shared<PaddingNode>> {
        self._padding.clone()
    }

    pub fn set_padding(&mut self, padding: Option<Shared<PaddingNode>>) {
        self._padding = padding;
    }

    /// Every value in this list, in written order. Values inside shortcuts and groups
    /// are included, and so are lattice cells. Lattice indices are not.
    pub fn all_values(&self) -> Vec<Shared<ValueNode>> {
        let mut out = Vec::new();
        for item in &self._items {
            match item {
                ListItem::Value(value) => out.push(Arc::clone(value)),
                ListItem::Shortcut(shortcut) => out.extend(shortcut.lock().unwrap().expansion()),
                ListItem::Group(group) => out.extend(group.lock().unwrap().all_values()),
                ListItem::Lattice(lattice) => {
                    out.extend(lattice.lock().unwrap().cell().value());
                }
            }
        }
        out
    }

    /// Every comment in this list, in written order, including the trailing padding's.
    pub fn comments(&self) -> Vec<Shared<CommentNode>> {
        let mut out: Vec<Shared<CommentNode>> =
            self._items.iter().flat_map(ListItem::comments).collect();
        if let Some(padding) = &self._padding {
            out.extend(padding.lock().unwrap().comments());
        }
        out
    }

    /// Replaces the items with the new values, keeping any shortcut that still fits.
    ///
    /// Each existing shortcut that held one of `new_values` is first re-bound to it. Then
    /// shortcuts take their neighbours, and any unset value no shortcut takes becomes a
    /// jump. A trailing jump is dropped, unless `explicit_jumps` is set.
    pub fn update_with_new_values(
        &mut self,
        new_values: &[Shared<ValueNode>],
        explicit_jumps: bool,
    ) {
        if new_values.is_empty() {
            self._items.clear();
            return;
        }
        let mut update = Update {
            values: new_values,
            claims: vec![Claim::Value; new_values.len()],
            tolerances: Tolerances::default(),
        };
        // bind: a shortcut that held one of the new values gives up its expansion, to
        // be rebuilt from the values
        for item in &self._items {
            if let ListItem::Shortcut(shortcut) = item {
                let mut guard = shortcut.lock().unwrap();
                let found = guard
                    ._expansion
                    .iter()
                    .find_map(|node| new_values.iter().position(|value| Arc::ptr_eq(value, node)));
                if let Some(j) = found {
                    update.claims[j] = Claim::Shortcut(Arc::clone(shortcut));
                    guard._expansion.clear();
                }
            }
        }
        update.expand();
        let mut items = Vec::new();
        let mut last_shortcut: Option<Shared<ShortcutNode>> = None;
        for (i, claim) in update.claims.into_iter().enumerate() {
            match claim {
                Claim::Value => items.push(ListItem::Value(Arc::clone(&new_values[i]))),
                Claim::Shortcut(shortcut) => {
                    let repeated = last_shortcut
                        .as_ref()
                        .is_some_and(|last| Arc::ptr_eq(last, &shortcut));
                    if !repeated {
                        items.push(ListItem::Shortcut(Arc::clone(&shortcut)));
                        last_shortcut = Some(shortcut);
                    }
                }
            }
        }
        let ends_on_bare_jump = matches!(
            items.last(),
            Some(ListItem::Shortcut(shortcut)) if shortcut.lock().unwrap().is_bare_jump()
        );
        if ends_on_bare_jump && !explicit_jumps {
            items.pop();
        }
        self._items = items;
    }
}

impl Node for ListNode {
    fn format(&self, tolerances: Tolerances) -> Formatted {
        let mut parts = Vec::new();
        let last_index = self._items.len().saturating_sub(1);
        let mut previous: Option<&ListItem> = None;
        for (i, item) in self._items.iter().enumerate() {
            let is_last = i == last_index;
            let part = match item {
                ListItem::Value(value) => {
                    let value = value.lock().unwrap();
                    if !value.has_value() {
                        (String::new(), None)
                    } else {
                        let (mut text, warnings) = value.format(tolerances);
                        if !is_last && value.needs_separator() {
                            text.push(' ');
                        }
                        (text, warnings)
                    }
                }
                ListItem::Shortcut(shortcut) => {
                    // the value before a shortcut is read first, so no two locks are held
                    let leading = match previous {
                        Some(ListItem::Shortcut(before)) => before.lock().unwrap().last_number(),
                        _ => None,
                    };
                    let shortcut = shortcut.lock().unwrap();
                    let (mut text, warnings) = shortcut.format(leading, tolerances);
                    if !is_last && !text.is_empty() && !text.ends_with(char::is_whitespace) {
                        text.push(' ');
                    }
                    (text, warnings)
                }
                ListItem::Group(group) => group.lock().unwrap().format(tolerances),
                ListItem::Lattice(lattice) => lattice.lock().unwrap().format(tolerances),
            };
            parts.push(part);
            previous = Some(item);
        }
        parts.push(format_padding(self._padding.as_ref(), tolerances));
        join(parts)
    }
}

impl ListItem {
    pub fn as_value(&self) -> Option<&Shared<ValueNode>> {
        match self {
            ListItem::Value(value) => Some(value),
            _ => None,
        }
    }

    pub fn as_shortcut(&self) -> Option<&Shared<ShortcutNode>> {
        match self {
            ListItem::Shortcut(shortcut) => Some(shortcut),
            _ => None,
        }
    }

    pub fn as_group(&self) -> Option<&Shared<GroupNode>> {
        match self {
            ListItem::Group(group) => Some(group),
            _ => None,
        }
    }

    pub fn as_lattice(&self) -> Option<&Shared<LatticeNode>> {
        match self {
            ListItem::Lattice(lattice) => Some(lattice),
            _ => None,
        }
    }

    fn comments(&self) -> Vec<Shared<CommentNode>> {
        match self {
            ListItem::Value(value) => value_comments(value),
            ListItem::Shortcut(shortcut) => shortcut.lock().unwrap().comments(),
            ListItem::Group(group) => group.lock().unwrap().comments(),
            ListItem::Lattice(lattice) => lattice.lock().unwrap().comments(),
        }
    }
}

impl Node for ListItem {
    /// Formats the item on its own. A list formats its shortcuts with their leading
    /// value, so use `ListNode::format` for a whole list.
    fn format(&self, tolerances: Tolerances) -> Formatted {
        match self {
            ListItem::Value(value) => format_value(value, tolerances),
            ListItem::Shortcut(shortcut) => shortcut.lock().unwrap().format(None, tolerances),
            ListItem::Group(group) => group.lock().unwrap().format(tolerances),
            ListItem::Lattice(lattice) => lattice.lock().unwrap().format(tolerances),
        }
    }
}

impl GroupNode {
    pub fn new_union(
        open: Shared<ValueNode>,
        body: Shared<ListNode>,
        close: Shared<ValueNode>,
    ) -> Self {
        Self {
            _open: open,
            _body: GroupBody::Union(body),
            _close: close,
        }
    }

    pub fn new_path(
        open: Shared<ValueNode>,
        levels: Vec<PathLevel>,
        close: Shared<ValueNode>,
    ) -> Self {
        Self {
            _open: open,
            _body: GroupBody::Path { levels },
            _close: close,
        }
    }

    pub fn open(&self) -> Shared<ValueNode> {
        self._open.clone()
    }

    pub fn close(&self) -> Shared<ValueNode> {
        self._close.clone()
    }

    pub fn body(&self) -> &GroupBody {
        &self._body
    }

    /// Always `true`: a group exists only when it was written with parentheses.
    pub fn is_grouped(&self) -> bool {
        true
    }

    /// Every value in this group, including nested groups, in written order.
    pub fn all_values(&self) -> Vec<Shared<ValueNode>> {
        self._body.all_values()
    }

    pub fn comments(&self) -> Vec<Shared<CommentNode>> {
        let mut out = value_comments(&self._open);
        out.extend(self._body.comments());
        out.extend(value_comments(&self._close));
        out
    }
}

impl Node for GroupNode {
    fn format(&self, tolerances: Tolerances) -> Formatted {
        join([
            format_value(&self._open, tolerances),
            self._body.format(tolerances),
            format_value(&self._close, tolerances),
        ])
    }
}

impl GroupBody {
    pub fn is_union(&self) -> bool {
        matches!(self, GroupBody::Union(_))
    }

    pub fn is_path(&self) -> bool {
        matches!(self, GroupBody::Path { .. })
    }

    pub fn union(&self) -> Option<&Shared<ListNode>> {
        match self {
            GroupBody::Union(list) => Some(list),
            GroupBody::Path { .. } => None,
        }
    }

    pub fn path(&self) -> Option<&[PathLevel]> {
        match self {
            GroupBody::Union(_) => None,
            GroupBody::Path { levels } => Some(levels),
        }
    }

    fn all_values(&self) -> Vec<Shared<ValueNode>> {
        match self {
            GroupBody::Union(list) => list.lock().unwrap().all_values(),
            GroupBody::Path { levels } => levels.iter().flat_map(PathLevel::all_values).collect(),
        }
    }

    fn comments(&self) -> Vec<Shared<CommentNode>> {
        match self {
            GroupBody::Union(list) => list.lock().unwrap().comments(),
            GroupBody::Path { levels } => levels.iter().flat_map(PathLevel::comments).collect(),
        }
    }
}

impl Node for GroupBody {
    fn format(&self, tolerances: Tolerances) -> Formatted {
        match self {
            GroupBody::Union(list) => list.lock().unwrap().format(tolerances),
            GroupBody::Path { levels } => join(levels.iter().map(|level| level.format(tolerances))),
        }
    }
}

impl PathLevel {
    pub fn new(list: Shared<ListNode>, sep: Option<Shared<ValueNode>>) -> Self {
        Self {
            _list: list,
            _sep: sep,
        }
    }

    pub fn list(&self) -> &Shared<ListNode> {
        &self._list
    }

    /// The `<` after this level. `None` on the last level.
    pub fn sep(&self) -> Option<&Shared<ValueNode>> {
        self._sep.as_ref()
    }

    fn all_values(&self) -> Vec<Shared<ValueNode>> {
        self._list.lock().unwrap().all_values()
    }

    fn comments(&self) -> Vec<Shared<CommentNode>> {
        let mut out = self._list.lock().unwrap().comments();
        out.extend(optional_value_comments(self._sep.as_ref()));
        out
    }
}

impl Node for PathLevel {
    fn format(&self, tolerances: Tolerances) -> Formatted {
        join([
            self._list.lock().unwrap().format(tolerances),
            format_optional_value(self._sep.as_ref(), tolerances),
        ])
    }
}

impl LatticeNode {
    pub fn new(
        cell: LatticeCell,
        open: Shared<ValueNode>,
        elements: Vec<LatticeElement>,
        close: Shared<ValueNode>,
    ) -> Self {
        Self {
            _cell: cell,
            _open: open,
            _elements: elements,
            _close: close,
        }
    }

    pub fn cell(&self) -> &LatticeCell {
        &self._cell
    }

    pub fn elements(&self) -> &[LatticeElement] {
        &self._elements
    }

    pub fn open(&self) -> Shared<ValueNode> {
        self._open.clone()
    }

    pub fn close(&self) -> Shared<ValueNode> {
        self._close.clone()
    }

    pub fn comments(&self) -> Vec<Shared<CommentNode>> {
        let mut out = self._cell.comments();
        out.extend(value_comments(&self._open));
        for element in &self._elements {
            out.extend(element.comments());
        }
        out.extend(value_comments(&self._close));
        out
    }
}

impl Node for LatticeNode {
    fn format(&self, tolerances: Tolerances) -> Formatted {
        let elements = self
            ._elements
            .iter()
            .map(|element| element.format(tolerances));
        join(
            [
                self._cell.format(tolerances),
                format_value(&self._open, tolerances),
            ]
            .into_iter()
            .chain(elements)
            .chain([format_value(&self._close, tolerances)]),
        )
    }
}

impl LatticeCell {
    /// The cell's value, if it is a value. A shortcut's expansion isn't looked into.
    pub fn value(&self) -> Option<Shared<ValueNode>> {
        match self {
            LatticeCell::Value(value) => Some(Arc::clone(value)),
            LatticeCell::Shortcut(_) => None,
        }
    }

    fn comments(&self) -> Vec<Shared<CommentNode>> {
        match self {
            LatticeCell::Value(value) => value_comments(value),
            LatticeCell::Shortcut(_) => {
                unimplemented!("a shortcut as a lattice cell isn't ported yet")
            }
        }
    }
}

impl Node for LatticeCell {
    fn format(&self, tolerances: Tolerances) -> Formatted {
        match self {
            LatticeCell::Value(value) => format_value(value, tolerances),
            LatticeCell::Shortcut(_) => {
                unimplemented!("a shortcut as a lattice cell isn't ported yet")
            }
        }
    }
}

impl LatticeElement {
    pub fn new(indices: Vec<LatticeIndex>, comma: Option<Shared<ValueNode>>) -> Self {
        Self {
            _indices: indices,
            _comma: comma,
        }
    }

    pub fn indices(&self) -> &[LatticeIndex] {
        &self._indices
    }

    /// The comma after this element. `None` on the last element.
    pub fn comma(&self) -> Option<&Shared<ValueNode>> {
        self._comma.as_ref()
    }

    fn comments(&self) -> Vec<Shared<CommentNode>> {
        let mut out: Vec<Shared<CommentNode>> = self
            ._indices
            .iter()
            .flat_map(LatticeIndex::comments)
            .collect();
        out.extend(optional_value_comments(self._comma.as_ref()));
        out
    }
}

impl Node for LatticeElement {
    fn format(&self, tolerances: Tolerances) -> Formatted {
        let indices = self._indices.iter().map(|index| index.format(tolerances));
        let comma = std::iter::once(format_optional_value(self._comma.as_ref(), tolerances));
        join(indices.chain(comma))
    }
}

impl LatticeIndex {
    pub fn single(value: Shared<ValueNode>) -> Self {
        LatticeIndex::Single(value)
    }

    pub fn range(start: Shared<ValueNode>, sep: Shared<ValueNode>, end: Shared<ValueNode>) -> Self {
        LatticeIndex::Range {
            _start: start,
            _sep: sep,
            _end: end,
        }
    }

    /// The values this index holds: one for a single index, and the start and end of a range.
    pub fn values(&self) -> Vec<Shared<ValueNode>> {
        match self {
            LatticeIndex::Single(value) => vec![Arc::clone(value)],
            LatticeIndex::Range { _start, _end, .. } => {
                vec![Arc::clone(_start), Arc::clone(_end)]
            }
        }
    }

    fn comments(&self) -> Vec<Shared<CommentNode>> {
        match self {
            LatticeIndex::Single(value) => value_comments(value),
            LatticeIndex::Range {
                _start, _sep, _end, ..
            } => {
                let mut out = value_comments(_start);
                out.extend(value_comments(_sep));
                out.extend(value_comments(_end));
                out
            }
        }
    }
}

impl Node for LatticeIndex {
    fn format(&self, tolerances: Tolerances) -> Formatted {
        match self {
            LatticeIndex::Single(value) => format_value(value, tolerances),
            LatticeIndex::Range {
                _start, _sep, _end, ..
            } => join([
                format_value(_start, tolerances),
                format_value(_sep, tolerances),
                format_value(_end, tolerances),
            ]),
        }
    }
}

#[cfg(test)]
mod test {
    use super::*;

    fn num(value: f64) -> Shared<ValueNode> {
        share(ValueNode::from_value(ValueType::Float(Some(value)), false).unwrap())
    }

    fn unset() -> Shared<ValueNode> {
        share(ValueNode::blank(ValueType::Float(None), false))
    }

    fn letter(text: &str) -> Shared<ValueNode> {
        letter_node(text)
    }

    fn count(value: i64) -> Option<Shared<ValueNode>> {
        Some(share(
            ValueNode::from_value(ValueType::Int(Some(value)), true).unwrap(),
        ))
    }

    fn tolerances() -> Tolerances {
        Tolerances::default()
    }

    fn repeat(count_value: Option<i64>, letter_text: &str, previous: f64) -> ShortcutNode {
        ShortcutNode::from_parse(
            ShortcutKind::Repeat,
            count_value.and_then(|value| count(value)),
            letter(letter_text),
            Some(num(previous)),
            None,
            None,
            None,
            NumberKind::Float,
        )
        .unwrap()
    }

    #[test]
    fn repeat_absorbs_previous_value() {
        let short = repeat(Some(4), "R", 2.0);
        assert_eq!(short.expansion().len(), 5);
        assert_eq!(short.format(None, tolerances()).0, "2 4R");
    }

    #[test]
    fn repeat_keeps_its_written_letter() {
        let short = repeat(Some(2), "r", 2.0);
        assert_eq!(short.format(None, tolerances()).0, "2 2r");
    }

    #[test]
    fn repeat_of_one_omits_the_count_unless_written() {
        let short = repeat(None, "R", 2.0);
        assert_eq!(short.format(None, tolerances()).0, "2 R");
        let short = repeat(Some(1), "R", 2.0);
        assert_eq!(short.format(None, tolerances()).0, "2 1R");
    }

    #[test]
    fn repeat_after_jump_is_an_error() {
        let result = ShortcutNode::from_parse(
            ShortcutKind::Repeat,
            count(2),
            letter("R"),
            Some(unset()),
            None,
            None,
            None,
            NumberKind::Float,
        );
        assert!(matches!(
            result,
            Err(ShortcutError::AfterJump(ShortcutKind::Repeat))
        ));
    }

    #[test]
    fn multiply_by_zero_base_is_not_absorbed() {
        let mut short = ShortcutNode::from_kind(ShortcutKind::Multiply, NumberKind::Float);
        let zero = num(0.0);
        let value = ValueType::Float(Some(0.0));
        assert!(!short.consume(&zero, &value, 1, false, tolerances()));
        let two = num(2.0);
        let value = ValueType::Float(Some(2.0));
        assert!(short.consume(&two, &value, 1, false, tolerances()));
    }

    #[test]
    fn multiply_from_zero_previous_is_an_error() {
        let factor = share(ValueNode::from_value(ValueType::Float(Some(2.0)), true).unwrap());
        let result = ShortcutNode::from_parse(
            ShortcutKind::Multiply,
            Some(factor),
            letter("M"),
            Some(num(0.0)),
            None,
            None,
            None,
            NumberKind::Float,
        );
        assert!(matches!(result, Err(ShortcutError::ZeroBase)));
    }

    #[test]
    fn interpolate_absorbs_both_ends() {
        let short = ShortcutNode::from_parse(
            ShortcutKind::Interpolate,
            count(3),
            letter("I"),
            Some(num(1.0)),
            Some(num(6.0)),
            None,
            None,
            NumberKind::Float,
        )
        .unwrap();
        let values: Vec<f64> = short
            .expansion()
            .iter()
            .map(|value| number_of(value).unwrap())
            .collect();
        assert_eq!(values.len(), 5);
        assert_eq!(values[0], 1.0);
        assert_eq!(values[4], 6.0);
        assert!((values[1] - 2.25).abs() < 1e-12);
    }

    #[test]
    fn interpolate_from_zero_is_a_real_range() {
        // a begin of 0 is a value, not a missing range
        let short = ShortcutNode::from_parse(
            ShortcutKind::Interpolate,
            count(1),
            letter("I"),
            Some(num(0.0)),
            Some(num(4.0)),
            None,
            None,
            NumberKind::Float,
        )
        .unwrap();
        let values: Vec<f64> = short
            .expansion()
            .iter()
            .map(|value| number_of(value).unwrap())
            .collect();
        assert_eq!(values, vec![0.0, 2.0, 4.0]);
        assert!(short.range().is_some());
    }

    #[test]
    fn list_update_rebinds_existing_shortcut() {
        let short = share(repeat(Some(2), "R", 1.0));
        let mut list = ListNode::new(None);
        list.push(ListItem::Shortcut(Arc::clone(&short)));
        let values = short.lock().unwrap().expansion();
        list.update_with_new_values(&values, false);
        assert_eq!(list.iter().count(), 1);
        let rebound = list.get(0).unwrap().as_shortcut().unwrap();
        assert_eq!(rebound.lock().unwrap().expansion().len(), 3);
    }

    #[test]
    fn list_update_makes_orphan_jump() {
        let mut list = ListNode::new(None);
        list.update_with_new_values(&[num(1.0), unset(), num(3.0)], false);
        assert_eq!(list.iter().count(), 3);
        assert!(list.get(1).unwrap().as_shortcut().is_some());
        assert!(list.get(2).unwrap().as_value().is_some());
    }

    #[test]
    fn list_update_drops_trailing_jump_unless_explicit() {
        let mut list = ListNode::new(None);
        list.update_with_new_values(&[num(1.0), unset()], false);
        assert_eq!(list.iter().count(), 1);
        list.update_with_new_values(&[num(1.0), unset()], true);
        assert_eq!(list.iter().count(), 2);
    }

    #[test]
    fn list_format_keeps_never_pad_values_glued() {
        // a never_pad value gets no separator, so it is written right against the next
        let mut list = ListNode::new(None);
        let never_pad = share(ValueNode::from_value(ValueType::Float(Some(1.0)), true).unwrap());
        list.push(ListItem::Value(never_pad));
        list.push(ListItem::Value(num(2.0)));
        assert_eq!(list.format(tolerances()), ("12 ".to_string(), None));
    }
}
