use crate::enums::SurfaceType;
use crate::syntax_node::number_format::{self, is_close};
use crate::syntax_node::output::Output;
use crate::syntax_node::padding_node::{CommentNode, PaddingElement, PaddingNode};
use crate::syntax_node::syntax_node::{
    Formatted, LineExpansion, Node, Shared, Tolerances, collect, share,
};
use regex::Regex;
use serde::{Deserialize, Serialize};
use std::fmt::{self, Write as _};
use std::sync::{Arc, LazyLock};

#[derive(Clone, Debug, Serialize, Deserialize)]
pub enum ValueType {
    // `None` is a value that isn't set, which includes an MCNP jump.
    Int(Option<i64>),
    Float(Option<f64>),
    NegatableId(Option<u64>, bool),
    NegatableFloat(Option<f64>, bool),
    /// Shared by a parsed node's current and original values.
    Str(Option<Arc<str>>),
    /// The raw string of an enum that Python owns. Compared ignoring case.
    EnumStr(Option<Arc<str>>),
    SurfaceType(Option<SurfaceType>),
}

impl ValueType {
    pub fn has_value(&self) -> bool {
        match self {
            ValueType::Int(value) => value.is_some(),
            ValueType::Float(value) | ValueType::NegatableFloat(value, _) => value.is_some(),
            ValueType::NegatableId(value, _) => value.is_some(),
            ValueType::Str(value) | ValueType::EnumStr(value) => value.is_some(),
            ValueType::SurfaceType(value) => value.is_some(),
        }
    }

    /// Checks that a number is one that can be written.
    fn check(&self) -> Result<(), ValueError> {
        match *self {
            ValueType::Float(Some(number)) | ValueType::NegatableFloat(Some(number), _)
                if !number.is_finite() =>
            {
                Err(ValueError::NotFinite)
            }
            ValueType::NegatableFloat(Some(magnitude), _) if magnitude < 0.0 => {
                Err(ValueError::NegativeMagnitude)
            }
            _ => Ok(()),
        }
    }

    /// The same type with no value.
    fn emptied(&self) -> ValueType {
        match self {
            ValueType::Int(_) => ValueType::Int(None),
            ValueType::Float(_) => ValueType::Float(None),
            ValueType::NegatableId(..) => ValueType::NegatableId(None, false),
            ValueType::NegatableFloat(..) => ValueType::NegatableFloat(None, false),
            ValueType::Str(_) => ValueType::Str(None),
            ValueType::EnumStr(_) => ValueType::EnumStr(None),
            ValueType::SurfaceType(_) => ValueType::SurfaceType(None),
        }
    }

    /// The number this stands for, with the sign of a negatable value applied.
    pub(crate) fn signed_float(&self) -> Option<f64> {
        match *self {
            ValueType::Float(value) => value,
            ValueType::NegatableFloat(value, is_neg) => {
                value.map(|value| if is_neg { -value } else { value })
            }
            _ => None,
        }
    }

    /// The same as [`Self::signed_float`], for integers.
    pub(crate) fn signed_int(&self) -> Option<i64> {
        match *self {
            ValueType::Int(value) => value,
            ValueType::NegatableId(value, is_neg) => value.map(|value| {
                let value = value as i64;
                if is_neg { -value } else { value }
            }),
            _ => None,
        }
    }
}

/// Why a value couldn't be given to a `ValueNode`.
#[derive(Clone, Debug, PartialEq, Eq)]
pub enum ValueError {
    /// The new value is a different `ValueType` variant than the current one.
    TypeChanged,
    /// A negatable value holds its sign in its flag, so the number must be positive.
    NegativeMagnitude,
    /// MCNP has no way to write infinity or NaN.
    NotFinite,
    /// The token can't be read as a number.
    NotANumber(String),
    /// The token can't be read as an integer.
    NotAnInteger(String),
    /// The token isn't a surface type.
    NotASurfaceType(String),
}

impl fmt::Display for ValueError {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        match self {
            ValueError::TypeChanged => f.write_str("the type of a value can't be changed"),
            ValueError::NegativeMagnitude => f.write_str("a negatable value must be positive"),
            ValueError::NotFinite => f.write_str("a value must be a finite number"),
            ValueError::NotANumber(token) => write!(f, "can't be read as a number: {token}"),
            ValueError::NotAnInteger(token) => write!(f, "can't be read as an integer: {token}"),
            ValueError::NotASurfaceType(token) => write!(f, "isn't a surface type: {token}"),
        }
    }
}

impl std::error::Error for ValueError {}

static SCIENTIFIC_FINDER: LazyLock<Regex> = LazyLock::new(|| {
    Regex::new(
        r"(?x)^
        [+\-]?                         # leading sign if any
        (?P<significand>\d+\.*\d*)      # the actual number
        (?:(?P<e>[eE])[+\-]?|[+\-])     # the sign is optional only after an e
        (?P<exponent>\d+)",
    )
    .unwrap()
});

#[derive(Clone, Copy, Debug, Default, Serialize, Deserialize)]
pub enum Sign {
    /// Python's "-": only negative numbers get a sign.
    #[default]
    Minus,
    /// Python's "+": every number gets a sign.
    Plus,
    /// Python's " ": positive numbers get a space where the sign would go.
    Space,
}

impl Sign {
    /// The text to put before the digits of a number.
    pub fn prefix(self, is_negative: bool) -> &'static str {
        match (is_negative, self) {
            (true, _) => "-",
            (false, Sign::Minus) => "",
            (false, Sign::Plus) => "+",
            (false, Sign::Space) => " ",
        }
    }
}

/// What separates the significand from the exponent in scientific notation.
#[derive(Clone, Copy, Debug, Default, Serialize, Deserialize)]
pub enum Exponent {
    #[default]
    Lower,
    Upper,
    /// Fortran style, where only the exponent's sign separates them: `1.602-19`.
    Fortran,
}

impl fmt::Display for Exponent {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        f.write_str(match self {
            Exponent::Lower => "e",
            Exponent::Upper => "E",
            Exponent::Fortran => "",
        })
    }
}

#[derive(Clone, Copy, Debug, Default, Serialize, Deserialize)]
pub struct ValueFormatter {
    pub value_length: usize,
    pub zero_padding: usize,                // int and float
    pub sign: Sign,                         // int and float
    pub float: Option<FloatValueFormatter>, // Some only for float
}

#[derive(Clone, Copy, Debug, Default, Serialize, Deserialize)]
pub struct FloatValueFormatter {
    pub precision: usize,
    pub divider: Exponent,
    pub exponent_length: usize,
    pub exponent_zero_pad: usize,
    pub as_int: bool,
    pub is_scientific: bool,
}

#[derive(Clone, Debug, Serialize, Deserialize)]
pub struct ValueNode {
    value: ValueType,
    token: Option<Box<str>>, // None for nodes made from scratch
    og_value: ValueType,     // has no value for nodes made from scratch
    padding: Option<Shared<PaddingNode>>,
    never_pad: bool,
}

impl ValueNode {
    // TODO: a jump (`j`) is kept as text here, where Python gives it no value.
    // Numeric constructors already treat it as unset.
    pub fn new_as_str(token: &str, padding: Option<Shared<PaddingNode>>, never_pad: bool) -> Self {
        let value = ValueType::Str(Some(token.into()));
        Self {
            og_value: value.clone(),
            value,
            token: Some(token.into()),
            padding: Self::or_default_padding(padding, never_pad),
            never_pad,
        }
    }

    /// Unless it must never be padded, a node given no padding gets a space.
    fn or_default_padding(
        padding: Option<Shared<PaddingNode>>,
        never_pad: bool,
    ) -> Option<Shared<PaddingNode>> {
        padding.or_else(|| (!never_pad).then(|| share(PaddingNode::new(" "))))
    }

    pub fn new_as_f64(
        token: &str,
        padding: Option<Shared<PaddingNode>>,
        never_pad: bool,
    ) -> Result<Self, ValueError> {
        let flt_value = if Self::is_jump(token) {
            None
        } else {
            let number = number_format::parse_fortran(token)
                .ok_or_else(|| ValueError::NotANumber(token.to_string()))?;
            Some(number)
        };
        Self::parsed(ValueType::Float(flt_value), token, padding, never_pad)
    }

    pub fn new_as_i64(
        token: &str,
        padding: Option<Shared<PaddingNode>>,
        never_pad: bool,
    ) -> Result<Self, ValueError> {
        let int_value = if Self::is_jump(token) {
            None
        } else {
            let number = token
                .parse()
                .map_err(|_| ValueError::NotAnInteger(token.to_string()))?;
            Some(number)
        };
        Self::parsed(ValueType::Int(int_value), token, padding, never_pad)
    }

    /// A number whose sign means something, such as the sense of a surface. The node
    /// holds the number without its sign, and whether it had a `-`.
    pub fn new_as_negatable_id(
        token: &str,
        padding: Option<Shared<PaddingNode>>,
        never_pad: bool,
    ) -> Result<Self, ValueError> {
        let value = if Self::is_jump(token) {
            ValueType::NegatableId(None, false)
        } else {
            let number: i64 = token
                .parse()
                .map_err(|_| ValueError::NotAnInteger(token.to_string()))?;
            // from the text, so that `-0` keeps its sign
            ValueType::NegatableId(Some(number.unsigned_abs()), token.starts_with('-'))
        };
        Self::parsed(value, token, padding, never_pad)
    }

    /// The same as [`Self::from_token_f64`], for negatable IDs.
    pub(crate) fn from_token_negatable_id(
        token: &str,
        padding: Option<Shared<PaddingNode>>,
    ) -> Result<Self, ValueError> {
        let mut node = Self::new_as_negatable_id(token, padding, true)?;
        node.never_pad = false;
        Ok(node)
    }

    /// The same as [`Self::new_as_negatable_id`], for real numbers.
    pub fn new_as_negatable_float(
        token: &str,
        padding: Option<Shared<PaddingNode>>,
        never_pad: bool,
    ) -> Result<Self, ValueError> {
        let value = if Self::is_jump(token) {
            ValueType::NegatableFloat(None, false)
        } else {
            let number = number_format::parse_fortran(token)
                .ok_or_else(|| ValueError::NotANumber(token.to_string()))?;
            ValueType::NegatableFloat(Some(number.abs()), token.starts_with('-'))
        };
        Self::parsed(value, token, padding, never_pad)
    }

    /// The same as [`Self::from_token_f64`], for negatable numbers.
    pub(crate) fn from_token_negatable_float(
        token: &str,
        padding: Option<Shared<PaddingNode>>,
    ) -> Result<Self, ValueError> {
        let mut node = Self::new_as_negatable_float(token, padding, true)?;
        node.never_pad = false;
        Ok(node)
    }

    pub fn new_as_surface_type(
        token: &str,
        padding: Option<Shared<PaddingNode>>,
        never_pad: bool,
    ) -> Result<Self, ValueError> {
        let surface = if Self::is_jump(token) {
            None
        } else {
            let surface = token
                .parse()
                .map_err(|_| ValueError::NotASurfaceType(token.to_string()))?;
            Some(surface)
        };
        Self::parsed(ValueType::SurfaceType(surface), token, padding, never_pad)
    }

    /// A number read from a file, with whatever padding followed it.
    ///
    /// Unlike [`Self::new_as_f64`] given no padding, no space is made up, so the node
    /// writes what was read. It can still be padded if a later change needs it.
    pub(crate) fn from_token_f64(
        token: &str,
        padding: Option<Shared<PaddingNode>>,
    ) -> Result<Self, ValueError> {
        let mut node = Self::new_as_f64(token, padding, true)?;
        node.never_pad = false;
        Ok(node)
    }

    /// The same as [`Self::from_token_f64`], for integers.
    pub(crate) fn from_token_i64(
        token: &str,
        padding: Option<Shared<PaddingNode>>,
    ) -> Result<Self, ValueError> {
        let mut node = Self::new_as_i64(token, padding, true)?;
        node.never_pad = false;
        Ok(node)
    }

    /// The same as [`Self::from_token_f64`], for text.
    pub(crate) fn from_token_str(token: &str, padding: Option<Shared<PaddingNode>>) -> Self {
        let mut node = Self::new_as_str(token, padding, true);
        node.never_pad = false;
        node
    }

    /// The same as [`Self::from_token_f64`], for surface types.
    pub(crate) fn from_token_surface_type(
        token: &str,
        padding: Option<Shared<PaddingNode>>,
    ) -> Result<Self, ValueError> {
        let mut node = Self::new_as_surface_type(token, padding, true)?;
        node.never_pad = false;
        Ok(node)
    }

    fn parsed(
        value: ValueType,
        token: &str,
        padding: Option<Shared<PaddingNode>>,
        never_pad: bool,
    ) -> Result<Self, ValueError> {
        value.check()?;
        Ok(Self {
            og_value: value.clone(),
            value,
            token: Some(token.into()),
            padding: Self::or_default_padding(padding, never_pad),
            never_pad,
        })
    }

    fn is_jump(token: &str) -> bool {
        token.eq_ignore_ascii_case("j")
    }

    /// Makes a node from scratch, with no original token.
    pub fn new_from_value(
        value: ValueType,
        padding: Option<Shared<PaddingNode>>,
        never_pad: bool,
    ) -> Result<Self, ValueError> {
        value.check()?;
        Ok(Self {
            og_value: value.emptied(),
            value,
            token: None,
            padding: Self::or_default_padding(padding, never_pad),
            never_pad,
        })
    }

    /// A node holding exactly what it's given. Its original value is its value, and no
    /// padding is added.
    pub(crate) fn from_parts(
        value: ValueType,
        token: Option<&str>,
        padding: Option<Shared<PaddingNode>>,
        never_pad: bool,
    ) -> Result<Self, ValueError> {
        value.check()?;
        Ok(Self {
            og_value: value.clone(),
            value,
            token: token.map(Into::into),
            padding,
            never_pad,
        })
    }

    /// Replaces the values, even with ones of another type, and leaves the padding.
    pub(crate) fn reset(
        &mut self,
        value: ValueType,
        og_value: ValueType,
    ) -> Result<(), ValueError> {
        value.check()?;
        self.value = value;
        self.og_value = og_value;
        Ok(())
    }

    pub(crate) fn og_value(&self) -> ValueType {
        self.og_value.clone()
    }

    pub(crate) fn token(&self) -> Option<&str> {
        self.token.as_deref()
    }

    pub(crate) fn padding(&self) -> Option<&Shared<PaddingNode>> {
        self.padding.as_ref()
    }

    pub(crate) fn never_pad(&self) -> bool {
        self.never_pad
    }

    pub(crate) fn set_token(&mut self, token: Option<&str>) {
        self.token = token.map(Into::into);
    }

    pub(crate) fn set_padding(&mut self, padding: Option<Shared<PaddingNode>>) {
        self.padding = padding;
    }

    pub(crate) fn set_never_pad(&mut self, never_pad: bool) {
        self.never_pad = never_pad;
    }

    /// A node made from scratch with only a value.
    pub fn from_value(value: ValueType, never_pad: bool) -> Result<Self, ValueError> {
        Self::new_from_value(value, None, never_pad)
    }

    /// A node with no value, of the same type as `kind`. Any value in `kind` is
    /// ignored.
    pub fn blank(kind: ValueType, never_pad: bool) -> Self {
        let empty = kind.emptied();
        Self {
            og_value: empty.clone(),
            value: empty,
            token: None,
            padding: Self::or_default_padding(None, never_pad),
            never_pad,
        }
    }

    pub fn set_value(&mut self, value: ValueType) -> Result<(), ValueError> {
        if std::mem::discriminant(&self.value) != std::mem::discriminant(&value) {
            return Err(ValueError::TypeChanged);
        }
        value.check()?;
        // a parsed jump may have nothing after it, so a new value needs a space
        let newly_set = value.has_value() && !self.value.has_value();
        let unpadded = self
            .padding
            .as_ref()
            .is_none_or(|padding| padding.lock().unwrap().is_empty());
        if newly_set && unpadded && !self.never_pad {
            self.padding = Some(share(PaddingNode::new(" ")));
        }
        self.value = value;
        Ok(())
    }

    /// Marks a string as belonging to an enum, so that case is ignored.
    pub fn convert_to_enum_str(&mut self) {
        let to_enum = |value: &mut ValueType| {
            if let ValueType::Str(string) = value {
                *value = ValueType::EnumStr(string.take());
            }
        };
        to_enum(&mut self.value);
        to_enum(&mut self.og_value);
    }

    pub fn has_value(&self) -> bool {
        self.value.has_value()
    }

    /// A copy of the value, for storing elsewhere.
    pub fn value_type(&self) -> ValueType {
        self.value.clone()
    }

    /// Whether a space must be written after this value to keep it apart from the next.
    /// That is the case when it has no padding of its own, unless it is `never_pad`.
    pub fn needs_separator(&self) -> bool {
        self.padding.is_none() && !self.never_pad
    }

    /// A copy of the value with no padding, for a value that is only stored, never written.
    pub fn unpadded_copy(&self) -> Result<Self, ValueError> {
        Self::from_value(self.value.clone(), true)
    }

    /// Whether the value differs from what was first parsed.
    ///
    /// Always true if there's no current or original value. The tolerances apply to floats only.
    pub fn value_changed(&self, rel_tol: f64, abs_tol: f64) -> bool {
        if !self.value.has_value() || !self.og_value.has_value() {
            return true;
        }
        match (&self.value, &self.og_value) {
            (ValueType::Str(new), ValueType::Str(old)) => new != old,
            (ValueType::EnumStr(Some(new)), ValueType::EnumStr(Some(old))) => {
                !new.eq_ignore_ascii_case(old)
            }
            (ValueType::SurfaceType(new), ValueType::SurfaceType(old)) => new != old,
            (new, old) => {
                if let (Some(new), Some(old)) = (new.signed_int(), old.signed_int()) {
                    new != old
                } else if let (Some(new), Some(old)) = (new.signed_float(), old.signed_float()) {
                    !is_close(new, old, rel_tol, abs_tol)
                } else {
                    true
                }
            }
        }
    }

    pub fn get_value_as_str(&self) -> Option<&str> {
        match &self.value {
            ValueType::Str(value) | ValueType::EnumStr(value) => value.as_deref(),
            ValueType::SurfaceType(value) => value.map(SurfaceType::as_str),
            _ => None,
        }
    }

    pub fn get_value_as_f64(&self) -> Option<f64> {
        match self.value {
            ValueType::Float(value) | ValueType::NegatableFloat(value, _) => value,
            _ => None,
        }
    }

    pub fn get_value_as_i64(&self) -> Option<i64> {
        match self.value {
            ValueType::Int(value) => value,
            ValueType::NegatableId(value, _) => value.map(|value| value as i64),
            _ => None,
        }
    }

    /// Whether a negatable value has its `-`. `None` for other types, and when there's
    /// no number.
    pub fn is_negative(&self) -> Option<bool> {
        match self.value {
            ValueType::NegatableId(Some(_), is_neg)
            | ValueType::NegatableFloat(Some(_), is_neg) => Some(is_neg),
            _ => None,
        }
    }

    /// The same as [`Self::get_value_as_i64`], with the sign of a negatable ID.
    pub fn get_value_as_signed_i64(&self) -> Option<i64> {
        self.value.signed_int()
    }

    /// Makes a float or string value an integer. Other types are left alone.
    ///
    /// The original value is converted too, so an unchanged value is still written as
    /// its token was.
    pub fn convert_to_int(&mut self) -> Result<(), ValueError> {
        let whole = |value: &ValueType| -> Result<Option<ValueType>, ValueError> {
            let number = match value {
                ValueType::Float(number) => *number,
                ValueType::Str(Some(text)) => Some(
                    number_format::parse_fortran(text)
                        .ok_or_else(|| ValueError::NotANumber(text.to_string()))?,
                ),
                ValueType::Str(None) => None,
                _ => return Ok(None),
            };
            match number {
                Some(number) if number.fract() != 0.0 => {
                    Err(ValueError::NotAnInteger(number.to_string()))
                }
                number => Ok(Some(ValueType::Int(number.map(|number| number as i64)))),
            }
        };
        let value = whole(&self.value)?;
        // a changed value's original may not be whole, and then stays as it was
        if let Ok(Some(original)) = whole(&self.og_value) {
            self.og_value = original;
        }
        if let Some(value) = value {
            self.value = value;
        }
        Ok(())
    }

    pub fn set_is_negatable_id(&mut self, set_neg: bool) {
        match (&self.value, set_neg) {
            (&ValueType::Int(value), true) => {
                let is_neg = value.is_some_and(|value| value < 0);
                self.value = ValueType::NegatableId(value.map(i64::unsigned_abs), is_neg);
            }
            (ValueType::NegatableId(..), false) => {
                self.value = ValueType::Int(self.value.signed_int());
            }
            _ => (),
        }
    }

    pub fn set_is_negatable_float(&mut self, set_neg: bool) {
        match (&self.value, set_neg) {
            (&ValueType::Float(value), true) => {
                let is_neg = value.is_some_and(|value| value < 0.0);
                self.value = ValueType::NegatableFloat(value.map(f64::abs), is_neg);
            }
            (ValueType::NegatableFloat(..), false) => {
                self.value = ValueType::Float(self.value.signed_float());
            }
            _ => (),
        }
    }
}

impl Node for ValueNode {
    /// Writes the value the way its original token was written.
    fn format_into(
        &self,
        out: &mut Output,
        tolerances: Tolerances,
        expansions: &mut Vec<LineExpansion>,
    ) {
        if !self.value_changed(tolerances.rel_tol, tolerances.abs_tol) {
            out.push_str(self.token.as_deref().unwrap_or_default());
            if let Some(padding) = &self.padding {
                padding.lock().unwrap().write_from(0, out);
            }
            return;
        }
        self.write_with(self.reverse_engineer(), out, tolerances, expansions);
    }
    fn comments(&self) -> Vec<Shared<CommentNode>> {
        self.padding
            .as_ref()
            .map_or_else(Vec::new, |padding| padding.lock().unwrap().comments())
    }

    fn trailing_comment(&self) -> Option<Vec<PaddingElement>> {
        let padding = self.padding.as_ref()?;
        padding.lock().unwrap().trailing_comment()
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

impl ValueNode {
    /// Writes the value with `formatter`, instead of the way its token was written.
    ///
    /// This applies even if the value is unchanged. The formatter's precision is a
    /// minimum: more digits are written if the value needs them.
    pub fn format_with(&self, formatter: ValueFormatter, tolerances: Tolerances) -> Formatted {
        collect(|out, expansions| self.write_with(formatter, out, tolerances, expansions))
    }

    fn write_with(
        &self,
        mut formatter: ValueFormatter,
        out: &mut Output,
        tolerances: Tolerances,
        expansions: &mut Vec<LineExpansion>,
    ) {
        // an unset value writes nothing, not even its padding
        if !self.value.has_value() {
            return;
        }
        let value = self.format_value(&mut formatter, tolerances);
        self.pad(value, formatter.value_length, out, expansions);
    }

    /// Works out how the original token was formatted.
    fn reverse_engineer(&self) -> ValueFormatter {
        let mut formatter = ValueFormatter::default();
        let Some(token) = self.token.as_deref() else {
            return formatter;
        };
        formatter.value_length = token.chars().count();
        if let Some(padding) = &self.padding {
            let padding = padding.lock().unwrap();
            if padding.is_space(0) == Some(true) {
                formatter.value_length += padding.text(0).map_or(0, |text| text.chars().count());
            }
        }
        if matches!(
            self.value,
            ValueType::Str(_) | ValueType::EnumStr(_) | ValueType::SurfaceType(_)
        ) {
            return formatter;
        }
        let mut leading = token.len() - token.trim_start_matches(['0', '+', '-']).len();
        if token.starts_with(['+', '-']) {
            leading = leading.saturating_sub(1);
            if token.starts_with('+') {
                formatter.sign = Sign::Plus;
            } else if !self.never_pad {
                formatter.sign = Sign::Space;
            }
        }
        if leading > 0 {
            formatter.zero_padding = token.len();
        }
        if matches!(
            self.value,
            ValueType::Float(_) | ValueType::NegatableFloat(..)
        ) {
            Self::reverse_engineer_float(token, &mut formatter);
        }
        formatter
    }

    fn reverse_engineer_float(token: &str, formatter: &mut ValueFormatter) {
        let mut float = FloatValueFormatter::default();
        let mut significand = token;
        if let Some(captures) = SCIENTIFIC_FINDER.captures(token) {
            float.is_scientific = true;
            significand = captures.name("significand").map_or("", |m| m.as_str());
            float.divider = match captures.name("e").map(|m| m.as_str()) {
                Some("e") => Exponent::Lower,
                Some(_) => Exponent::Upper,
                None => Exponent::Fortran,
            };
            // room for the "e", the exponent's sign, and its two digits
            formatter.zero_padding += 4;
            let exponent = &captures["exponent"];
            if exponent.starts_with('0') {
                float.exponent_length = exponent.len();
                float.exponent_zero_pad = exponent.len();
            }
        }
        match significand.split_once('.') {
            Some((_, decimals)) => float.precision = decimals.len(),
            None => float.as_int = true,
        }
        formatter.float = Some(float);
    }

    /// The text of the value, without any padding.
    ///
    /// Raises the formatter's precision if the value needs more digits than it had.
    fn format_value(&self, formatter: &mut ValueFormatter, tolerances: Tolerances) -> String {
        let ValueFormatter {
            sign, zero_padding, ..
        } = *formatter;
        let integer = |value: i64| {
            let digits = value.unsigned_abs().to_string();
            number_format::zero_fill(sign.prefix(value < 0), &digits, digits.len(), zero_padding)
        };
        if let Some(value) = self.value.signed_int() {
            return integer(value);
        }
        let Some(value) = self.value.signed_float() else {
            return self.get_value_as_str().unwrap_or_default().to_string();
        };
        let prefix = sign.prefix(value.is_sign_negative());
        let magnitude = value.abs();
        let rel_tol = tolerances.format_rel_tol;
        let Some(float) = &mut formatter.float else {
            let digits = number_format::general(magnitude, rel_tol);
            return number_format::zero_fill(prefix, &digits, digits.len(), zero_padding);
        };
        let nearest = value.round_ties_even();
        if float.as_int && is_close(nearest, value, tolerances.rel_tol, tolerances.abs_tol) {
            return integer(nearest as i64);
        }
        if !float.is_scientific {
            let (digits, precision) = number_format::fixed(magnitude, float.precision, rel_tol);
            float.precision = precision;
            return number_format::zero_fill(prefix, &digits, digits.len(), zero_padding);
        }
        let (significand, exponent, precision) =
            number_format::scientific(magnitude, float.precision, rel_tol);
        float.precision = precision;
        let exponent_sign = if exponent < 0 { '-' } else { '+' };
        let digits = format!(
            "{:0>width$}",
            exponent.unsigned_abs(),
            width = float.exponent_zero_pad
        );
        // zero filling counts an "e" and at least two exponent digits, as Python does
        let length = significand.len() + 2 + exponent.unsigned_abs().to_string().len().max(2);
        let text = format!(
            "{significand}{}{exponent_sign}{digits:<width$}",
            float.divider,
            width = float.exponent_length
        );
        number_format::zero_fill(prefix, &text, length, zero_padding)
    }

    /// Writes a changed value and its padding, keeping the original width if it fits.
    fn pad(
        &self,
        value: String,
        value_length: usize,
        out: &mut Output,
        expansions: &mut Vec<LineExpansion>,
    ) {
        let mut ends_line = false;
        let mut space = "";
        let mut rest_start = 0;
        let guard = self.padding.as_ref().map(|padding| padding.lock().unwrap());
        if let Some(padding) = guard.as_deref().filter(|padding| !padding.is_empty()) {
            // a newline before any comment
            ends_line = (0..padding.len())
                .map_while(|i| padding.text(i))
                .any(|text| text == "\n");
            if padding.is_space(0) == Some(true) {
                // keep a space if the value used up the room and nothing else separates it
                let separated = padding.is_space(1) == Some(true) || padding.text(1) == Some("\n");
                if value.chars().count() >= value_length && !separated {
                    space = " ";
                }
                rest_start = 1;
            }
        }
        let width = if self.never_pad { 0 } else { value_length };
        // so a line break before the value isn't counted as part of it
        if !value.is_empty() {
            out.close_comment();
        }
        let start = out.len();
        write!(out, "{value:<width$}{space}").expect("writing to an Output can't fail");
        let expanded =
            out[start..].chars().count() > value_length && self.token.is_some() && !ends_line;
        if let Some(padding) = guard {
            padding.write_from(rest_start, out);
        }
        if expanded {
            expansions.push(LineExpansion {
                og_value: self
                    .token
                    .as_deref()
                    .map(str::to_string)
                    .unwrap_or_default(),
                new_value: value,
            });
        }
    }
}

#[cfg(test)]
mod test_value_node {
    use super::*;

    fn text(node: &ValueNode) -> String {
        node.format(Tolerances::default()).0
    }

    #[test]
    fn test_value_init() {
        let node = ValueNode::new_as_str("hi", Some(share(PaddingNode::default())), false);
    }

    #[test]
    fn test_new_as_str_getters() {
        let node = ValueNode::new_as_str("hi", Some(share(PaddingNode::default())), false);
        assert_eq!(node.get_value_as_str(), Some("hi"));
        assert_eq!(node.get_value_as_f64(), None);
        assert_eq!(node.get_value_as_i64(), None);
    }

    #[test]
    fn test_new_as_f64_getters() {
        let node =
            ValueNode::new_as_f64("2.5", Some(share(PaddingNode::default())), false).unwrap();
        assert_eq!(node.get_value_as_f64(), Some(2.5));
        assert_eq!(node.get_value_as_str(), None);
        assert_eq!(node.get_value_as_i64(), None);
    }

    #[test]
    fn test_new_as_i64_getters() {
        let node = ValueNode::new_as_i64("-7", Some(share(PaddingNode::default())), false).unwrap();
        assert_eq!(node.get_value_as_i64(), Some(-7));
        assert_eq!(node.get_value_as_f64(), None);
        assert_eq!(node.get_value_as_str(), None);
    }

    #[test]
    fn constructors_reject_bad_tokens() {
        let error = |token| {
            ValueNode::new_as_f64(token, Some(share(PaddingNode::default())), false).unwrap_err()
        };
        assert_eq!(error("abc"), ValueError::NotANumber("abc".to_string()));
        for token in ["inf", "-Infinity", "nan", "1e999"] {
            assert_eq!(error(token), ValueError::NotFinite, "{token}");
        }
        let error =
            ValueNode::new_as_i64("1.5", Some(share(PaddingNode::default())), false).unwrap_err();
        assert_eq!(error, ValueError::NotAnInteger("1.5".to_string()));
        assert_eq!(error.to_string(), "can't be read as an integer: 1.5");
        assert_eq!(
            ValueError::NotANumber("abc".to_string()).to_string(),
            "can't be read as a number: abc"
        );
    }

    #[test]
    fn construction_checks_values() {
        for (value, error) in [
            (ValueType::Float(Some(f64::NAN)), ValueError::NotFinite),
            (
                ValueType::NegatableFloat(Some(f64::INFINITY), false),
                ValueError::NotFinite,
            ),
            (
                ValueType::NegatableFloat(Some(-1.0), false),
                ValueError::NegativeMagnitude,
            ),
        ] {
            assert_eq!(ValueNode::from_value(value, false).unwrap_err(), error);
        }
    }

    #[test]
    fn parsed_nodes_given_no_padding_get_a_space() {
        let node = ValueNode::new_as_i64("1", None, false).unwrap();
        assert_eq!(node.format(Tolerances::default()).0, "1 ");
        let node = ValueNode::new_as_i64("1", None, true).unwrap();
        assert_eq!(node.format(Tolerances::default()).0, "1");
    }

    #[test]
    fn surface_type_nodes() {
        let written = |node: &ValueNode| node.format(Tolerances::default()).0;
        // what was read is written back, whatever its case
        let mut node = ValueNode::from_token_surface_type("c/x", None).unwrap();
        assert_eq!(written(&node), "c/x");
        assert_eq!(node.get_value_as_str(), Some("C/X"));
        assert!(!node.value_changed(0.0, 0.0));
        assert!(!node.never_pad());
        // a new value is written in upper case
        node.set_value(ValueType::SurfaceType(Some(SurfaceType::PZ)))
            .unwrap();
        assert_eq!(written(&node), "PZ ");
        assert_eq!(
            node.set_value(ValueType::Str(Some("so".into()))),
            Err(ValueError::TypeChanged)
        );

        let node = ValueNode::new_as_surface_type("so", None, false).unwrap();
        assert_eq!(written(&node), "so ");
        let jump = ValueNode::new_as_surface_type("j", None, false).unwrap();
        assert!(!jump.has_value());
        assert_eq!(
            ValueNode::from_token_surface_type("foo", None).unwrap_err(),
            ValueError::NotASurfaceType("foo".to_string())
        );
    }

    #[test]
    fn from_token_makes_up_no_padding() {
        for (node, text) in [
            (
                ValueNode::from_token_f64("6.02+23", None).unwrap(),
                "6.02+23",
            ),
            (ValueNode::from_token_i64("1", None).unwrap(), "1"),
            (ValueNode::from_token_str("mcnp", None), "mcnp"),
        ] {
            assert_eq!(node.format(Tolerances::default()).0, text);
            assert!(!node.never_pad());
        }
        let padding = Some(share(PaddingNode::new("  ")));
        let node = ValueNode::from_token_i64("1", padding).unwrap();
        assert_eq!(node.format(Tolerances::default()).0, "1  ");
        assert!(ValueNode::from_token_f64("a", None).is_err());
        assert!(ValueNode::from_token_i64("1.5", None).is_err());
    }

    #[test]
    fn from_value_and_blank() {
        for (never_pad, end) in [(false, " "), (true, "")] {
            let node = ValueNode::from_value(ValueType::Int(Some(3)), never_pad).unwrap();
            assert_eq!(node.format(Tolerances::default()).0, format!("3{end}"));

            let mut blank = ValueNode::blank(ValueType::Float(Some(1.0)), never_pad);
            assert!(!blank.has_value());
            assert_eq!(blank.format(Tolerances::default()).0, "");
            blank.set_value(ValueType::Float(Some(2.0))).unwrap();
            assert_eq!(blank.format(Tolerances::default()).0, format!("2{end}"));
        }
    }

    #[test]
    fn test_new_keeps_token_and_never_pad() {
        let node = ValueNode::new_as_i64("12", None, true).unwrap();
        assert_eq!(node.token.as_deref(), Some("12"));
        assert!(node.never_pad);
        assert!(node.padding.is_none());
    }

    #[test]
    fn test_new_from_value_has_no_token() {
        let node = ValueNode::new_from_value(ValueType::Int(Some(3)), None, false).unwrap();
        assert_eq!(node.get_value_as_i64(), Some(3));
        assert!(node.token.is_none());
        assert!(matches!(node.og_value, ValueType::Int(None)));
    }

    #[test]
    fn test_sign_prefix() {
        for sign in [Sign::Minus, Sign::Plus, Sign::Space] {
            assert_eq!(sign.prefix(true), "-");
        }
        assert_eq!(Sign::Minus.prefix(false), "");
        assert_eq!(Sign::Plus.prefix(false), "+");
        assert_eq!(Sign::Space.prefix(false), " ");
    }

    #[test]
    fn test_exponent_display() {
        assert_eq!(Exponent::Lower.to_string(), "e");
        assert_eq!(Exponent::Upper.to_string(), "E");
        assert_eq!(Exponent::Fortran.to_string(), "");
    }

    #[test]
    fn test_set_value() {
        let mut node = ValueNode::new_as_str("hi", Some(share(PaddingNode::default())), false);
        assert_eq!(node.set_value(ValueType::Str(Some("bye".into()))), Ok(()));
        assert_eq!(node.get_value_as_str(), Some("bye"));
        // original value is kept separately
        assert!(matches!(node.og_value, ValueType::Str(Some(ref s)) if s.as_ref() == "hi"));
    }

    #[test]
    fn test_set_value_rejects_type_change() {
        let mut node = ValueNode::new_as_str("hi", Some(share(PaddingNode::default())), false);
        assert_eq!(
            node.set_value(ValueType::Int(Some(3))),
            Err(ValueError::TypeChanged)
        );
        assert_eq!(node.get_value_as_str(), Some("hi"));
    }

    #[test]
    fn test_set_value_negatable_float_must_be_positive() {
        let mut node =
            ValueNode::new_as_f64("-2.5", Some(share(PaddingNode::default())), false).unwrap();
        node.set_is_negatable_float(true);
        assert_eq!(
            node.set_value(ValueType::NegatableFloat(Some(-1.0), false)),
            Err(ValueError::NegativeMagnitude)
        );
        assert_eq!(
            node.set_value(ValueType::Float(Some(1.0))),
            Err(ValueError::TypeChanged)
        );
        assert_eq!(
            node.set_value(ValueType::NegatableFloat(Some(1.0), false)),
            Ok(())
        );
        assert_eq!(node.get_value_as_f64(), Some(1.0));
    }

    #[test]
    fn test_value_changed_str_is_case_sensitive() {
        let mut node = ValueNode::new_as_str("sO", Some(share(PaddingNode::default())), false);
        assert!(!node.value_changed(1e-9, 0.0));
        node.set_value(ValueType::Str(Some("SO".into()))).unwrap();
        assert!(node.value_changed(1e-9, 0.0));
    }

    #[test]
    fn test_value_changed_enum_str_ignores_case() {
        let mut node = ValueNode::new_as_str("sO", Some(share(PaddingNode::default())), false);
        node.convert_to_enum_str();
        node.set_value(ValueType::EnumStr(Some("SO".into())))
            .unwrap();
        assert!(!node.value_changed(1e-9, 0.0));
        node.set_value(ValueType::EnumStr(Some("PZ".into())))
            .unwrap();
        assert!(node.value_changed(1e-9, 0.0));
    }

    #[test]
    fn test_value_changed_float_uses_tolerance() {
        let mut node =
            ValueNode::new_as_f64("1.0", Some(share(PaddingNode::default())), false).unwrap();
        node.set_value(ValueType::Float(Some(1.0 + 1e-12))).unwrap();
        assert!(!node.value_changed(1e-9, 0.0));
        node.set_value(ValueType::Float(Some(1.001))).unwrap();
        assert!(node.value_changed(1e-9, 0.0));
    }

    #[test]
    fn test_value_changed_negatable_compares_sign() {
        let mut node =
            ValueNode::new_as_i64("-5", Some(share(PaddingNode::default())), false).unwrap();
        node.set_is_negatable_id(true);
        assert!(!node.value_changed(1e-9, 0.0));
        node.set_value(ValueType::NegatableId(Some(5), false))
            .unwrap();
        assert!(node.value_changed(1e-9, 0.0));
    }

    #[test]
    fn test_value_changed_from_scratch() {
        let node = ValueNode::new_from_value(ValueType::Int(Some(3)), None, false).unwrap();
        assert!(node.value_changed(1e-9, 0.0));
    }

    #[test]
    fn test_convert_to_int_keeps_the_token() {
        for token in ["2", "2.0", "2.0e+0"] {
            let mut node = ValueNode::new_as_f64(token, None, true).unwrap();
            node.convert_to_int().unwrap();
            assert_eq!(node.get_value_as_i64(), Some(2));
            assert_eq!(text(&node), token);
        }
        let mut node = ValueNode::new_as_str("-3", None, true);
        node.convert_to_int().unwrap();
        assert_eq!(node.get_value_as_i64(), Some(-3));
    }

    #[test]
    fn test_convert_to_int_rejects_other_values() {
        let mut node = ValueNode::new_as_f64("2.7", None, true).unwrap();
        assert_eq!(
            node.convert_to_int(),
            Err(ValueError::NotAnInteger("2.7".to_string()))
        );
        assert_eq!(node.get_value_as_f64(), Some(2.7));
        let mut node = ValueNode::new_as_str("lwtr", None, true);
        assert_eq!(
            node.convert_to_int(),
            Err(ValueError::NotANumber("lwtr".to_string()))
        );
    }

    #[test]
    fn test_convert_to_int_noop_on_int() {
        let mut node =
            ValueNode::new_as_i64("4", Some(share(PaddingNode::default())), false).unwrap();
        node.convert_to_int().unwrap();
        assert_eq!(node.get_value_as_i64(), Some(4));
    }

    #[test]
    fn test_negatable_id_round_trip() {
        let mut node =
            ValueNode::new_as_i64("-5", Some(share(PaddingNode::default())), false).unwrap();
        node.set_is_negatable_id(true);
        assert!(matches!(node.value, ValueType::NegatableId(Some(5), true)));
        node.set_is_negatable_id(false);
        assert_eq!(node.get_value_as_i64(), Some(-5));
    }

    #[test]
    fn test_negatable_id_getter_returns_magnitude() {
        // sign is held separately on purpose; the getter is always positive
        let mut node =
            ValueNode::new_as_i64("-5", Some(share(PaddingNode::default())), false).unwrap();
        node.set_is_negatable_id(true);
        assert_eq!(node.get_value_as_i64(), Some(5));
    }

    #[test]
    fn test_negatable_id_ignores_positive_without_flag() {
        let mut node =
            ValueNode::new_as_i64("5", Some(share(PaddingNode::default())), false).unwrap();
        node.set_is_negatable_id(false);
        assert!(matches!(node.value, ValueType::Int(Some(5))));
    }

    #[test]
    fn test_negatable_float_round_trip() {
        let mut node =
            ValueNode::new_as_f64("-2.5", Some(share(PaddingNode::default())), false).unwrap();
        node.set_is_negatable_float(true);
        assert!(matches!(node.value, ValueType::NegatableFloat(Some(v), true) if v == 2.5));
        node.set_is_negatable_float(false);
        assert!(matches!(node.value, ValueType::Float(Some(v)) if v == -2.5));
    }

    #[test]
    fn test_format_str() {
        let node = ValueNode::new_as_str("hi", Some(share(PaddingNode::default())), false);
        assert_eq!(text(&node), "hi");
    }

    #[test]
    fn test_format_int() {
        let node = ValueNode::new_as_i64("42", Some(share(PaddingNode::default())), false).unwrap();
        assert_eq!(text(&node), "42");
    }

    #[test]
    fn test_format_negatable_id() {
        let mut node =
            ValueNode::new_as_i64("-5", Some(share(PaddingNode::default())), false).unwrap();
        node.set_is_negatable_id(true);
        assert_eq!(text(&node), "-5");
    }

    #[test]
    fn test_jump_has_type_but_no_value() {
        for token in ["j", "J"] {
            let node =
                ValueNode::new_as_f64(token, Some(share(PaddingNode::default())), false).unwrap();
            assert!(matches!(node.value, ValueType::Float(None)));
            assert_eq!(node.token.as_deref(), Some(token));
        }
        let node = ValueNode::new_as_i64("j", Some(share(PaddingNode::default())), false).unwrap();
        assert!(matches!(node.value, ValueType::Int(None)));
    }

    #[test]
    fn test_set_value_on_jump() {
        let mut node =
            ValueNode::new_as_i64("j", Some(share(PaddingNode::default())), false).unwrap();
        assert_eq!(
            node.set_value(ValueType::Float(Some(1.0))),
            Err(ValueError::TypeChanged)
        );
        assert_eq!(node.set_value(ValueType::Int(Some(5))), Ok(()));
        assert!(node.value_changed(1e-9, 0.0));
        assert_eq!(text(&node), "5 ");
    }

    #[test]
    fn test_never_pad_adds_no_end_padding() {
        let mut node = ValueNode::new_as_i64("j", None, true).unwrap();
        node.set_value(ValueType::Int(Some(5))).unwrap();
        assert_eq!(text(&node), "5");
    }

    #[test]
    fn test_unset_value_formats_as_nothing() {
        let node = ValueNode::new_from_value(ValueType::Int(None), None, false).unwrap();
        assert_eq!(text(&node), "");
    }
}

#[cfg(test)]
mod test_format {
    //! Cases ported from `tests/test_syntax_parsing.py`.
    use super::*;

    fn padding(parts: &[&str]) -> Shared<PaddingNode> {
        let mut padding = PaddingNode::new(parts[0]);
        for part in &parts[1..] {
            padding.append_text(part);
        }
        share(padding)
    }

    macro_rules! format_case {
        ($name:ident, $node:expr, $value:expr, $expected:expr, $expands:expr) => {
            #[test]
            fn $name() {
                let mut node = $node;
                node.set_value($value).unwrap();
                let (text, expansions) = node.format(Tolerances::default());
                assert_eq!(text, $expected);
                assert_eq!(expansions.is_some(), $expands);
            }
        };
    }

    format_case!(
        int_same_width,
        ValueNode::new_as_i64("1", Some(share(PaddingNode::default())), false).unwrap(),
        ValueType::Int(Some(5)),
        "5",
        false
    );
    format_case!(
        negatable_id_same_width,
        {
            let mut node =
                ValueNode::new_as_i64("1", Some(share(PaddingNode::default())), false).unwrap();
            node.set_is_negatable_id(true);
            node
        },
        ValueType::NegatableId(Some(5), false),
        "5",
        false
    );
    format_case!(
        int_sign_space,
        ValueNode::new_as_i64("-1", Some(share(PaddingNode::default())), false).unwrap(),
        ValueType::Int(Some(2)),
        " 2",
        false
    );
    format_case!(
        negatable_id_sign_space,
        {
            let mut node =
                ValueNode::new_as_i64("-1", Some(share(PaddingNode::default())), false).unwrap();
            node.set_is_negatable_id(true);
            node
        },
        ValueType::NegatableId(Some(2), false),
        " 2",
        false
    );
    format_case!(
        int_negative,
        ValueNode::new_as_i64("-1", Some(share(PaddingNode::default())), false).unwrap(),
        ValueType::Int(Some(-2)),
        "-2",
        false
    );
    format_case!(
        negatable_id_negative,
        {
            let mut node =
                ValueNode::new_as_i64("-1", Some(share(PaddingNode::default())), false).unwrap();
            node.set_is_negatable_id(true);
            node
        },
        ValueType::NegatableId(Some(2), true),
        "-2",
        false
    );
    format_case!(
        int_plus,
        ValueNode::new_as_i64("+1", Some(share(PaddingNode::default())), false).unwrap(),
        ValueType::Int(Some(5)),
        "+5",
        false
    );
    format_case!(
        negatable_id_plus,
        {
            let mut node =
                ValueNode::new_as_i64("+1", Some(share(PaddingNode::default())), false).unwrap();
            node.set_is_negatable_id(true);
            node
        },
        ValueType::NegatableId(Some(5), false),
        "+5",
        false
    );
    format_case!(
        int_zero_padded,
        ValueNode::new_as_i64("0001", Some(share(PaddingNode::default())), false).unwrap(),
        ValueType::Int(Some(5)),
        "0005",
        false
    );
    format_case!(
        negatable_id_zero_padded,
        {
            let mut node =
                ValueNode::new_as_i64("0001", Some(share(PaddingNode::default())), false).unwrap();
            node.set_is_negatable_id(true);
            node
        },
        ValueType::NegatableId(Some(5), false),
        "0005",
        false
    );
    format_case!(
        int_jump,
        ValueNode::new_as_i64("j", Some(share(PaddingNode::default())), false).unwrap(),
        ValueType::Int(Some(5)),
        "5 ",
        false
    );
    format_case!(
        negatable_id_jump,
        {
            let mut node =
                ValueNode::new_as_i64("j", Some(share(PaddingNode::default())), false).unwrap();
            node.set_is_negatable_id(true);
            node
        },
        ValueType::NegatableId(Some(5), false),
        "5 ",
        false
    );
    format_case!(
        int_padding_one_space,
        ValueNode::new_as_i64("1", Some(padding(&[" "])), false).unwrap(),
        ValueType::Int(Some(10)),
        "10 ",
        true
    );
    format_case!(
        int_padding_two_spaces,
        ValueNode::new_as_i64("1", Some(padding(&["  "])), false).unwrap(),
        ValueType::Int(Some(10)),
        "10 ",
        false
    );
    format_case!(
        int_padding_newline,
        ValueNode::new_as_i64("1", Some(padding(&["\n"])), false).unwrap(),
        ValueType::Int(Some(10)),
        "10\n",
        false
    );
    format_case!(
        int_padding_comment_line,
        ValueNode::new_as_i64("1", Some(padding(&[" ", "\n", "c hi"])), false).unwrap(),
        ValueType::Int(Some(10)),
        "10\nc hi",
        false
    );
    format_case!(
        int_padding_comment_line_long,
        ValueNode::new_as_i64("1", Some(padding(&[" ", "\n", "c hi"])), false).unwrap(),
        ValueType::Int(Some(100)),
        "100\nc hi",
        false
    );
    format_case!(
        int_padding_space_newline,
        ValueNode::new_as_i64("1", Some(padding(&["  ", "\n"])), false).unwrap(),
        ValueType::Int(Some(10)),
        "10 \n",
        false
    );
    format_case!(
        float_unchanged,
        ValueNode::new_as_f64("1.23", Some(share(PaddingNode::default())), false).unwrap(),
        ValueType::Float(Some(1.23)),
        "1.23",
        false
    );
    format_case!(
        float_same_width,
        ValueNode::new_as_f64("1.23", Some(share(PaddingNode::default())), false).unwrap(),
        ValueType::Float(Some(4.56)),
        "4.56",
        false
    );
    format_case!(
        float_no_decimal_point,
        ValueNode::new_as_f64("1", Some(share(PaddingNode::default())), false).unwrap(),
        ValueType::Float(Some(1.5)),
        "1.5",
        true
    );
    format_case!(
        float_more_decimals,
        ValueNode::new_as_f64("1.0", Some(share(PaddingNode::default())), false).unwrap(),
        ValueType::Float(Some(1.05)),
        "1.05",
        true
    );
    format_case!(
        float_more_decimals_again,
        ValueNode::new_as_f64("1.0", Some(share(PaddingNode::default())), false).unwrap(),
        ValueType::Float(Some(1.056)),
        "1.056",
        true
    );
    format_case!(
        float_sign_space,
        ValueNode::new_as_f64("-1.23", Some(share(PaddingNode::default())), false).unwrap(),
        ValueType::Float(Some(4.56)),
        " 4.56",
        false
    );
    format_case!(
        float_scientific,
        ValueNode::new_as_f64("1.0e-2", Some(share(PaddingNode::default())), false).unwrap(),
        ValueType::Float(Some(2.0)),
        "2.0e+0",
        false
    );
    format_case!(
        float_scientific_longer,
        ValueNode::new_as_f64("1.0e-2", Some(share(PaddingNode::default())), false).unwrap(),
        ValueType::Float(Some(1.01e-3)),
        "1.01e-3",
        true
    );
    format_case!(
        float_fortran,
        ValueNode::new_as_f64("1.602-19", Some(share(PaddingNode::default())), false).unwrap(),
        ValueType::Float(Some(6.02e23)),
        "6.020+23",
        false
    );
    format_case!(
        float_fortran_exponent_zeros,
        ValueNode::new_as_f64("1.602-0019", Some(share(PaddingNode::default())), false).unwrap(),
        ValueType::Float(Some(6.02e23)),
        "6.020+0023",
        false
    );
    format_case!(
        float_jump,
        ValueNode::new_as_f64("j", Some(share(PaddingNode::default())), false).unwrap(),
        ValueType::Float(Some(5.4)),
        "5.4 ",
        true
    );
    format_case!(
        float_stays_int,
        ValueNode::new_as_f64("1", Some(share(PaddingNode::default())), false).unwrap(),
        ValueType::Float(Some(2.0)),
        "2",
        false
    );
    format_case!(
        float_zero,
        ValueNode::new_as_f64("0.5", Some(share(PaddingNode::default())), false).unwrap(),
        ValueType::Float(Some(0.0)),
        "0.0",
        false
    );
    format_case!(
        float_negative_scientific_to_positive,
        ValueNode::new_as_f64("-1.0e-2", Some(share(PaddingNode::default())), false).unwrap(),
        ValueType::Float(Some(2.0)),
        " 2.0e+0",
        false
    );
    format_case!(
        float_from_scratch_int,
        ValueNode::new_from_value(ValueType::Float(None), None, false).unwrap(),
        ValueType::Float(Some(1.0)),
        "1 ",
        false
    );
    format_case!(
        float_from_scratch_short,
        ValueNode::new_from_value(ValueType::Float(None), None, false).unwrap(),
        ValueType::Float(Some(1.23)),
        "1.23 ",
        false
    );
    format_case!(
        float_from_scratch_long,
        ValueNode::new_from_value(ValueType::Float(None), None, false).unwrap(),
        ValueType::Float(Some(1.23456789)),
        "1.23456789 ",
        false
    );
    format_case!(
        float_from_scratch_max_precision,
        ValueNode::new_from_value(ValueType::Float(None), None, false).unwrap(),
        ValueType::Float(Some(1.012345678954321)),
        "1.012345678954321 ",
        false
    );
    format_case!(
        float_from_scratch_past_max_precision,
        ValueNode::new_from_value(ValueType::Float(None), None, false).unwrap(),
        ValueType::Float(Some(1.0123456789123451)),
        "1.012345678912345 ",
        false
    );
    format_case!(
        float_padding_one_space,
        ValueNode::new_as_f64("1.0", Some(padding(&[" "])), false).unwrap(),
        ValueType::Float(Some(10.0)),
        "10.0 ",
        true
    );
    format_case!(
        str_padding_one_space,
        ValueNode::new_as_str("hi", Some(padding(&[" "])), false),
        ValueType::Str(Some("foo".into())),
        "foo ",
        true
    );
    format_case!(
        float_padding_two_spaces,
        ValueNode::new_as_f64("1.0", Some(padding(&["  "])), false).unwrap(),
        ValueType::Float(Some(10.0)),
        "10.0 ",
        false
    );
    format_case!(
        str_padding_two_spaces,
        ValueNode::new_as_str("hi", Some(padding(&["  "])), false),
        ValueType::Str(Some("foo".into())),
        "foo ",
        false
    );
    format_case!(
        float_padding_newline,
        ValueNode::new_as_f64("1.0", Some(padding(&["\n"])), false).unwrap(),
        ValueType::Float(Some(10.0)),
        "10.0\n",
        false
    );
    format_case!(
        str_padding_newline,
        ValueNode::new_as_str("hi", Some(padding(&["\n"])), false),
        ValueType::Str(Some("foo".into())),
        "foo\n",
        false
    );
    format_case!(
        float_padding_comment_line,
        ValueNode::new_as_f64("1.0", Some(padding(&[" ", "\n", "c hi"])), false).unwrap(),
        ValueType::Float(Some(10.0)),
        "10.0\nc hi",
        false
    );
    format_case!(
        str_padding_comment_line,
        ValueNode::new_as_str("hi", Some(padding(&[" ", "\n", "c hi"])), false),
        ValueType::Str(Some("foo".into())),
        "foo\nc hi",
        false
    );
    format_case!(
        float_padding_space_newline,
        ValueNode::new_as_f64("1.0", Some(padding(&["  ", "\n"])), false).unwrap(),
        ValueType::Float(Some(10.0)),
        "10.0 \n",
        false
    );
    format_case!(
        str_padding_space_newline,
        ValueNode::new_as_str("hi", Some(padding(&["  ", "\n"])), false),
        ValueType::Str(Some("foo".into())),
        "foo \n",
        false
    );
    format_case!(
        str_longer,
        ValueNode::new_as_str("hi", Some(share(PaddingNode::default())), false),
        ValueType::Str(Some("foo".into())),
        "foo",
        true
    );
    format_case!(
        str_cleared,
        ValueNode::new_as_str("hi", Some(share(PaddingNode::default())), false),
        ValueType::Str(None),
        "",
        false
    );
    format_case!(
        int_enum,
        ValueNode::new_as_i64("1", Some(share(PaddingNode::default())), false).unwrap(),
        ValueType::Int(Some(2)),
        "2",
        false
    );
    format_case!(
        str_enum,
        {
            let mut node = ValueNode::new_as_str("p", Some(share(PaddingNode::default())), false);
            node.convert_to_enum_str();
            node
        },
        ValueType::EnumStr(Some("PZ".into())),
        "PZ",
        true
    );

    #[test]
    fn precision_does_not_carry_over() {
        let mut node =
            ValueNode::new_as_f64("1.0", Some(share(PaddingNode::default())), false).unwrap();
        for (value, expected) in [(1.056, "1.056"), (2.0, "2.0"), (1234.5678, "1234.5678")] {
            node.set_value(ValueType::Float(Some(value))).unwrap();
            assert_eq!(node.format(Tolerances::default()).0, expected);
        }
    }

    fn fixed_formatter(precision: usize) -> ValueFormatter {
        ValueFormatter {
            sign: Sign::Plus,
            float: Some(FloatValueFormatter {
                precision,
                ..Default::default()
            }),
            ..Default::default()
        }
    }

    #[test]
    fn format_with_overrides_an_unchanged_value() {
        let node =
            ValueNode::new_as_f64("1.5", Some(share(PaddingNode::default())), false).unwrap();
        let (text, _) = node.format_with(fixed_formatter(3), Tolerances::default());
        assert_eq!(text.trim_end(), "+1.500");
        assert_eq!(node.format(Tolerances::default()).0, "1.5");
    }

    #[test]
    fn format_with_never_truncates() {
        let node =
            ValueNode::new_as_f64("1.2345", Some(share(PaddingNode::default())), false).unwrap();
        let (text, _) = node.format_with(fixed_formatter(1), Tolerances::default());
        assert_eq!(text.trim_end(), "+1.2345");
    }

    #[test]
    fn float_noise_is_rounded_off() {
        let mut node =
            ValueNode::new_as_f64("1.0", Some(share(PaddingNode::default())), false).unwrap();
        node.set_value(ValueType::Float(Some(0.1 + 0.2))).unwrap();
        assert_eq!(node.format(Tolerances::default()).0, "0.3");
    }

    macro_rules! scratch_float {
        ($name:ident, $value:expr, $expected:expr) => {
            format_case!(
                $name,
                ValueNode::new_from_value(ValueType::Float(None), None, false).unwrap(),
                ValueType::Float(Some($value)),
                $expected,
                false
            );
        };
    }

    scratch_float!(scratch_tiny, 1.5e-10, "1.5e-10 ");
    scratch_float!(scratch_just_scientific, 1e-5, "1e-05 ");
    scratch_float!(scratch_just_fixed, 1e-4, "0.0001 ");
    scratch_float!(scratch_largest_fixed, 1e15, "1000000000000000 ");
    // Python writes every digit of numbers this large
    scratch_float!(scratch_huge, 1e20, "1e+20 ");
    scratch_float!(scratch_huge_negative, -2.5e18, "-2.5e+18 ");

    format_case!(
        float_uppercase_exponent,
        ValueNode::new_as_f64("1.0E-2", Some(share(PaddingNode::default())), false).unwrap(),
        ValueType::Float(Some(2.0)),
        "2.0E+0",
        false
    );
    format_case!(
        float_uppercase_negative_exponent,
        ValueNode::new_as_f64("1.5E+3", Some(share(PaddingNode::default())), false).unwrap(),
        ValueType::Float(Some(-4.25e-7)),
        "-4.25E-7",
        true
    );

    #[test]
    fn new_values_are_original_to_nothing() {
        for value in [
            ValueType::Int(Some(1)),
            ValueType::Float(Some(1.0)),
            ValueType::NegatableId(Some(1), true),
            ValueType::NegatableFloat(Some(1.0), true),
            ValueType::Str(Some("a".into())),
            ValueType::EnumStr(Some("a".into())),
        ] {
            let node = ValueNode::new_from_value(value.clone(), None, false).unwrap();
            assert!(!node.og_value.has_value());
            assert_eq!(
                std::mem::discriminant(&node.og_value),
                std::mem::discriminant(&value)
            );
        }
    }

    #[test]
    fn set_value_rejects_non_finite_numbers() {
        let mut float =
            ValueNode::new_as_f64("1.0", Some(share(PaddingNode::default())), false).unwrap();
        let mut negatable =
            ValueNode::new_as_f64("1.0", Some(share(PaddingNode::default())), false).unwrap();
        negatable.set_is_negatable_float(true);
        for bad in [f64::INFINITY, f64::NEG_INFINITY, f64::NAN] {
            for (node, value) in [
                (&mut float, ValueType::Float(Some(bad))),
                (&mut negatable, ValueType::NegatableFloat(Some(bad), false)),
            ] {
                assert_eq!(node.set_value(value), Err(ValueError::NotFinite), "{bad}");
                assert_eq!(node.format(Tolerances::default()).0, "1.0");
            }
        }
    }

    #[test]
    fn set_value_errors_explain_themselves() {
        assert_eq!(
            ValueError::TypeChanged.to_string(),
            "the type of a value can't be changed"
        );
        assert_eq!(
            ValueError::NegativeMagnitude.to_string(),
            "a negatable value must be positive"
        );
        assert_eq!(
            ValueError::NotFinite.to_string(),
            "a value must be a finite number"
        );
    }
}
