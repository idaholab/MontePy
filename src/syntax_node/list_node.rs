use crate::enums::SurfaceType;
use crate::syntax_node::number_format::is_close;
use crate::syntax_node::output::Output;
use crate::syntax_node::padding_node::{CommentNode, PaddingElement, PaddingNode};
use crate::syntax_node::syntax_node::{
    Formatted, LineExpansion, Node, Shared, Tolerances, collect, share,
};
use crate::syntax_node::value_node::{ValueError, ValueNode, ValueType};

use serde::{Deserialize, Serialize};

use std::collections::HashSet;
use std::collections::VecDeque;
use std::fmt::Write as _;
use std::sync::Arc;
use std::sync::Mutex;

use winnow::stream::Accumulate;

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
    /// A log interpolate needs non-zero end points with the same sign.
    BadLogEnds,
    /// An interpolate between surface numbers needs non-zero ends with the same sign.
    BadIdEnds,
    /// An interpolate needs an end value with a value.
    UnsetEnd,
    /// The factor, count or a generated value couldn't be read or built.
    BadNumber(String),
    Value(ValueError),
}

impl std::fmt::Display for ShortcutError {
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        match self {
            ShortcutError::AfterJump(_) => {
                f.write_str("a shortcut needs a number before it, not a jump or nothing")
            }
            ShortcutError::ZeroBase => f.write_str("a multiply can't follow a zero"),
            ShortcutError::BadIdEnds => f.write_str(
                "an interpolate between surfaces needs non-zero ends with the same sign",
            ),
            ShortcutError::BadLogEnds => {
                f.write_str("a log interpolate needs non-zero end points with the same sign")
            }
            ShortcutError::UnsetEnd => f.write_str("an interpolate needs an end value"),
            ShortcutError::BadNumber(message) => f.write_str(message),
            ShortcutError::Value(error) => write!(f, "{error}"),
        }
    }
}

impl From<ValueError> for ShortcutError {
    fn from(error: ValueError) -> Self {
        ShortcutError::Value(error)
    }
}

/// The end points and step of an interpolate. For a log interpolate, `begin`, `end`
/// and `spacing` are in base-10 logarithms of the magnitudes, and `negative` holds the
/// sign of the values.
#[derive(Clone, Copy, Debug, Serialize, Deserialize)]
pub struct InterpolateRange {
    begin: f64,
    end: f64,
    spacing: f64,
    negative: bool,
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
    kind: ShortcutKind,
    data_type: NumberKind,
    /// Whether it was parsed, rather than made from its kind. Only an orphan jump
    /// (not parsed) is dropped from the end of a list.
    parsed: bool,
    /// The count as written, e.g. `3` in `3I`, or the factor of a multiply. Unset
    /// when left out.
    count: Shared<ValueNode>,
    /// The letter as written, e.g. `I` in `3I`, or `ILOG` in `3ILOG`.
    letter: Shared<ValueNode>,
    /// The padding between the letter and the end value of an interpolate.
    letter_padding: Shared<PaddingNode>,
    expansion: VecDeque<Shared<ValueNode>>,
    /// Whether the expansion starts with the value before the shortcut.
    owns_start: bool,
    /// The range of an interpolate. `None` for other shortcuts, and for an interpolate
    /// made from its kind alone.
    range: Option<InterpolateRange>,
    /// Set by a multiply when it takes its first value. It stops a second value from
    /// being taken, when the first was already taken from a neighbouring shortcut.
    full: bool,
    end_pad: Option<Shared<PaddingNode>>,
}

/// An ordered run of tally items. Structural tokens (parentheses, brackets, `<`,
/// `,`, `:`) and padding are never items; they live in the node that owns them.
#[derive(Clone, Debug, Serialize, Deserialize)]
pub struct ListNode {
    items: Vec<ListItem>,
    /// Whitespace after the last item, kept on the list rather than as an item.
    padding: Option<Shared<PaddingNode>>,
}

/// One entry of a `ListNode`.
#[derive(Clone, Debug, Serialize, Deserialize)]
pub enum ListItem {
    Value(Shared<ValueNode>),
    Shortcut(Shared<ShortcutNode>),
    Group(Shared<GroupNode>),
    Lattice(Shared<LatticeNode>),
}

impl From<ValueNode> for ListItem {
    fn from(node: ValueNode) -> Self {
        ListItem::Value(share(node))
    }
}

impl From<ShortcutNode> for ListItem {
    fn from(node: ShortcutNode) -> Self {
        ListItem::Shortcut(share(node))
    }
}

impl From<GroupNode> for ListItem {
    fn from(node: GroupNode) -> Self {
        ListItem::Group(share(node))
    }
}

impl From<LatticeNode> for ListItem {
    fn from(node: LatticeNode) -> Self {
        ListItem::Lattice(share(node))
    }
}

/// A parenthesized group. Its existence is what makes it grouped (`is_grouped`),
/// so there is no separate flag. Groups can nest in both `F` and `FM` tallies.
#[derive(Clone, Debug, Serialize, Deserialize)]
pub struct GroupNode {
    open: Shared<ValueNode>,
    body: GroupBody,
    close: Shared<ValueNode>,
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
    list: Shared<ListNode>,
    sep: Option<Shared<ValueNode>>,
}

/// A lattice cell and its index brackets, e.g. `c2[i1 . . . i2]`. Only valid on
/// a level after a `<` (manual section 5.9.1.5.2); the parser checks that.
#[derive(Clone, Debug, Serialize, Deserialize)]
pub struct LatticeNode {
    cell: LatticeCell,
    open: Shared<ValueNode>,
    elements: Vec<LatticeElement>,
    close: Shared<ValueNode>,
}

/// One comma-separated element of a lattice bracket, e.g. `i1 i2 i3,`.
#[derive(Clone, Debug, Serialize, Deserialize)]
pub struct LatticeElement {
    indices: Vec<LatticeIndex>,
    /// The comma after this element. `None` on the last element.
    comma: Option<Shared<ValueNode>>,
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
        start: Shared<ValueNode>,
        sep: Shared<ValueNode>,
        end: Shared<ValueNode>,
    },
}

/// The logarithm of the magnitude of `value`, for a log interpolate of the sign
/// `negative` gives. This is NaN, which is close to nothing, for the other sign.
fn signed_log(value: f64, negative: bool) -> f64 {
    if negative { -value } else { value }.log10()
}

/// The inverse of [`signed_log`].
fn signed_exp(log: f64, negative: bool) -> f64 {
    let magnitude = 10f64.powf(log);
    if negative { -magnitude } else { magnitude }
}

/// The number a value holds, if it holds one, with the sign of a negatable value.
fn number(value: &ValueType) -> Option<f64> {
    value
        .signed_int()
        .map(|value| value as f64)
        .or_else(|| value.signed_float())
}

/// The text a value holds, if it is a string.
fn text(value: &ValueType) -> Option<&str> {
    match value {
        ValueType::Str(value) | ValueType::EnumStr(value) => value.as_deref(),
        ValueType::SurfaceType(value) => value.map(SurfaceType::as_str),
        _ => None,
    }
}

/// Which family a value belongs to. Int and float values are different types, so a
/// repeat won't take a float after an int.
fn type_class(value: &ValueType) -> u8 {
    match value {
        ValueType::Int(_) | ValueType::NegatableId(..) => 0,
        ValueType::Float(_) | ValueType::NegatableFloat(..) => 1,
        ValueType::Str(_) | ValueType::EnumStr(_) | ValueType::SurfaceType(_) => 2,
    }
}

fn number_of(value: &Shared<ValueNode>) -> Option<f64> {
    number(&value.lock().unwrap().value_type())
}

/// A value of the given kind, holding `number`.
fn make_number(number: f64, kind: NumberKind) -> Result<ValueNode, ValueError> {
    let value = match kind {
        NumberKind::Int => {
            let whole = number.round();
            let tolerances = Tolerances::default();
            if !is_close(number, whole, tolerances.rel_tol, tolerances.abs_tol) {
                return Err(ValueError::NotAnInteger(number.to_string()));
            }
            ValueType::Int(Some(whole as i64))
        }
        NumberKind::Float => ValueType::Float(Some(number)),
    };
    ValueNode::from_value(value, false)
}

/// The same as [`make_number`], but negatable if `like` is.
fn make_number_like(
    number: f64,
    kind: NumberKind,
    like: &ValueType,
) -> Result<ValueNode, ValueError> {
    let node = make_number(number, kind)?;
    let value = match (like, node.value_type()) {
        (ValueType::NegatableId(..), ValueType::Int(Some(whole))) => {
            ValueType::NegatableId(Some(whole.unsigned_abs()), whole < 0)
        }
        (ValueType::NegatableFloat(..), ValueType::Float(Some(number))) => {
            ValueType::NegatableFloat(Some(number.abs()), number < 0.0)
        }
        _ => return Ok(node),
    };
    ValueNode::from_value(value, false)
}

/// Writes a value. An unset value isn't written, and neither is its padding.
fn write_value(
    value: &Shared<ValueNode>,
    out: &mut Output,
    tolerances: Tolerances,
    expansions: &mut Vec<LineExpansion>,
) {
    let guard = value.lock().unwrap();
    if guard.has_value() {
        guard.format_into(out, tolerances, expansions);
    }
}

/// Writes the value a shortcut starts from, set apart from the count that follows.
fn write_start(
    value: &Shared<ValueNode>,
    out: &mut Output,
    tolerances: Tolerances,
    expansions: &mut Vec<LineExpansion>,
) {
    let start = out.len();
    write_value(value, out, tolerances, expansions);
    if out.len() > start && !out.ends_with(char::is_whitespace) {
        out.insert_space(out.len());
    }
}

fn write_optional_value(
    value: Option<&Shared<ValueNode>>,
    out: &mut Output,
    tolerances: Tolerances,
    expansions: &mut Vec<LineExpansion>,
) {
    if let Some(value) = value {
        write_value(value, out, tolerances, expansions);
    }
}

fn write_padding(padding: Option<&Shared<PaddingNode>>, out: &mut Output) {
    if let Some(padding) = padding {
        padding.lock().unwrap().write_from(0, out);
    }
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
        ValueNode::from_value(ValueType::Str(Some(text.into())), true)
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
fn write_count(
    count: &Shared<ValueNode>,
    derived: f64,
    kind: NumberKind,
    omit_one: bool,
    out: &mut Output,
    tolerances: Tolerances,
    expansions: &mut Vec<LineExpansion>,
) {
    let guard = count.lock().unwrap();
    if omit_one && derived == 1.0 && !guard.has_value() {
        return;
    }
    if guard.has_value() && number(&guard.value_type()) == Some(derived) {
        guard.format_into(out, tolerances, expansions);
        return;
    }
    let fresh = match kind {
        NumberKind::Int => ValueType::Int(Some(derived as i64)),
        NumberKind::Float => ValueType::Float(Some(derived)),
    };
    match ValueNode::from_value(fresh, true) {
        Ok(value) => value.format_into(out, tolerances, expansions),
        Err(_) => write!(out, "{derived}").expect("writing to an Output can't fail"),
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
            kind,
            data_type,
            parsed: false,
            count: count_node(count),
            letter: letter_node(letter),
            letter_padding: share(PaddingNode::new(" ")),
            expansion: VecDeque::new(),
            owns_start: false,
            range: None,
            full: false,
            end_pad: Some(share(PaddingNode::new(" "))),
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
        short.parsed = true;
        short.letter = letter;
        if let Some(count) = count {
            short.count = count;
        }
        if let Some(padding) = letter_padding {
            short.letter_padding = padding;
        }
        short.end_pad = end_pad;
        match kind {
            ShortcutKind::Jump => {
                let count = int_count(&short.count).unwrap_or(1);
                for _ in 0..count {
                    let jump = ValueNode::blank(ValueType::Float(None), false);
                    short.expansion.push_back(share(jump));
                }
            }
            ShortcutKind::Repeat => {
                let previous = Self::previous_value(kind, previous)?;
                let count = int_count(&short.count).unwrap_or(1);
                let base = previous.lock().unwrap().value_type();
                short.expansion.push_back(Arc::clone(&previous));
                for _ in 0..count {
                    // padded, so it stays apart if it ever leaves the shortcut
                    let copy = ValueNode::from_value(base.clone(), false)?;
                    short.expansion.push_back(share(copy));
                }
            }
            ShortcutKind::Multiply => {
                let previous = Self::previous_value(kind, previous)?;
                let factor = number(&short.count.lock().unwrap().value_type())
                    .ok_or_else(|| ShortcutError::BadNumber("a multiply needs a factor".into()))?;
                let base = number_of(&previous).ok_or(ShortcutError::AfterJump(kind))?;
                if base == 0.0 {
                    return Err(ShortcutError::ZeroBase);
                }
                short.expansion.push_back(Arc::clone(&previous));
                let like = previous.lock().unwrap().value_type();
                let product = make_number_like(base * factor, data_type, &like)?;
                short.expansion.push_back(share(product));
            }
            ShortcutKind::Interpolate | ShortcutKind::LogInterpolate => {
                let previous = Self::previous_value(kind, previous)?;
                let end = end.ok_or(ShortcutError::UnsetEnd)?;
                let mut begin = number_of(&previous).ok_or(ShortcutError::AfterJump(kind))?;
                let mut end_number = number_of(&end).ok_or(ShortcutError::UnsetEnd)?;
                let like = previous.lock().unwrap().value_type();
                let is_id = |value: &ValueType| matches!(value, ValueType::NegatableId(..));
                // between surfaces, a change of sign would change the sense partway
                if (is_id(&like) || is_id(&end.lock().unwrap().value_type()))
                    && begin * end_number <= 0.0
                {
                    return Err(ShortcutError::BadIdEnds);
                }
                let is_log = kind == ShortcutKind::LogInterpolate;
                let negative = is_log && begin < 0.0;
                if is_log {
                    begin = signed_log(begin, negative);
                    end_number = signed_log(end_number, negative);
                    // zero and the other sign have no finite logarithm
                    if !begin.is_finite() || !end_number.is_finite() {
                        return Err(ShortcutError::BadLogEnds);
                    }
                }
                let count = int_count(&short.count).unwrap_or(1);
                let spacing = (end_number - begin) / (count as f64 + 1.0);
                short.range = Some(InterpolateRange {
                    begin,
                    end: end_number,
                    spacing,
                    negative,
                });
                short.owns_start = true;
                short.expansion.push_back(Arc::clone(&previous));
                for i in 0..count {
                    let mut new_val = begin + spacing * (i as f64 + 1.0);
                    if is_log {
                        new_val = signed_exp(new_val, negative);
                    }
                    short
                        .expansion
                        .push_back(share(make_number_like(new_val, data_type, &like)?));
                }
                short.expansion.push_back(end);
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
        self.kind
    }

    /// The letter as written, e.g. `I` in `3I`.
    pub fn letter(&self) -> Shared<ValueNode> {
        Arc::clone(&self.letter)
    }

    /// The comments of the shortcut itself, rather than of its values.
    pub(crate) fn own_comments(&self) -> Vec<Shared<CommentNode>> {
        let mut out = value_comments(&self.count);
        out.extend(value_comments(&self.letter));
        out.extend(self.letter_padding.lock().unwrap().comments());
        if let Some(padding) = &self.end_pad {
            out.extend(padding.lock().unwrap().comments());
        }
        out
    }

    /// This shortcut over only its first `length` values.
    pub(crate) fn truncated(&self, length: usize) -> Self {
        let mut short = self.clone();
        short.expansion.truncate(length);
        short
    }

    /// Replaces the values, to link a loaded shortcut to the nodes it describes.
    #[cfg(test)]
    pub(crate) fn set_letter_padding(&mut self, padding: Shared<PaddingNode>) {
        self.letter_padding = padding;
    }

    pub(crate) fn expansion_mut(&mut self) -> &mut VecDeque<Shared<ValueNode>> {
        &mut self.expansion
    }

    pub(crate) fn set_expansion(&mut self, values: Vec<Shared<ValueNode>>) {
        self.expansion = values.into();
    }

    /// Gives the first value to the shortcut before, which ends on it.
    pub(crate) fn give_up_start(&mut self) {
        self.expansion.pop_front();
        self.owns_start = false;
        // a multiply of one value takes its base from the shortcut before
        self.full = self.kind == ShortcutKind::Multiply;
    }

    /// Whether the values can still be written as this shortcut. `leading` is the
    /// number before them when another shortcut wrote it.
    pub(crate) fn fits(&self, leading: Option<f64>) -> bool {
        let values: Vec<ValueType> = self
            .expansion
            .iter()
            .map(|value| value.lock().unwrap().value_type())
            .collect();
        let Some(numbers) = values.iter().map(number).collect::<Option<Vec<_>>>() else {
            return false;
        };
        if self.hides_comment(leading) {
            return false;
        }
        let tolerances = Tolerances::default();
        let close = |a, b| is_close(a, b, tolerances.rel_tol, tolerances.abs_tol);
        match self.kind {
            ShortcutKind::Jump => false,
            ShortcutKind::Repeat => {
                let led = matches!((leading, numbers.first()), (Some(a), Some(&b)) if close(a, b));
                numbers.len() >= if led { 1 } else { 2 }
                    && values
                        .windows(2)
                        .all(|pair| repeat_matches(&pair[0], &pair[1], tolerances))
            }
            ShortcutKind::Multiply => {
                let base = match numbers[..] {
                    [_] => leading,
                    [base, _] => Some(base),
                    _ => None,
                };
                let whole = match (base, values.last().and_then(ValueType::signed_int)) {
                    (Some(base), Some(product)) => product as f64 % base == 0.0,
                    _ => true,
                };
                base.is_some_and(|base| base != 0.0) && whole
            }
            ShortcutKind::Interpolate | ShortcutKind::LogInterpolate => {
                let is_log = self.kind == ShortcutKind::LogInterpolate;
                let negative = numbers.first().is_some_and(|first| *first < 0.0);
                let log = |n: f64| if is_log { signed_log(n, negative) } else { n };
                let mut points: Vec<f64> = numbers.into_iter().map(log).collect();
                // the start is the shortcut before's when it still matches the range
                if let (false, Some(before), Some(range)) = (self.owns_start, leading, self.range)
                    && close(log(before), range.begin)
                {
                    points.insert(0, log(before));
                }
                let [first, .., last] = points[..] else {
                    return false;
                };
                let spacing = (last - first) / (points.len() - 1) as f64;
                points.len() >= 3
                    && points
                        .iter()
                        .enumerate()
                        .all(|(i, point)| close(first + spacing * i as f64, *point))
            }
        }
    }

    /// The values this shortcut stands for, in order.
    pub fn expansion(&self) -> Vec<Shared<ValueNode>> {
        self.expansion.iter().cloned().collect()
    }

    /// The range of an interpolate, if this is one that was parsed.
    pub fn range(&self) -> Option<InterpolateRange> {
        self.range
    }

    pub fn owns_start(&self) -> bool {
        self.owns_start
    }

    pub fn end_padding(&self) -> Option<Shared<PaddingNode>> {
        self.end_pad.clone()
    }

    pub fn set_end_padding(&mut self, padding: Option<Shared<PaddingNode>>) {
        self.end_pad = padding;
    }

    /// A jump that was never written, which a list drops when it ends on one.
    pub fn is_bare_jump(&self) -> bool {
        self.kind == ShortcutKind::Jump && !self.parsed
    }

    /// The number of the last value, used when a shortcut follows another.
    pub fn last_number(&self) -> Option<f64> {
        self.expansion.back().and_then(number_of)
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
        let accepts = match self.kind {
            // a jump takes a value with no value, and nothing else
            ShortcutKind::Jump => !value.has_value(),
            _ if !value.has_value() => false,
            ShortcutKind::Repeat => self.repeat_accepts(value, direction, tolerances),
            ShortcutKind::Multiply => self.multiply_accepts(value, direction, last_edge),
            ShortcutKind::Interpolate | ShortcutKind::LogInterpolate => {
                self.interpolate_accepts(value, direction, tolerances)
            }
        };
        if !accepts {
            return false;
        }
        if direction == 1 {
            self.expansion.push_back(Arc::clone(node));
        } else {
            self.expansion.push_front(Arc::clone(node));
        }
        if self.hides_comment(None) {
            if direction == 1 {
                self.expansion.pop_back();
            } else {
                self.expansion.pop_front();
            }
            return false;
        }
        true
    }

    /// Whether a value has a comment that wouldn't be written, because the shortcut
    /// doesn't write that value. `leading` is the number before the shortcut when
    /// another one wrote it.
    fn hides_comment(&self, leading: Option<f64>) -> bool {
        let tolerances = Tolerances::default();
        let led_by = |start: Option<f64>| {
            matches!(
                (leading, start),
                (Some(a), Some(b)) if is_close(a, b, tolerances.rel_tol, tolerances.abs_tol)
            )
        };
        let writes_front = match self.kind {
            // an unset value's padding is never written, so a jump hides nothing new
            ShortcutKind::Jump => return false,
            ShortcutKind::Repeat => !led_by(self.expansion.front().and_then(number_of)),
            ShortcutKind::Multiply => leading.is_none() || self.expansion.len() != 1,
            ShortcutKind::Interpolate | ShortcutKind::LogInterpolate => {
                let begin = self.range.map(|range| match self.kind {
                    ShortcutKind::LogInterpolate => signed_exp(range.begin, range.negative),
                    _ => range.begin,
                });
                self.owns_start || !led_by(begin)
            }
        };
        let writes_back = matches!(
            self.kind,
            ShortcutKind::Interpolate | ShortcutKind::LogInterpolate
        );
        let last = self.expansion.len().saturating_sub(1);
        self.expansion.iter().enumerate().any(|(i, value)| {
            let written = (i == 0 && writes_front) || (i == last && writes_back);
            !written && !value.lock().unwrap().comments().is_empty()
        })
    }

    /// The value at the edge the direction faces, copied out so no lock is held.
    fn edge_value(&self, direction: i8) -> Option<ValueType> {
        let edge = if direction == 1 {
            self.expansion.back()
        } else {
            self.expansion.front()
        }?;
        Some(edge.lock().unwrap().value_type())
    }

    fn repeat_accepts(&self, value: &ValueType, direction: i8, tolerances: Tolerances) -> bool {
        if self.expansion.is_empty() {
            return true;
        }
        match self.edge_value(direction) {
            Some(edge) => repeat_matches(&edge, value, tolerances),
            None => false,
        }
    }

    fn multiply_accepts(&mut self, value: &ValueType, direction: i8, last_edge: bool) -> bool {
        if self.expansion.is_empty() {
            // a zero can't be the base: the factor would divide by it
            if number(value) == Some(0.0) {
                return false;
            }
            self.full = last_edge;
            return true;
        }
        if self.expansion.len() != 1 || self.full {
            return false;
        }
        let Some(edge) = self.edge_value(direction) else {
            return false;
        };
        // going backwards, the new value is the base
        let (base, product) = if direction == 1 {
            (&edge, value)
        } else {
            (value, &edge)
        };
        match (base.signed_int(), product.signed_int()) {
            // a fractional factor can't give an integer list
            (Some(base), Some(product)) => base != 0 && product % base == 0,
            _ => true,
        }
    }

    /// Whether this can still be written as a shortcut with the values it holds.
    fn is_valid(&self) -> bool {
        match self.kind {
            // a start shared with the shortcut before isn't held
            ShortcutKind::Interpolate | ShortcutKind::LogInterpolate => {
                self.expansion.len() >= if self.owns_start { 3 } else { 2 }
            }
            ShortcutKind::Multiply => {
                self.expansion.len() == 2 || (self.expansion.len() == 1 && self.full)
            }
            ShortcutKind::Repeat | ShortcutKind::Jump => true,
        }
    }

    /// Moves an interpolate's range onto `values`, if every value it held is still
    /// there, in order, and they are still evenly spaced.
    fn refit_range(&mut self, values: &[Shared<ValueNode>]) {
        let is_log = match self.kind {
            ShortcutKind::Interpolate => false,
            ShortcutKind::LogInterpolate => true,
            _ => return,
        };
        if !self.owns_start || self.expansion.len() < 3 {
            return;
        }
        let Some(start) = values
            .iter()
            .position(|value| Arc::ptr_eq(value, &self.expansion[0]))
        else {
            return;
        };
        let Some(run) = values.get(start..start + self.expansion.len()) else {
            return;
        };
        if !run
            .iter()
            .zip(&self.expansion)
            .all(|(new, held)| Arc::ptr_eq(new, held))
        {
            return;
        }
        let negative = is_log && number_of(&run[0]).is_some_and(|first| first < 0.0);
        let Some(points) = run
            .iter()
            .map(|value| number_of(value).map(|n| if is_log { signed_log(n, negative) } else { n }))
            .collect::<Option<Vec<_>>>()
        else {
            return;
        };
        let (begin, end) = (points[0], points[points.len() - 1]);
        let spacing = (end - begin) / (points.len() - 1) as f64;
        let tolerances = Tolerances::default();
        let even = points.iter().enumerate().all(|(i, point)| {
            is_close(
                begin + spacing * i as f64,
                *point,
                tolerances.rel_tol,
                tolerances.abs_tol,
            )
        });
        if even && spacing != 0.0 {
            self.range = Some(InterpolateRange {
                begin,
                end,
                spacing,
                negative,
            });
        }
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
        let Some(range) = self.range else {
            return false;
        };
        let is_log = self.kind == ShortcutKind::LogInterpolate;
        let predicted = if self.expansion.is_empty() {
            let begin_or_end = if direction == 1 {
                range.begin
            } else {
                range.end
            };
            if is_log {
                signed_exp(begin_or_end, range.negative)
            } else {
                begin_or_end
            }
        } else {
            let Some(edge) = self.edge_value(direction).as_ref().and_then(number) else {
                return false;
            };
            let step = f64::from(direction) * range.spacing;
            if is_log {
                let negative = edge < 0.0;
                signed_exp(signed_log(edge, negative) + step, negative)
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
    pub fn format_after(&self, leading: Option<f64>, tolerances: Tolerances) -> Formatted {
        collect(|out, expansions| self.format_after_into(leading, out, tolerances, expansions))
    }

    /// The same as [`Self::format_after`], appending to `out`.
    pub fn format_after_into(
        &self,
        leading: Option<f64>,
        out: &mut Output,
        tolerances: Tolerances,
        expansions: &mut Vec<LineExpansion>,
    ) {
        match self.kind {
            ShortcutKind::Jump => self.write_jump(out, tolerances, expansions),
            ShortcutKind::Repeat => self.write_repeat(leading, out, tolerances, expansions),
            ShortcutKind::Multiply => self.write_multiply(leading, out, tolerances, expansions),
            ShortcutKind::Interpolate | ShortcutKind::LogInterpolate => {
                self.write_interpolate(leading, out, tolerances, expansions)
            }
        }
        write_padding(self.end_pad.as_ref(), out);
    }

    fn write_jump(
        &self,
        out: &mut Output,
        tolerances: Tolerances,
        expansions: &mut Vec<LineExpansion>,
    ) {
        let count = self.expansion.len();
        if count == 0 {
            return;
        }
        write_count(
            &self.count,
            count as f64,
            NumberKind::Int,
            true,
            out,
            tolerances,
            expansions,
        );
        write_value(&self.letter, out, tolerances, expansions);
    }

    fn write_repeat(
        &self,
        leading: Option<f64>,
        out: &mut Output,
        tolerances: Tolerances,
        expansions: &mut Vec<LineExpansion>,
    ) {
        let Some(front) = self.expansion.front() else {
            return;
        };
        let leading_matches = match (leading, number_of(front)) {
            (Some(leading), Some(front)) => {
                is_close(front, leading, tolerances.rel_tol, tolerances.abs_tol)
            }
            _ => false,
        };
        let extra = if leading_matches {
            0
        } else {
            write_start(front, out, tolerances, expansions);
            1
        };
        let count = self.expansion.len().saturating_sub(extra);
        write_count(
            &self.count,
            count as f64,
            NumberKind::Int,
            true,
            out,
            tolerances,
            expansions,
        );
        write_value(&self.letter, out, tolerances, expansions);
    }

    fn write_multiply(
        &self,
        leading: Option<f64>,
        out: &mut Output,
        tolerances: Tolerances,
        expansions: &mut Vec<LineExpansion>,
    ) {
        let (Some(front), Some(back)) = (self.expansion.front(), self.expansion.back()) else {
            return;
        };
        // a zero leading value can't be the base, so the front is used instead
        let leading_base = leading.filter(|base| *base != 0.0 && self.expansion.len() == 1);
        let base = leading_base.or_else(|| number_of(front));
        let (Some(base), Some(product)) = (base, number_of(back)) else {
            return;
        };
        let factor = product / base;
        if leading_base.is_none() {
            write_start(front, out, tolerances, expansions);
        }
        write_count(
            &self.count,
            factor,
            NumberKind::Float,
            false,
            out,
            tolerances,
            expansions,
        );
        write_value(&self.letter, out, tolerances, expansions);
    }

    fn write_interpolate(
        &self,
        leading: Option<f64>,
        out: &mut Output,
        tolerances: Tolerances,
        expansions: &mut Vec<LineExpansion>,
    ) {
        let (Some(front), Some(back)) = (self.expansion.front(), self.expansion.back()) else {
            return;
        };
        let is_log = self.kind == ShortcutKind::LogInterpolate;
        let leading_matches = match (self.range, leading) {
            (Some(range), Some(leading)) => {
                let begin = if is_log {
                    signed_exp(range.begin, range.negative)
                } else {
                    range.begin
                };
                is_close(begin, leading, tolerances.rel_tol, tolerances.abs_tol)
            }
            _ => false,
        };
        let extra = if !self.owns_start && leading_matches {
            1
        } else {
            write_start(front, out, tolerances, expansions);
            2
        };
        let count = self.expansion.len().saturating_sub(extra);
        write_count(
            &self.count,
            count as f64,
            NumberKind::Int,
            true,
            out,
            tolerances,
            expansions,
        );
        write_value(&self.letter, out, tolerances, expansions);
        write_padding(Some(&self.letter_padding), out);
        write_value(back, out, tolerances, expansions);
    }
}

impl Node for ShortcutNode {
    /// Writes the whole shortcut, including the value it starts from.
    fn format_into(
        &self,
        out: &mut Output,
        tolerances: Tolerances,
        expansions: &mut Vec<LineExpansion>,
    ) {
        self.format_after_into(None, out, tolerances, expansions);
    }

    fn comments(&self) -> Vec<Shared<CommentNode>> {
        let mut out = value_comments(&self.count);
        out.extend(value_comments(&self.letter));
        for value in &self.expansion {
            out.extend(value_comments(value));
        }
        out.extend(self.letter_padding.lock().unwrap().comments());
        if let Some(padding) = &self.end_pad {
            out.extend(padding.lock().unwrap().comments());
        }
        out
    }

    fn trailing_comment(&self) -> Option<Vec<PaddingElement>> {
        self.end_pad.as_ref()?.lock().unwrap().trailing_comment()
    }

    fn delete_trailing_comment(&mut self) {
        if let Some(padding) = &self.end_pad {
            padding.lock().unwrap().delete_trailing_comment();
        }
    }

    /// A shortcut starts with a number, so there is nowhere to put a comment.
    fn grab_beginning_comment(
        &mut self,
        extra: Vec<PaddingElement>,
    ) -> Option<Vec<PaddingElement>> {
        Some(extra)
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
    /// Values that were written on their own and haven't changed, so stay that way.
    kept: HashSet<*const Mutex<ValueNode>>,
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
        let status = !self.is_kept(i)
            && shortcut.lock().unwrap().consume(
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

    fn is_kept(&self, i: usize) -> bool {
        self.kept.contains(&Arc::as_ptr(&self.values[i]))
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
            let status = !self.is_kept(j)
                && shortcut.lock().unwrap().consume(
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

    /// Gives back the values of any shortcut that can no longer be written as one,
    /// such as an interpolate with only its start left.
    fn drop_invalid(&mut self) {
        for i in 0..self.claims.len() {
            let Claim::Shortcut(shortcut) = &self.claims[i] else {
                continue;
            };
            // a repeat can stand for one value only if it repeats another shortcut's
            let follows_shortcut = i > 0
                && matches!(
                    &self.claims[i - 1],
                    Claim::Shortcut(before) if !Arc::ptr_eq(before, shortcut)
                );
            let guard = shortcut.lock().unwrap();
            let lone_repeat = guard.kind == ShortcutKind::Repeat
                && guard.expansion.len() == 1
                && !follows_shortcut;
            let invalid = lone_repeat || !guard.is_valid();
            drop(guard);
            if invalid {
                self.claims[i] = Claim::Value;
            }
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
            items: Vec::new(),
            padding,
        }
    }

    pub fn with_capacity(size: usize) -> Self {
        Self {
            items: Vec::with_capacity(size),
            padding: None,
        }
    }

    pub fn is_empty(&self) -> bool {
        self.items.is_empty()
    }

    pub fn get(&self, index: usize) -> Option<&ListItem> {
        self.items.get(index)
    }

    pub fn iter(&self) -> impl Iterator<Item = &ListItem> {
        self.items.iter()
    }

    /// The number of items. A shortcut is one item.
    pub fn len(&self) -> usize {
        self.items.len()
    }

    pub fn push(&mut self, item: ListItem) {
        self.items.push(item);
    }

    /// # Panics
    ///
    /// If `index` is greater than the length.
    pub fn insert(&mut self, index: usize, item: ListItem) {
        self.items.insert(index, item);
    }

    /// # Panics
    ///
    /// If `index` is out of bounds.
    pub fn remove(&mut self, index: usize) -> ListItem {
        self.items.remove(index)
    }

    /// Replaces the item at `index`, returning the old one.
    ///
    /// # Panics
    ///
    /// If `index` is out of bounds.
    pub fn replace(&mut self, index: usize, item: ListItem) -> ListItem {
        std::mem::replace(&mut self.items[index], item)
    }

    /// The whitespace after the last item.
    pub fn padding(&self) -> Option<Shared<PaddingNode>> {
        self.padding.clone()
    }

    pub fn set_padding(&mut self, padding: Option<Shared<PaddingNode>>) {
        self.padding = padding;
    }

    /// Every value in this list, in written order. Values inside shortcuts and groups
    /// are included, and so are lattice cells. Lattice indices are not.
    pub fn all_values(&self) -> Vec<Shared<ValueNode>> {
        let mut out = Vec::new();
        for item in &self.items {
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

    /// Moves the comments of any of `old_shortcuts` that is gone to the end.
    fn keep_comments_of(&mut self, old_shortcuts: &[Shared<ShortcutNode>]) {
        let comments: Vec<_> = old_shortcuts
            .iter()
            .filter(|old| {
                !self
                    .items
                    .iter()
                    .any(|item| item.as_shortcut().is_some_and(|new| Arc::ptr_eq(old, new)))
            })
            .flat_map(|old| old.lock().unwrap().own_comments())
            .collect();
        if comments.is_empty() {
            return;
        }
        // a new node, so padding shared with another tree isn't changed
        let mut padding = self
            .padding
            .as_ref()
            .map_or_else(PaddingNode::default, |old| old.lock().unwrap().clone());
        for comment in comments {
            padding.push_moved_comment(comment);
        }
        self.padding = Some(share(padding));
    }

    /// Makes every value an integer, including those that shortcuts stand for.
    ///
    /// Stops at the first value that isn't a whole number, leaving those before it
    /// converted.
    pub fn convert_to_int(&self) -> Result<(), ValueError> {
        self.all_values()
            .iter()
            .try_for_each(|value| value.lock().unwrap().convert_to_int())
    }

    /// Marks every string as belonging to an enum, so that case is ignored.
    pub fn convert_to_enum_str(&self) {
        for value in self.all_values() {
            value.lock().unwrap().convert_to_enum_str();
        }
    }

    /// Makes every value an integer whose sign is a flag.
    pub fn convert_to_negatable_id(&self) -> Result<(), ValueError> {
        self.convert_to_int()?;
        for value in self.all_values() {
            value.lock().unwrap().set_is_negatable_id(true);
        }
        Ok(())
    }

    /// Makes every float a magnitude whose sign is a flag.
    pub fn convert_to_negatable_float(&self) {
        for value in self.all_values() {
            value.lock().unwrap().set_is_negatable_float(true);
        }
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
            self.items.clear();
            return;
        }
        let tolerances = Tolerances::default();
        let kept = self
            .items
            .iter()
            .filter_map(ListItem::as_value)
            .filter(|value| {
                !value
                    .lock()
                    .unwrap()
                    .value_changed(tolerances.rel_tol, tolerances.abs_tol)
            })
            .map(Arc::as_ptr)
            .collect();
        let mut update = Update {
            kept,
            values: new_values,
            claims: vec![Claim::Value; new_values.len()],
            tolerances,
        };
        // bind: a shortcut that held one of the new values gives up its expansion, to
        // be rebuilt from the values
        for item in &self.items {
            if let ListItem::Shortcut(shortcut) = item {
                let mut guard = shortcut.lock().unwrap();
                let found = guard
                    .expansion
                    .iter()
                    .find_map(|node| new_values.iter().position(|value| Arc::ptr_eq(value, node)));
                if let Some(j) = found {
                    guard.refit_range(new_values);
                    update.claims[j] = Claim::Shortcut(Arc::clone(shortcut));
                    guard.expansion.clear();
                }
            }
        }
        let old_shortcuts: Vec<_> = self
            .items
            .iter()
            .filter_map(|item| item.as_shortcut().cloned())
            .collect();
        update.expand();
        update.drop_invalid();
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
        self.items = items;
        self.keep_comments_of(&old_shortcuts);
    }
}

impl Node for ListNode {
    fn format_into(
        &self,
        out: &mut Output,
        tolerances: Tolerances,
        expansions: &mut Vec<LineExpansion>,
    ) {
        let last_index = self.items.len().saturating_sub(1);
        let mut previous: Option<&ListItem> = None;
        for (i, item) in self.items.iter().enumerate() {
            let is_last = i == last_index;
            match item {
                ListItem::Value(value) => {
                    let value = value.lock().unwrap();
                    if value.has_value() {
                        value.format_into(out, tolerances, expansions);
                        if !is_last && value.needs_separator() {
                            out.push(' ');
                        }
                    }
                }
                ListItem::Shortcut(shortcut) => {
                    // the value before a shortcut is read first, so no two locks are held
                    let leading = match previous {
                        Some(ListItem::Shortcut(before)) => before.lock().unwrap().last_number(),
                        _ => None,
                    };
                    let shortcut = shortcut.lock().unwrap();
                    let start = out.len();
                    shortcut.format_after_into(leading, out, tolerances, expansions);
                    let written = &out[start..];
                    if !is_last && !written.is_empty() && !written.ends_with(char::is_whitespace) {
                        out.push(' ');
                    }
                }
                ListItem::Group(group) => group
                    .lock()
                    .unwrap()
                    .format_into(out, tolerances, expansions),
                ListItem::Lattice(lattice) => lattice
                    .lock()
                    .unwrap()
                    .format_into(out, tolerances, expansions),
            }
            previous = Some(item);
        }
        write_padding(self.padding.as_ref(), out);
    }
    fn comments(&self) -> Vec<Shared<CommentNode>> {
        let mut out: Vec<Shared<CommentNode>> =
            self.items.iter().flat_map(ListItem::comments).collect();
        if let Some(padding) = &self.padding {
            out.extend(padding.lock().unwrap().comments());
        }
        out
    }

    fn trailing_comment(&self) -> Option<Vec<PaddingElement>> {
        match &self.padding {
            Some(padding) if !padding.lock().unwrap().is_empty() => {
                padding.lock().unwrap().trailing_comment()
            }
            _ => self.items.last().and_then(Node::trailing_comment),
        }
    }

    fn delete_trailing_comment(&mut self) {
        match &self.padding {
            Some(padding) if !padding.lock().unwrap().is_empty() => {
                padding.lock().unwrap().delete_trailing_comment()
            }
            _ => {
                if let Some(item) = self.items.last_mut() {
                    item.delete_trailing_comment();
                }
            }
        }
    }

    fn grab_beginning_comment(
        &mut self,
        extra: Vec<PaddingElement>,
    ) -> Option<Vec<PaddingElement>> {
        Some(extra)
    }
}

impl Accumulate<ValueNode> for ListNode {
    fn initial(size: Option<usize>) -> Self {
        Self::with_capacity(size.unwrap_or(0))
    }
    fn accumulate(&mut self, acc: ValueNode) {
        self.push(ListItem::Value(share(acc)))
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
}

impl Node for ListItem {
    /// Writes the item on its own. A list formats its shortcuts with their leading
    /// value, so use `ListNode::format` for a whole list.
    fn format_into(
        &self,
        out: &mut Output,
        tolerances: Tolerances,
        expansions: &mut Vec<LineExpansion>,
    ) {
        match self {
            ListItem::Value(value) => write_value(value, out, tolerances, expansions),
            ListItem::Shortcut(shortcut) => shortcut
                .lock()
                .unwrap()
                .format_into(out, tolerances, expansions),
            ListItem::Group(group) => group
                .lock()
                .unwrap()
                .format_into(out, tolerances, expansions),
            ListItem::Lattice(lattice) => lattice
                .lock()
                .unwrap()
                .format_into(out, tolerances, expansions),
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

    fn trailing_comment(&self) -> Option<Vec<PaddingElement>> {
        match self {
            ListItem::Value(value) => value.lock().unwrap().trailing_comment(),
            ListItem::Shortcut(shortcut) => shortcut.lock().unwrap().trailing_comment(),
            ListItem::Group(group) => group.lock().unwrap().trailing_comment(),
            ListItem::Lattice(lattice) => lattice.lock().unwrap().trailing_comment(),
        }
    }

    fn delete_trailing_comment(&mut self) {
        match self {
            ListItem::Value(value) => value.lock().unwrap().delete_trailing_comment(),
            ListItem::Shortcut(shortcut) => shortcut.lock().unwrap().delete_trailing_comment(),
            ListItem::Group(group) => group.lock().unwrap().delete_trailing_comment(),
            ListItem::Lattice(lattice) => lattice.lock().unwrap().delete_trailing_comment(),
        }
    }

    fn grab_beginning_comment(
        &mut self,
        extra: Vec<PaddingElement>,
    ) -> Option<Vec<PaddingElement>> {
        Some(extra)
    }
}

impl GroupNode {
    pub fn new_union(
        open: Shared<ValueNode>,
        body: Shared<ListNode>,
        close: Shared<ValueNode>,
    ) -> Self {
        Self {
            open,
            body: GroupBody::Union(body),
            close,
        }
    }

    pub fn new_path(
        open: Shared<ValueNode>,
        levels: Vec<PathLevel>,
        close: Shared<ValueNode>,
    ) -> Self {
        Self {
            open,
            body: GroupBody::Path { levels },
            close,
        }
    }

    pub fn open(&self) -> Shared<ValueNode> {
        self.open.clone()
    }

    pub fn close(&self) -> Shared<ValueNode> {
        self.close.clone()
    }

    pub fn body(&self) -> &GroupBody {
        &self.body
    }

    /// Always `true`: a group exists only when it was written with parentheses.
    pub fn is_grouped(&self) -> bool {
        true
    }

    /// Every value in this group, including nested groups, in written order.
    pub fn all_values(&self) -> Vec<Shared<ValueNode>> {
        self.body.all_values()
    }
}

impl Node for GroupNode {
    fn format_into(
        &self,
        out: &mut Output,
        tolerances: Tolerances,
        expansions: &mut Vec<LineExpansion>,
    ) {
        write_value(&self.open, out, tolerances, expansions);
        self.body.format_into(out, tolerances, expansions);
        write_value(&self.close, out, tolerances, expansions);
    }
    fn comments(&self) -> Vec<Shared<CommentNode>> {
        let mut out = value_comments(&self.open);
        out.extend(self.body.comments());
        out.extend(value_comments(&self.close));
        out
    }

    fn trailing_comment(&self) -> Option<Vec<PaddingElement>> {
        self.close.lock().unwrap().trailing_comment()
    }

    fn delete_trailing_comment(&mut self) {
        self.close.lock().unwrap().delete_trailing_comment();
    }

    fn grab_beginning_comment(
        &mut self,
        extra: Vec<PaddingElement>,
    ) -> Option<Vec<PaddingElement>> {
        Some(extra)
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
}

impl Node for GroupBody {
    fn format_into(
        &self,
        out: &mut Output,
        tolerances: Tolerances,
        expansions: &mut Vec<LineExpansion>,
    ) {
        match self {
            GroupBody::Union(list) => list
                .lock()
                .unwrap()
                .format_into(out, tolerances, expansions),
            GroupBody::Path { levels } => {
                for level in levels {
                    level.format_into(out, tolerances, expansions);
                }
            }
        }
    }
    fn comments(&self) -> Vec<Shared<CommentNode>> {
        match self {
            GroupBody::Union(list) => list.lock().unwrap().comments(),
            GroupBody::Path { levels } => levels.iter().flat_map(PathLevel::comments).collect(),
        }
    }

    fn trailing_comment(&self) -> Option<Vec<PaddingElement>> {
        match self {
            GroupBody::Union(list) => list.lock().unwrap().trailing_comment(),
            GroupBody::Path { levels } => levels.last().and_then(Node::trailing_comment),
        }
    }

    fn delete_trailing_comment(&mut self) {
        match self {
            GroupBody::Union(list) => list.lock().unwrap().delete_trailing_comment(),
            GroupBody::Path { levels } => {
                if let Some(level) = levels.last_mut() {
                    level.delete_trailing_comment();
                }
            }
        }
    }

    fn grab_beginning_comment(
        &mut self,
        extra: Vec<PaddingElement>,
    ) -> Option<Vec<PaddingElement>> {
        Some(extra)
    }
}

impl PathLevel {
    pub fn new(list: Shared<ListNode>, sep: Option<Shared<ValueNode>>) -> Self {
        Self { list, sep }
    }

    pub fn list(&self) -> &Shared<ListNode> {
        &self.list
    }

    /// The `<` after this level. `None` on the last level.
    pub fn sep(&self) -> Option<&Shared<ValueNode>> {
        self.sep.as_ref()
    }

    fn all_values(&self) -> Vec<Shared<ValueNode>> {
        self.list.lock().unwrap().all_values()
    }
}

impl Node for PathLevel {
    fn format_into(
        &self,
        out: &mut Output,
        tolerances: Tolerances,
        expansions: &mut Vec<LineExpansion>,
    ) {
        self.list
            .lock()
            .unwrap()
            .format_into(out, tolerances, expansions);
        write_optional_value(self.sep.as_ref(), out, tolerances, expansions);
    }
    fn comments(&self) -> Vec<Shared<CommentNode>> {
        let mut out = self.list.lock().unwrap().comments();
        out.extend(optional_value_comments(self.sep.as_ref()));
        out
    }

    fn trailing_comment(&self) -> Option<Vec<PaddingElement>> {
        match &self.sep {
            Some(sep) => sep.lock().unwrap().trailing_comment(),
            None => self.list.lock().unwrap().trailing_comment(),
        }
    }

    fn delete_trailing_comment(&mut self) {
        match &self.sep {
            Some(sep) => sep.lock().unwrap().delete_trailing_comment(),
            None => self.list.lock().unwrap().delete_trailing_comment(),
        }
    }

    fn grab_beginning_comment(
        &mut self,
        extra: Vec<PaddingElement>,
    ) -> Option<Vec<PaddingElement>> {
        Some(extra)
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
            cell,
            open,
            elements,
            close,
        }
    }

    pub fn cell(&self) -> &LatticeCell {
        &self.cell
    }

    pub fn elements(&self) -> &[LatticeElement] {
        &self.elements
    }

    pub fn open(&self) -> Shared<ValueNode> {
        self.open.clone()
    }

    pub fn close(&self) -> Shared<ValueNode> {
        self.close.clone()
    }
}

impl Node for LatticeNode {
    fn format_into(
        &self,
        out: &mut Output,
        tolerances: Tolerances,
        expansions: &mut Vec<LineExpansion>,
    ) {
        self.cell.format_into(out, tolerances, expansions);
        write_value(&self.open, out, tolerances, expansions);
        for element in &self.elements {
            element.format_into(out, tolerances, expansions);
        }
        write_value(&self.close, out, tolerances, expansions);
    }
    fn comments(&self) -> Vec<Shared<CommentNode>> {
        let mut out = self.cell.comments();
        out.extend(value_comments(&self.open));
        for element in &self.elements {
            out.extend(element.comments());
        }
        out.extend(value_comments(&self.close));
        out
    }

    fn trailing_comment(&self) -> Option<Vec<PaddingElement>> {
        self.close.lock().unwrap().trailing_comment()
    }

    fn delete_trailing_comment(&mut self) {
        self.close.lock().unwrap().delete_trailing_comment();
    }

    fn grab_beginning_comment(
        &mut self,
        extra: Vec<PaddingElement>,
    ) -> Option<Vec<PaddingElement>> {
        Some(extra)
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
}

impl Node for LatticeCell {
    fn format_into(
        &self,
        out: &mut Output,
        tolerances: Tolerances,
        expansions: &mut Vec<LineExpansion>,
    ) {
        match self {
            LatticeCell::Value(value) => write_value(value, out, tolerances, expansions),
            LatticeCell::Shortcut(_) => {
                unimplemented!("a shortcut as a lattice cell isn't ported yet")
            }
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

    fn trailing_comment(&self) -> Option<Vec<PaddingElement>> {
        match self {
            LatticeCell::Value(value) => value.lock().unwrap().trailing_comment(),
            LatticeCell::Shortcut(shortcut) => shortcut.lock().unwrap().trailing_comment(),
        }
    }

    fn delete_trailing_comment(&mut self) {
        match self {
            LatticeCell::Value(value) => value.lock().unwrap().delete_trailing_comment(),
            LatticeCell::Shortcut(shortcut) => shortcut.lock().unwrap().delete_trailing_comment(),
        }
    }

    fn grab_beginning_comment(
        &mut self,
        extra: Vec<PaddingElement>,
    ) -> Option<Vec<PaddingElement>> {
        Some(extra)
    }
}

impl LatticeElement {
    pub fn new(indices: Vec<LatticeIndex>, comma: Option<Shared<ValueNode>>) -> Self {
        Self { indices, comma }
    }

    pub fn indices(&self) -> &[LatticeIndex] {
        &self.indices
    }

    /// The comma after this element. `None` on the last element.
    pub fn comma(&self) -> Option<&Shared<ValueNode>> {
        self.comma.as_ref()
    }
}

impl Node for LatticeElement {
    fn format_into(
        &self,
        out: &mut Output,
        tolerances: Tolerances,
        expansions: &mut Vec<LineExpansion>,
    ) {
        for index in &self.indices {
            index.format_into(out, tolerances, expansions);
        }
        write_optional_value(self.comma.as_ref(), out, tolerances, expansions);
    }
    fn comments(&self) -> Vec<Shared<CommentNode>> {
        let mut out: Vec<Shared<CommentNode>> = self
            .indices
            .iter()
            .flat_map(LatticeIndex::comments)
            .collect();
        out.extend(optional_value_comments(self.comma.as_ref()));
        out
    }

    fn trailing_comment(&self) -> Option<Vec<PaddingElement>> {
        match &self.comma {
            Some(comma) => comma.lock().unwrap().trailing_comment(),
            None => self.indices.last().and_then(Node::trailing_comment),
        }
    }

    fn delete_trailing_comment(&mut self) {
        match &self.comma {
            Some(comma) => comma.lock().unwrap().delete_trailing_comment(),
            None => {
                if let Some(index) = self.indices.last_mut() {
                    index.delete_trailing_comment();
                }
            }
        }
    }

    fn grab_beginning_comment(
        &mut self,
        extra: Vec<PaddingElement>,
    ) -> Option<Vec<PaddingElement>> {
        Some(extra)
    }
}

impl LatticeIndex {
    pub fn single(value: Shared<ValueNode>) -> Self {
        LatticeIndex::Single(value)
    }

    pub fn range(start: Shared<ValueNode>, sep: Shared<ValueNode>, end: Shared<ValueNode>) -> Self {
        LatticeIndex::Range { start, sep, end }
    }

    /// The values this index holds: one for a single index, and the start and end of a range.
    pub fn values(&self) -> Vec<Shared<ValueNode>> {
        match self {
            LatticeIndex::Single(value) => vec![Arc::clone(value)],
            LatticeIndex::Range { start, end, .. } => {
                vec![Arc::clone(start), Arc::clone(end)]
            }
        }
    }
}

impl Node for LatticeIndex {
    fn format_into(
        &self,
        out: &mut Output,
        tolerances: Tolerances,
        expansions: &mut Vec<LineExpansion>,
    ) {
        match self {
            LatticeIndex::Single(value) => write_value(value, out, tolerances, expansions),
            LatticeIndex::Range {
                start, sep, end, ..
            } => {
                write_value(start, out, tolerances, expansions);
                write_value(sep, out, tolerances, expansions);
                write_value(end, out, tolerances, expansions);
            }
        }
    }
    fn comments(&self) -> Vec<Shared<CommentNode>> {
        match self {
            LatticeIndex::Single(value) => value_comments(value),
            LatticeIndex::Range {
                start, sep, end, ..
            } => {
                let mut out = value_comments(start);
                out.extend(value_comments(sep));
                out.extend(value_comments(end));
                out
            }
        }
    }

    fn trailing_comment(&self) -> Option<Vec<PaddingElement>> {
        match self {
            LatticeIndex::Single(value) | LatticeIndex::Range { end: value, .. } => {
                value.lock().unwrap().trailing_comment()
            }
        }
    }

    fn delete_trailing_comment(&mut self) {
        match self {
            LatticeIndex::Single(value) | LatticeIndex::Range { end: value, .. } => {
                value.lock().unwrap().delete_trailing_comment()
            }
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
        assert_eq!(short.format_after(None, tolerances()).0, "2 4R");
    }

    #[test]
    fn repeat_keeps_its_written_letter() {
        let short = repeat(Some(2), "r", 2.0);
        assert_eq!(short.format_after(None, tolerances()).0, "2 2r");
    }

    #[test]
    fn repeat_of_one_omits_the_count_unless_written() {
        let short = repeat(None, "R", 2.0);
        assert_eq!(short.format_after(None, tolerances()).0, "2 R");
        let short = repeat(Some(1), "R", 2.0);
        assert_eq!(short.format_after(None, tolerances()).0, "2 1R");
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

    fn log_interpolate(begin: f64, end: f64) -> Result<ShortcutNode, ShortcutError> {
        ShortcutNode::from_parse(
            ShortcutKind::LogInterpolate,
            count(2),
            letter("ILOG"),
            Some(num(begin)),
            Some(num(end)),
            None,
            None,
            NumberKind::Float,
        )
    }

    #[test]
    fn log_interpolate_between_negative_numbers() {
        let mut short = log_interpolate(-1.0, -1000.0).unwrap();
        let values: Vec<f64> = short
            .expansion()
            .iter()
            .map(|value| number_of(value).unwrap())
            .collect();
        for (value, expected) in values.iter().zip([-1.0, -10.0, -100.0, -1000.0]) {
            assert!((value - expected).abs() < 1e-9, "{values:?}");
        }
        // only the next value of the same sign carries it on
        let tolerances = Tolerances::default();
        for (next, accepted) in [(1e4, false), (-1e4, true)] {
            let node = num(next);
            let value = node.lock().unwrap().value_type();
            assert_eq!(
                short.consume(&node, &value, 1, false, tolerances),
                accepted,
                "{next}"
            );
        }
    }

    #[test]
    fn log_interpolate_needs_ends_of_one_sign() {
        for (begin, end) in [(-1.0, 10.0), (1.0, -10.0), (0.0, 10.0), (-1.0, 0.0)] {
            let result = log_interpolate(begin, end);
            assert!(
                matches!(result, Err(ShortcutError::BadLogEnds)),
                "{begin} {end}"
            );
        }
    }

    fn surface(number: i64) -> Shared<ValueNode> {
        let token = number.to_string();
        share(ValueNode::new_as_negatable_id(&token, None, false).unwrap())
    }

    fn surfaces(
        kind: ShortcutKind,
        number: Option<Shared<ValueNode>>,
        previous: i64,
        end: Option<i64>,
    ) -> Result<ShortcutNode, ShortcutError> {
        ShortcutNode::from_parse(
            kind,
            number,
            letter("x"),
            Some(surface(previous)),
            end.map(surface),
            None,
            None,
            NumberKind::Int,
        )
    }

    fn signed(short: &ShortcutNode) -> Vec<i64> {
        short
            .expansion()
            .iter()
            .map(|value| {
                let value = value.lock().unwrap();
                assert!(matches!(value.value_type(), ValueType::NegatableId(..)));
                value.get_value_as_signed_i64().unwrap()
            })
            .collect()
    }

    #[test]
    fn shortcuts_keep_the_sense_of_surfaces() {
        let short = surfaces(ShortcutKind::Interpolate, count(2), -1, Some(-4)).unwrap();
        assert_eq!(signed(&short), [-1, -2, -3, -4]);
        let short = surfaces(ShortcutKind::Repeat, count(2), -3, None).unwrap();
        assert_eq!(signed(&short), [-3, -3, -3]);
        let short = surfaces(ShortcutKind::Multiply, count(2), -3, None).unwrap();
        assert_eq!(signed(&short), [-3, -6]);
    }

    #[test]
    fn a_changed_sense_no_longer_fits_an_interpolate() {
        let short = surfaces(ShortcutKind::Interpolate, count(2), -1, Some(-4)).unwrap();
        assert!(short.fits(None));
        short.expansion()[1]
            .lock()
            .unwrap()
            .set_value(ValueType::NegatableId(Some(2), false))
            .unwrap();
        assert!(!short.fits(None));
    }

    #[test]
    fn interpolate_between_surfaces_needs_one_sense() {
        for (begin, end) in [(-1, 3), (1, -3), (-2, 2)] {
            let result = surfaces(ShortcutKind::Interpolate, count(1), begin, Some(end));
            assert!(
                matches!(result, Err(ShortcutError::BadIdEnds)),
                "{begin} {end}"
            );
        }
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

    #[test]
    fn path_with_a_lattice_writes_every_part_in_order() {
        let token = |text: &str| {
            share(ValueNode::from_value(ValueType::Str(Some(text.into())), true).unwrap())
        };
        let list = |items: Vec<ListItem>| {
            let mut list = ListNode::new(None);
            for item in items {
                list.push(item);
            }
            share(list)
        };
        let element = LatticeElement::new(
            vec![
                LatticeIndex::single(token("1")),
                LatticeIndex::range(token("2"), token(":"), token("3")),
            ],
            Some(token(",")),
        );
        let lattice = LatticeNode::new(
            LatticeCell::Value(token("c")),
            token("["),
            vec![element],
            token("]"),
        );
        let levels = vec![
            PathLevel::new(list(vec![ListItem::Value(num(1.0))]), Some(token("<"))),
            PathLevel::new(list(vec![lattice.into()]), None),
        ];
        let group = GroupNode::new_path(token("("), levels, token(")"));
        let union = GroupNode::new_union(
            token("("),
            list(vec![ListItem::Value(num(4.0)), group.into()]),
            token(")"),
        );
        let outer = list(vec![union.into(), ListItem::Value(num(5.0))]);
        let outer = outer.lock().unwrap();
        assert_eq!(
            outer.format(tolerances()),
            ("(4 (1 <c[12:3,]))5 ".to_string(), None)
        );
    }

    /// A list of one shortcut, parsed as `begin <count><letter> end`.
    fn shortcut_list(
        kind: ShortcutKind,
        count_value: i64,
        begin: f64,
        end: Option<f64>,
    ) -> (ListNode, Vec<Shared<ValueNode>>) {
        let letter_text = match kind {
            ShortcutKind::Repeat => "R",
            ShortcutKind::Multiply => "M",
            _ => "I",
        };
        let short = ShortcutNode::from_parse(
            kind,
            count(count_value),
            letter(letter_text),
            Some(num(begin)),
            end.map(num),
            None,
            None,
            NumberKind::Float,
        )
        .unwrap();
        let values = short.expansion();
        let mut list = ListNode::new(None);
        list.push(short.into());
        (list, values)
    }

    fn parsed(token: &str) -> Shared<ValueNode> {
        share(ValueNode::new_as_f64(token, None, false).unwrap())
    }

    #[test]
    fn an_unchanged_plain_value_isnt_absorbed() {
        // as written: 1 1 1r 1
        let previous = parsed("1");
        let short = ShortcutNode::from_parse(
            ShortcutKind::Repeat,
            count(1),
            letter("r"),
            Some(Arc::clone(&previous)),
            None,
            None,
            None,
            NumberKind::Float,
        )
        .unwrap();
        let (first, last) = (parsed("1"), parsed("1"));
        let values: Vec<_> = [vec![first.clone()], short.expansion(), vec![last.clone()]].concat();
        let mut list = ListNode::new(None);
        list.push(ListItem::Value(first.clone()));
        list.push(short.into());
        list.push(ListItem::Value(last.clone()));
        let written = words(&list);

        list.update_with_new_values(&values, false);
        assert_eq!(words(&list), written);

        // a new one that matches is absorbed
        list.replace(
            0,
            ListItem::Value(share(
                ValueNode::from_value(ValueType::Float(Some(1.0)), false).unwrap(),
            )),
        );
        let mut values = values;
        values[0] = list.get(0).unwrap().as_value().unwrap().clone();
        list.update_with_new_values(&values, false);
        assert_eq!(words(&list), "1 2r 1");
    }

    fn set(node: &Shared<ValueNode>, value: f64) {
        let value = ValueType::Float(Some(value));
        node.lock().unwrap().set_value(value).unwrap();
    }

    fn words(list: &ListNode) -> String {
        let text = list.format(tolerances()).0;
        text.split_whitespace().collect::<Vec<_>>().join(" ")
    }

    #[test]
    fn interpolate_is_refitted_when_every_value_shifts() {
        for (scale, shift, expected) in [(1.0, 10.0, "11 3I 15"), (2.0, 0.0, "2 3I 10")] {
            let (mut list, values) = shortcut_list(ShortcutKind::Interpolate, 3, 1.0, Some(5.0));
            for (i, value) in values.iter().enumerate() {
                set(value, (i + 1) as f64 * scale + shift);
            }
            list.update_with_new_values(&values, false);
            assert_eq!(words(&list), expected);
        }
    }

    #[test]
    fn interpolate_with_nothing_left_between_is_dropped() {
        let (mut list, values) = shortcut_list(ShortcutKind::Interpolate, 2, 1.0, Some(4.0));
        set(&values[1], 20.0);
        list.update_with_new_values(&values, false);
        assert_eq!(words(&list), "1 20 3 4");
    }

    #[test]
    fn repeat_values_that_leave_the_shortcut_stay_apart() {
        let (mut list, values) = shortcut_list(ShortcutKind::Repeat, 2, 1.0, None);
        set(&values[1], 7.0);
        set(&values[2], 8.0);
        list.update_with_new_values(&values, false);
        assert_eq!(words(&list), "1 7 8");
    }

    #[test]
    fn converting_a_list_reaches_shortcut_values() {
        let (list, values) = shortcut_list(ShortcutKind::Interpolate, 2, -1.0, Some(-4.0));
        list.convert_to_negatable_id().unwrap();
        for (value, magnitude) in values.iter().zip(1..) {
            let value = value.lock().unwrap();
            assert!(matches!(
                value.value_type(),
                ValueType::NegatableId(Some(v), true) if v == magnitude
            ));
        }
        assert_eq!(words(&list), "-1 2I -4");
    }

    #[test]
    fn converting_a_list_rejects_fractions() {
        let (list, _) = shortcut_list(ShortcutKind::Interpolate, 1, 1.0, Some(2.0));
        assert_eq!(
            list.convert_to_int(),
            Err(ValueError::NotAnInteger("1.5".to_string()))
        );
    }

    #[test]
    fn integer_multiply_needs_a_whole_factor() {
        for (base, expected) in [(7.0, "7 2M"), (3.0, "3 14")] {
            let (mut list, values) = shortcut_list(ShortcutKind::Multiply, 2, 7.0, None);
            set(&values[0], base);
            list.convert_to_int().unwrap();
            list.update_with_new_values(&values, false);
            assert_eq!(words(&list), expected);
        }
    }

    fn integers(
        kind: ShortcutKind,
        count_value: i64,
        begin: f64,
        end: Option<f64>,
    ) -> Result<Vec<i64>, ShortcutError> {
        let int = |value: f64| {
            let value = ValueType::Int(Some(value as i64));
            share(ValueNode::from_value(value, false).unwrap())
        };
        let count_node = match kind {
            ShortcutKind::Multiply => Some(num(count_value as f64 / 2.0)),
            _ => count(count_value),
        };
        let short = ShortcutNode::from_parse(
            kind,
            count_node,
            letter("x"),
            Some(int(begin)),
            end.map(int),
            None,
            None,
            NumberKind::Int,
        )?;
        let values = short.expansion();
        Ok(values
            .iter()
            .map(|value| value.lock().unwrap().get_value_as_i64().unwrap())
            .collect())
    }

    #[test]
    fn integer_shortcuts_reject_fractions() {
        for (kind, count_value, begin, end) in [
            (ShortcutKind::Interpolate, 2, 1.0, Some(5.0)),
            (ShortcutKind::LogInterpolate, 1, 1.0, Some(10.0)),
            // a factor of 1.5
            (ShortcutKind::Multiply, 3, 3.0, None),
        ] {
            assert!(
                matches!(
                    integers(kind, count_value, begin, end),
                    Err(ShortcutError::Value(ValueError::NotAnInteger(_)))
                ),
                "{kind:?}"
            );
        }
    }

    #[test]
    fn integer_log_interpolates_are_rounded_not_truncated() {
        let values = integers(ShortcutKind::LogInterpolate, 1, 1.0, Some(64.0)).unwrap();
        // the middle value is computed as 7.999999999999999
        assert_eq!(values, [1, 8, 64]);
    }

    fn commented_value(value: f64) -> Shared<ValueNode> {
        let mut padding = PaddingNode::new(" ");
        padding.append_comment("$ hi");
        padding.append_text("\n     ");
        let token = value.to_string();
        share(ValueNode::new_as_f64(&token, Some(share(padding)), false).unwrap())
    }

    #[test]
    fn a_shortcut_doesnt_consume_a_value_whose_comment_it_would_hide() {
        let (mut list, mut values) = shortcut_list(ShortcutKind::Repeat, 4, 1.0, None);
        values[2] = commented_value(1.0);
        list.update_with_new_values(&values, false);
        assert_eq!(list.comments().len(), 1);
        assert_eq!(words(&list), "1 1R 1 $ hi 1 1");
    }

    #[test]
    fn a_shortcut_keeps_a_value_whose_comment_it_writes() {
        let (mut list, mut values) = shortcut_list(ShortcutKind::Interpolate, 2, 1.0, Some(4.0));
        values[3] = commented_value(4.0);
        list.update_with_new_values(&values, false);
        assert_eq!(words(&list), "1 2I 4 $ hi");
    }

    #[test]
    fn a_shortcut_that_evaporates_leaves_its_comment_at_the_end() {
        let mut note = PaddingNode::new(" ");
        note.append_comment("$ note");
        let short = ShortcutNode::from_parse(
            ShortcutKind::Repeat,
            count(2),
            letter("R"),
            Some(num(1.0)),
            None,
            None,
            Some(share(note)),
            NumberKind::Float,
        )
        .unwrap();
        let values = short.expansion();
        let mut list = ListNode::new(None);
        list.push(short.into());
        set(&values[1], 7.0);
        set(&values[2], 8.0);
        list.update_with_new_values(&values, false);
        assert_eq!(list.comments().len(), 1);
        assert_eq!(words(&list), "1 7 8 $ note");
    }
}
