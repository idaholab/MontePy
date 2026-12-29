use crate::syntax_node::number_format::{self, is_close};
use crate::syntax_node::padding_node::{CommentNode, PaddingNode};
use crate::syntax_node::syntax_node::{Formatted, LineExpansion, Node, Shared, Tolerances, share};
use regex::Regex;
use serde::{Deserialize, Serialize};
use std::fmt;
use std::sync::{Arc, LazyLock};

#[derive(Clone, Debug, Serialize, Deserialize)]
pub enum ValueType {
    // `None` is a value that isn't set, which includes an MCNP jump.
    Int(Option<i64>),
    Float(Option<f64>),
    NegatableId(Option<u64>, bool),
    NegatableFloat(Option<f64>, bool),
    Str(Option<String>),
    /// The raw string of an enum that Python owns. Compared ignoring case.
    EnumStr(Option<String>),
}

impl ValueType {
    pub fn has_value(&self) -> bool {
        match self {
            ValueType::Int(value) => value.is_some(),
            ValueType::Float(value) | ValueType::NegatableFloat(value, _) => value.is_some(),
            ValueType::NegatableId(value, _) => value.is_some(),
            ValueType::Str(value) | ValueType::EnumStr(value) => value.is_some(),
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
        }
    }

    /// The number this stands for, with the sign of a negatable value applied.
    fn signed_float(&self) -> Option<f64> {
        match *self {
            ValueType::Float(value) => value,
            ValueType::NegatableFloat(value, is_neg) => {
                value.map(|value| if is_neg { -value } else { value })
            }
            _ => None,
        }
    }

    /// The same as [`Self::signed_float`], for integers.
    fn signed_int(&self) -> Option<i64> {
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
}

impl fmt::Display for ValueError {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        match self {
            ValueError::TypeChanged => f.write_str("the type of a value can't be changed"),
            ValueError::NegativeMagnitude => f.write_str("a negatable value must be positive"),
            ValueError::NotFinite => f.write_str("a value must be a finite number"),
            ValueError::NotANumber(token) => write!(f, "can't be read as a number: {token}"),
            ValueError::NotAnInteger(token) => write!(f, "can't be read as an integer: {token}"),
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

#[derive(Debug, Serialize, Deserialize)]
pub struct StrSpan {
    real_str: Arc<str>,
    start: usize,
    end: usize,
}

impl StrSpan {
    pub fn new(str_ptr: &Arc<str>, start: usize, end: usize) -> Self {
        Self {
            real_str: Arc::clone(str_ptr),
            start: start,
            end: end,
        }
    }

    pub fn sub_slice(&self, start: usize, end: usize) -> Self {
        StrSpan::new(&self.real_str, start, end)
    }
    pub fn to_str(&self) -> &str {
        &self.real_str[self.start..self.end]
    }

    pub fn to_string(&self) -> String {
        self.real_str[self.start..self.end].to_string()
    }
    pub fn start(&self) -> usize {
        self.start
    }
    pub fn end(&self) -> usize {
        self.end
    }
    pub fn clone_ptr(&self) -> Arc<str> {
        Arc::clone(&self.real_str)
    }
}

impl Clone for StrSpan {
    fn clone(&self) -> Self {
        Self {
            real_str: Arc::clone(&self.real_str),
            start: self.start,
            end: self.end,
        }
    }
}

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
    _value: ValueType,
    _token: Option<StrSpan>, // None for nodes made from scratch
    _og_value: ValueType,    // has no value for nodes made from scratch
    _padding: Option<Shared<PaddingNode>>,
    _never_pad: bool,
}

impl ValueNode {
    // TODO: a jump (`j`) is kept as text here, where Python gives it no value.
    // Numeric constructors already treat it as unset.
    pub fn new_as_str(
        token: StrSpan,
        padding: Option<Shared<PaddingNode>>,
        never_pad: bool,
    ) -> Self {
        Self {
            _value: ValueType::Str(Some(token.to_string())),
            // copied to avoid pointer to something mutable
            _og_value: ValueType::Str(Some(token.to_string())),
            _token: Some(token),
            _padding: Self::or_default_padding(padding, never_pad),
            _never_pad: never_pad,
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
        token: StrSpan,
        padding: Option<Shared<PaddingNode>>,
        never_pad: bool,
    ) -> Result<Self, ValueError> {
        let flt_value = if Self::is_jump(&token) {
            None
        } else {
            let text = token.to_str();
            let number = number_format::parse_fortran(text)
                .ok_or_else(|| ValueError::NotANumber(text.to_string()))?;
            Some(number)
        };
        Self::parsed(ValueType::Float(flt_value), token, padding, never_pad)
    }

    pub fn new_as_i64(
        token: StrSpan,
        padding: Option<Shared<PaddingNode>>,
        never_pad: bool,
    ) -> Result<Self, ValueError> {
        let int_value = if Self::is_jump(&token) {
            None
        } else {
            let text = token.to_str();
            let number = text
                .parse()
                .map_err(|_| ValueError::NotAnInteger(text.to_string()))?;
            Some(number)
        };
        Self::parsed(ValueType::Int(int_value), token, padding, never_pad)
    }

    fn parsed(
        value: ValueType,
        token: StrSpan,
        padding: Option<Shared<PaddingNode>>,
        never_pad: bool,
    ) -> Result<Self, ValueError> {
        value.check()?;
        Ok(Self {
            _og_value: value.clone(),
            _value: value,
            _token: Some(token),
            _padding: Self::or_default_padding(padding, never_pad),
            _never_pad: never_pad,
        })
    }

    fn is_jump(token: &StrSpan) -> bool {
        token.to_str().eq_ignore_ascii_case("j")
    }

    /// Makes a node from scratch, with no original token.
    pub fn new_from_value(
        value: ValueType,
        padding: Option<Shared<PaddingNode>>,
        never_pad: bool,
    ) -> Result<Self, ValueError> {
        value.check()?;
        Ok(Self {
            _og_value: value.emptied(),
            _value: value,
            _token: None,
            _padding: Self::or_default_padding(padding, never_pad),
            _never_pad: never_pad,
        })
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
            _og_value: empty.clone(),
            _value: empty,
            _token: None,
            _padding: Self::or_default_padding(None, never_pad),
            _never_pad: never_pad,
        }
    }

    pub fn set_value(&mut self, value: ValueType) -> Result<(), ValueError> {
        if std::mem::discriminant(&self._value) != std::mem::discriminant(&value) {
            return Err(ValueError::TypeChanged);
        }
        value.check()?;
        // a parsed jump may have nothing after it, so a new value needs a space
        let newly_set = value.has_value() && !self._value.has_value();
        let unpadded = self
            ._padding
            .as_ref()
            .is_none_or(|padding| padding.lock().unwrap().is_empty());
        if newly_set && unpadded && !self._never_pad {
            self._padding = Some(share(PaddingNode::new(" ")));
        }
        self._value = value;
        Ok(())
    }

    /// Marks a string as belonging to an enum, so that case is ignored.
    pub fn convert_to_enum_str(&mut self) {
        let to_enum = |value: &mut ValueType| {
            if let ValueType::Str(string) = value {
                *value = ValueType::EnumStr(string.take());
            }
        };
        to_enum(&mut self._value);
        to_enum(&mut self._og_value);
    }

    pub fn has_value(&self) -> bool {
        self._value.has_value()
    }

    /// A copy of the value, for storing elsewhere.
    pub fn value_type(&self) -> ValueType {
        self._value.clone()
    }

    /// Whether a space must be written after this value to keep it apart from the next.
    /// That is the case when it has no padding of its own, unless it is `never_pad`.
    pub fn needs_separator(&self) -> bool {
        self._padding.is_none() && !self._never_pad
    }

    /// A copy of the value with no padding, for a value that is only stored, never written.
    pub fn unpadded_copy(&self) -> Result<Self, ValueError> {
        Self::from_value(self._value.clone(), true)
    }

    /// The comments in this value's padding, if it has any.
    pub fn comments(&self) -> Vec<Shared<CommentNode>> {
        self._padding
            .as_ref()
            .map_or_else(Vec::new, |padding| padding.lock().unwrap().comments())
    }

    /// Whether the value differs from what was first parsed.
    ///
    /// Always true if there's no current or original value. The tolerances apply to floats only.
    pub fn value_changed(&self, rel_tol: f64, abs_tol: f64) -> bool {
        if !self._value.has_value() || !self._og_value.has_value() {
            return true;
        }
        match (&self._value, &self._og_value) {
            (ValueType::Str(new), ValueType::Str(old)) => new != old,
            (ValueType::EnumStr(Some(new)), ValueType::EnumStr(Some(old))) => {
                !new.eq_ignore_ascii_case(old)
            }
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
        match &self._value {
            ValueType::Str(value) | ValueType::EnumStr(value) => value.as_deref(),
            _ => None,
        }
    }

    pub fn get_value_as_f64(&self) -> Option<f64> {
        match self._value {
            ValueType::Float(value) | ValueType::NegatableFloat(value, _) => value,
            _ => None,
        }
    }

    pub fn get_value_as_i64(&self) -> Option<i64> {
        match self._value {
            ValueType::Int(value) => value,
            ValueType::NegatableId(value, _) => value.map(|value| value as i64),
            _ => None,
        }
    }

    pub fn convert_to_int(&mut self) {
        if let ValueType::Str(str_value) = &self._value {
            let flt_value = str_value
                .as_ref()
                .map(|value| value.parse::<f64>().unwrap());
            self._value = ValueType::Float(flt_value);
        }
        if let ValueType::Float(flt_value) = self._value {
            self._value = ValueType::Int(flt_value.map(|value| value as i64));
        }
    }

    pub fn set_is_negatable_id(&mut self, set_neg: bool) {
        match (&self._value, set_neg) {
            (&ValueType::Int(value), true) => {
                let is_neg = value.is_some_and(|value| value < 0);
                self._value = ValueType::NegatableId(value.map(i64::unsigned_abs), is_neg);
            }
            (ValueType::NegatableId(..), false) => {
                self._value = ValueType::Int(self._value.signed_int());
            }
            _ => (),
        }
    }

    pub fn set_is_negatable_float(&mut self, set_neg: bool) {
        match (&self._value, set_neg) {
            (&ValueType::Float(value), true) => {
                let is_neg = value.is_some_and(|value| value < 0.0);
                self._value = ValueType::NegatableFloat(value.map(f64::abs), is_neg);
            }
            (ValueType::NegatableFloat(..), false) => {
                self._value = ValueType::Float(self._value.signed_float());
            }
            _ => (),
        }
    }
}

impl Node for ValueNode {
    /// Writes the value the way its original token was written.
    fn format(&self, tolerances: Tolerances) -> Formatted {
        if !self.value_changed(tolerances.rel_tol, tolerances.abs_tol) {
            let token = self._token.as_ref().map_or("", StrSpan::to_str);
            let padding = self
                ._padding
                .as_ref()
                .map(|padding| padding.lock().unwrap().format_from(0))
                .unwrap_or_default();
            return (format!("{token}{padding}"), None);
        }
        self.format_with(self.reverse_engineer(), tolerances)
    }
}

impl ValueNode {
    /// Writes the value with `formatter`, instead of the way its token was written.
    ///
    /// This applies even if the value is unchanged. The formatter's precision is a
    /// minimum: more digits are written if the value needs them.
    pub fn format_with(&self, mut formatter: ValueFormatter, tolerances: Tolerances) -> Formatted {
        // an unset value writes nothing, not even its padding
        if !self._value.has_value() {
            return (String::new(), None);
        }
        let value = self.format_value(&mut formatter, tolerances);
        self.pad(value, formatter.value_length)
    }

    /// Works out how the original token was formatted.
    fn reverse_engineer(&self) -> ValueFormatter {
        let mut formatter = ValueFormatter::default();
        let Some(token) = self._token.as_ref().map(StrSpan::to_str) else {
            return formatter;
        };
        formatter.value_length = token.chars().count();
        if let Some(padding) = &self._padding {
            let padding = padding.lock().unwrap();
            if padding.is_space(0) == Some(true) {
                formatter.value_length += padding.text(0).map_or(0, |text| text.chars().count());
            }
        }
        if matches!(self._value, ValueType::Str(_) | ValueType::EnumStr(_)) {
            return formatter;
        }
        let mut leading = token.len() - token.trim_start_matches(['0', '+', '-']).len();
        if token.starts_with(['+', '-']) {
            leading = leading.saturating_sub(1);
            if token.starts_with('+') {
                formatter.sign = Sign::Plus;
            } else if !self._never_pad {
                formatter.sign = Sign::Space;
            }
        }
        if leading > 0 {
            formatter.zero_padding = token.len();
        }
        if matches!(
            self._value,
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
        if let Some(value) = self._value.signed_int() {
            return integer(value);
        }
        let Some(value) = self._value.signed_float() else {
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

    /// Adds the padding after a changed value, keeping the original width if it fits.
    fn pad(&self, value: String, value_length: usize) -> Formatted {
        let mut ends_line = false;
        let mut space = "";
        let mut rest = String::new();
        let guard = self
            ._padding
            .as_ref()
            .map(|padding| padding.lock().unwrap());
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
                rest = padding.format_from(1);
            } else {
                rest = padding.format_from(0);
            }
        }
        let width = if self._never_pad { 0 } else { value_length };
        let text = format!("{value:<width$}{space}");
        let expanded = text.chars().count() > value_length && self._token.is_some() && !ends_line;
        let expansions = expanded.then(|| {
            vec![LineExpansion {
                og_value: self
                    ._token
                    .as_ref()
                    .map(StrSpan::to_string)
                    .unwrap_or_default(),
                new_value: value,
            }]
        });
        (text + &rest, expansions)
    }
}

#[cfg(test)]
mod test_str_span {
    use super::*;

    fn gen_long_str() -> Arc<str> {
        let long = "very very very long string";
        Arc::<str>::from(long)
    }

    #[test]
    fn test_span_init() {
        const START: usize = 5;
        const END: usize = 7;
        let str_ref = gen_long_str();
        let span = StrSpan::new(&str_ref, START, END);
        assert!(std::ptr::eq(str_ref.as_ref(), span.clone_ptr().as_ref()));
        assert_eq!(span.start(), START);
        assert_eq!(span.end(), END);
    }

    #[test]
    fn test_span_str() {
        const START: usize = 5;
        const END: usize = 7;
        let str_ref = gen_long_str();
        let span = StrSpan::new(&str_ref, START, END);
        let span_str = span.to_str();
        assert_eq!(&str_ref[START..END], span_str);
    }

    #[test]
    fn test_span_sub_slice() {
        const START: usize = 5;
        const END: usize = 12;
        const NEW_END: usize = 7;
        let str_ref = gen_long_str();
        let span = StrSpan::new(&str_ref, START, END);
        let span = span.sub_slice(START, NEW_END);
        assert_eq!(&str_ref[START..NEW_END], span.to_str());
    }

    #[test]
    fn test_span_string() {
        const START: usize = 5;
        const END: usize = 7;
        let str_ref = gen_long_str();
        let span = StrSpan::new(&str_ref, START, END);
        let span_str = span.to_string();
        assert_eq!(str_ref[START..END].to_string(), span_str);
    }
}

#[cfg(test)]
mod test_value_node {
    use super::*;

    fn gen_span(stuff: &str) -> StrSpan {
        StrSpan::new(&Arc::<str>::from(stuff), 0, stuff.len())
    }

    fn text(node: &ValueNode) -> String {
        node.format(Tolerances::default()).0
    }

    #[test]
    fn test_value_init() {
        let node =
            ValueNode::new_as_str(gen_span("hi"), Some(share(PaddingNode::default())), false);
    }

    #[test]
    fn test_new_as_str_getters() {
        let node =
            ValueNode::new_as_str(gen_span("hi"), Some(share(PaddingNode::default())), false);
        assert_eq!(node.get_value_as_str(), Some("hi"));
        assert_eq!(node.get_value_as_f64(), None);
        assert_eq!(node.get_value_as_i64(), None);
    }

    #[test]
    fn test_new_as_f64_getters() {
        let node =
            ValueNode::new_as_f64(gen_span("2.5"), Some(share(PaddingNode::default())), false)
                .unwrap();
        assert_eq!(node.get_value_as_f64(), Some(2.5));
        assert_eq!(node.get_value_as_str(), None);
        assert_eq!(node.get_value_as_i64(), None);
    }

    #[test]
    fn test_new_as_i64_getters() {
        let node =
            ValueNode::new_as_i64(gen_span("-7"), Some(share(PaddingNode::default())), false)
                .unwrap();
        assert_eq!(node.get_value_as_i64(), Some(-7));
        assert_eq!(node.get_value_as_f64(), None);
        assert_eq!(node.get_value_as_str(), None);
    }

    #[test]
    fn constructors_reject_bad_tokens() {
        let error = |token| {
            ValueNode::new_as_f64(gen_span(token), Some(share(PaddingNode::default())), false)
                .unwrap_err()
        };
        assert_eq!(error("abc"), ValueError::NotANumber("abc".to_string()));
        for token in ["inf", "-Infinity", "nan", "1e999"] {
            assert_eq!(error(token), ValueError::NotFinite, "{token}");
        }
        let error =
            ValueNode::new_as_i64(gen_span("1.5"), Some(share(PaddingNode::default())), false)
                .unwrap_err();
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
        let node = ValueNode::new_as_i64(gen_span("1"), None, false).unwrap();
        assert_eq!(node.format(Tolerances::default()).0, "1 ");
        let node = ValueNode::new_as_i64(gen_span("1"), None, true).unwrap();
        assert_eq!(node.format(Tolerances::default()).0, "1");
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
        let node = ValueNode::new_as_i64(gen_span("12"), None, true).unwrap();
        assert_eq!(node._token.as_ref().map(StrSpan::to_str), Some("12"));
        assert!(node._never_pad);
        assert!(node._padding.is_none());
    }

    #[test]
    fn test_new_from_value_has_no_token() {
        let node = ValueNode::new_from_value(ValueType::Int(Some(3)), None, false).unwrap();
        assert_eq!(node.get_value_as_i64(), Some(3));
        assert!(node._token.is_none());
        assert!(matches!(node._og_value, ValueType::Int(None)));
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
        let mut node =
            ValueNode::new_as_str(gen_span("hi"), Some(share(PaddingNode::default())), false);
        assert_eq!(
            node.set_value(ValueType::Str(Some("bye".to_string()))),
            Ok(())
        );
        assert_eq!(node.get_value_as_str(), Some("bye"));
        // original value is kept separately
        assert!(matches!(node._og_value, ValueType::Str(Some(ref s)) if s == "hi"));
    }

    #[test]
    fn test_set_value_rejects_type_change() {
        let mut node =
            ValueNode::new_as_str(gen_span("hi"), Some(share(PaddingNode::default())), false);
        assert_eq!(
            node.set_value(ValueType::Int(Some(3))),
            Err(ValueError::TypeChanged)
        );
        assert_eq!(node.get_value_as_str(), Some("hi"));
    }

    #[test]
    fn test_set_value_negatable_float_must_be_positive() {
        let mut node =
            ValueNode::new_as_f64(gen_span("-2.5"), Some(share(PaddingNode::default())), false)
                .unwrap();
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
        let mut node =
            ValueNode::new_as_str(gen_span("sO"), Some(share(PaddingNode::default())), false);
        assert!(!node.value_changed(1e-9, 0.0));
        node.set_value(ValueType::Str(Some("SO".to_string())))
            .unwrap();
        assert!(node.value_changed(1e-9, 0.0));
    }

    #[test]
    fn test_value_changed_enum_str_ignores_case() {
        let mut node =
            ValueNode::new_as_str(gen_span("sO"), Some(share(PaddingNode::default())), false);
        node.convert_to_enum_str();
        node.set_value(ValueType::EnumStr(Some("SO".to_string())))
            .unwrap();
        assert!(!node.value_changed(1e-9, 0.0));
        node.set_value(ValueType::EnumStr(Some("PZ".to_string())))
            .unwrap();
        assert!(node.value_changed(1e-9, 0.0));
    }

    #[test]
    fn test_value_changed_float_uses_tolerance() {
        let mut node =
            ValueNode::new_as_f64(gen_span("1.0"), Some(share(PaddingNode::default())), false)
                .unwrap();
        node.set_value(ValueType::Float(Some(1.0 + 1e-12))).unwrap();
        assert!(!node.value_changed(1e-9, 0.0));
        node.set_value(ValueType::Float(Some(1.001))).unwrap();
        assert!(node.value_changed(1e-9, 0.0));
    }

    #[test]
    fn test_value_changed_negatable_compares_sign() {
        let mut node =
            ValueNode::new_as_i64(gen_span("-5"), Some(share(PaddingNode::default())), false)
                .unwrap();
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
    fn test_convert_to_int_from_str_truncates() {
        let mut node =
            ValueNode::new_as_str(gen_span("1.5"), Some(share(PaddingNode::default())), false);
        node.convert_to_int();
        assert_eq!(node.get_value_as_i64(), Some(1));
    }

    #[test]
    fn test_convert_to_int_from_float_truncates_toward_zero() {
        let mut node =
            ValueNode::new_as_f64(gen_span("2.7"), Some(share(PaddingNode::default())), false)
                .unwrap();
        node.convert_to_int();
        assert_eq!(node.get_value_as_i64(), Some(2));

        let mut node =
            ValueNode::new_as_f64(gen_span("-2.7"), Some(share(PaddingNode::default())), false)
                .unwrap();
        node.convert_to_int();
        assert_eq!(node.get_value_as_i64(), Some(-2));
    }

    #[test]
    fn test_convert_to_int_noop_on_int() {
        let mut node =
            ValueNode::new_as_i64(gen_span("4"), Some(share(PaddingNode::default())), false)
                .unwrap();
        node.convert_to_int();
        assert_eq!(node.get_value_as_i64(), Some(4));
    }

    #[test]
    fn test_negatable_id_round_trip() {
        let mut node =
            ValueNode::new_as_i64(gen_span("-5"), Some(share(PaddingNode::default())), false)
                .unwrap();
        node.set_is_negatable_id(true);
        assert!(matches!(node._value, ValueType::NegatableId(Some(5), true)));
        node.set_is_negatable_id(false);
        assert_eq!(node.get_value_as_i64(), Some(-5));
    }

    #[test]
    fn test_negatable_id_getter_returns_magnitude() {
        // sign is held separately on purpose; the getter is always positive
        let mut node =
            ValueNode::new_as_i64(gen_span("-5"), Some(share(PaddingNode::default())), false)
                .unwrap();
        node.set_is_negatable_id(true);
        assert_eq!(node.get_value_as_i64(), Some(5));
    }

    #[test]
    fn test_negatable_id_ignores_positive_without_flag() {
        let mut node =
            ValueNode::new_as_i64(gen_span("5"), Some(share(PaddingNode::default())), false)
                .unwrap();
        node.set_is_negatable_id(false);
        assert!(matches!(node._value, ValueType::Int(Some(5))));
    }

    #[test]
    fn test_negatable_float_round_trip() {
        let mut node =
            ValueNode::new_as_f64(gen_span("-2.5"), Some(share(PaddingNode::default())), false)
                .unwrap();
        node.set_is_negatable_float(true);
        assert!(matches!(node._value, ValueType::NegatableFloat(Some(v), true) if v == 2.5));
        node.set_is_negatable_float(false);
        assert!(matches!(node._value, ValueType::Float(Some(v)) if v == -2.5));
    }

    #[test]
    fn test_format_str() {
        let node =
            ValueNode::new_as_str(gen_span("hi"), Some(share(PaddingNode::default())), false);
        assert_eq!(text(&node), "hi");
    }

    #[test]
    fn test_format_int() {
        let node =
            ValueNode::new_as_i64(gen_span("42"), Some(share(PaddingNode::default())), false)
                .unwrap();
        assert_eq!(text(&node), "42");
    }

    #[test]
    fn test_format_negatable_id() {
        let mut node =
            ValueNode::new_as_i64(gen_span("-5"), Some(share(PaddingNode::default())), false)
                .unwrap();
        node.set_is_negatable_id(true);
        assert_eq!(text(&node), "-5");
    }

    #[test]
    fn test_jump_has_type_but_no_value() {
        for token in ["j", "J"] {
            let node =
                ValueNode::new_as_f64(gen_span(token), Some(share(PaddingNode::default())), false)
                    .unwrap();
            assert!(matches!(node._value, ValueType::Float(None)));
            assert_eq!(node._token.as_ref().map(StrSpan::to_str), Some(token));
        }
        let node = ValueNode::new_as_i64(gen_span("j"), Some(share(PaddingNode::default())), false)
            .unwrap();
        assert!(matches!(node._value, ValueType::Int(None)));
    }

    #[test]
    fn test_set_value_on_jump() {
        let mut node =
            ValueNode::new_as_i64(gen_span("j"), Some(share(PaddingNode::default())), false)
                .unwrap();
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
        let mut node = ValueNode::new_as_i64(gen_span("j"), None, true).unwrap();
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

    fn gen_span(stuff: &str) -> StrSpan {
        StrSpan::new(&Arc::<str>::from(stuff), 0, stuff.len())
    }

    fn padding(parts: &[&str]) -> Shared<PaddingNode> {
        let mut padding = PaddingNode::new(parts[0]);
        for part in &parts[1..] {
            padding.append(part);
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
        ValueNode::new_as_i64(gen_span("1"), Some(share(PaddingNode::default())), false).unwrap(),
        ValueType::Int(Some(5)),
        "5",
        false
    );
    format_case!(
        negatable_id_same_width,
        {
            let mut node =
                ValueNode::new_as_i64(gen_span("1"), Some(share(PaddingNode::default())), false)
                    .unwrap();
            node.set_is_negatable_id(true);
            node
        },
        ValueType::NegatableId(Some(5), false),
        "5",
        false
    );
    format_case!(
        int_sign_space,
        ValueNode::new_as_i64(gen_span("-1"), Some(share(PaddingNode::default())), false).unwrap(),
        ValueType::Int(Some(2)),
        " 2",
        false
    );
    format_case!(
        negatable_id_sign_space,
        {
            let mut node =
                ValueNode::new_as_i64(gen_span("-1"), Some(share(PaddingNode::default())), false)
                    .unwrap();
            node.set_is_negatable_id(true);
            node
        },
        ValueType::NegatableId(Some(2), false),
        " 2",
        false
    );
    format_case!(
        int_negative,
        ValueNode::new_as_i64(gen_span("-1"), Some(share(PaddingNode::default())), false).unwrap(),
        ValueType::Int(Some(-2)),
        "-2",
        false
    );
    format_case!(
        negatable_id_negative,
        {
            let mut node =
                ValueNode::new_as_i64(gen_span("-1"), Some(share(PaddingNode::default())), false)
                    .unwrap();
            node.set_is_negatable_id(true);
            node
        },
        ValueType::NegatableId(Some(2), true),
        "-2",
        false
    );
    format_case!(
        int_plus,
        ValueNode::new_as_i64(gen_span("+1"), Some(share(PaddingNode::default())), false).unwrap(),
        ValueType::Int(Some(5)),
        "+5",
        false
    );
    format_case!(
        negatable_id_plus,
        {
            let mut node =
                ValueNode::new_as_i64(gen_span("+1"), Some(share(PaddingNode::default())), false)
                    .unwrap();
            node.set_is_negatable_id(true);
            node
        },
        ValueType::NegatableId(Some(5), false),
        "+5",
        false
    );
    format_case!(
        int_zero_padded,
        ValueNode::new_as_i64(gen_span("0001"), Some(share(PaddingNode::default())), false)
            .unwrap(),
        ValueType::Int(Some(5)),
        "0005",
        false
    );
    format_case!(
        negatable_id_zero_padded,
        {
            let mut node =
                ValueNode::new_as_i64(gen_span("0001"), Some(share(PaddingNode::default())), false)
                    .unwrap();
            node.set_is_negatable_id(true);
            node
        },
        ValueType::NegatableId(Some(5), false),
        "0005",
        false
    );
    format_case!(
        int_jump,
        ValueNode::new_as_i64(gen_span("j"), Some(share(PaddingNode::default())), false).unwrap(),
        ValueType::Int(Some(5)),
        "5 ",
        false
    );
    format_case!(
        negatable_id_jump,
        {
            let mut node =
                ValueNode::new_as_i64(gen_span("j"), Some(share(PaddingNode::default())), false)
                    .unwrap();
            node.set_is_negatable_id(true);
            node
        },
        ValueType::NegatableId(Some(5), false),
        "5 ",
        false
    );
    format_case!(
        int_padding_one_space,
        ValueNode::new_as_i64(gen_span("1"), Some(padding(&[" "])), false).unwrap(),
        ValueType::Int(Some(10)),
        "10 ",
        true
    );
    format_case!(
        int_padding_two_spaces,
        ValueNode::new_as_i64(gen_span("1"), Some(padding(&["  "])), false).unwrap(),
        ValueType::Int(Some(10)),
        "10 ",
        false
    );
    format_case!(
        int_padding_newline,
        ValueNode::new_as_i64(gen_span("1"), Some(padding(&["\n"])), false).unwrap(),
        ValueType::Int(Some(10)),
        "10\n",
        false
    );
    format_case!(
        int_padding_comment_line,
        ValueNode::new_as_i64(gen_span("1"), Some(padding(&[" ", "\n", "c hi"])), false).unwrap(),
        ValueType::Int(Some(10)),
        "10\nc hi",
        false
    );
    format_case!(
        int_padding_comment_line_long,
        ValueNode::new_as_i64(gen_span("1"), Some(padding(&[" ", "\n", "c hi"])), false).unwrap(),
        ValueType::Int(Some(100)),
        "100\nc hi",
        false
    );
    format_case!(
        int_padding_space_newline,
        ValueNode::new_as_i64(gen_span("1"), Some(padding(&["  ", "\n"])), false).unwrap(),
        ValueType::Int(Some(10)),
        "10 \n",
        false
    );
    format_case!(
        float_unchanged,
        ValueNode::new_as_f64(gen_span("1.23"), Some(share(PaddingNode::default())), false)
            .unwrap(),
        ValueType::Float(Some(1.23)),
        "1.23",
        false
    );
    format_case!(
        float_same_width,
        ValueNode::new_as_f64(gen_span("1.23"), Some(share(PaddingNode::default())), false)
            .unwrap(),
        ValueType::Float(Some(4.56)),
        "4.56",
        false
    );
    format_case!(
        float_no_decimal_point,
        ValueNode::new_as_f64(gen_span("1"), Some(share(PaddingNode::default())), false).unwrap(),
        ValueType::Float(Some(1.5)),
        "1.5",
        true
    );
    format_case!(
        float_more_decimals,
        ValueNode::new_as_f64(gen_span("1.0"), Some(share(PaddingNode::default())), false).unwrap(),
        ValueType::Float(Some(1.05)),
        "1.05",
        true
    );
    format_case!(
        float_more_decimals_again,
        ValueNode::new_as_f64(gen_span("1.0"), Some(share(PaddingNode::default())), false).unwrap(),
        ValueType::Float(Some(1.056)),
        "1.056",
        true
    );
    format_case!(
        float_sign_space,
        ValueNode::new_as_f64(
            gen_span("-1.23"),
            Some(share(PaddingNode::default())),
            false
        )
        .unwrap(),
        ValueType::Float(Some(4.56)),
        " 4.56",
        false
    );
    format_case!(
        float_scientific,
        ValueNode::new_as_f64(
            gen_span("1.0e-2"),
            Some(share(PaddingNode::default())),
            false
        )
        .unwrap(),
        ValueType::Float(Some(2.0)),
        "2.0e+0",
        false
    );
    format_case!(
        float_scientific_longer,
        ValueNode::new_as_f64(
            gen_span("1.0e-2"),
            Some(share(PaddingNode::default())),
            false
        )
        .unwrap(),
        ValueType::Float(Some(1.01e-3)),
        "1.01e-3",
        true
    );
    format_case!(
        float_fortran,
        ValueNode::new_as_f64(
            gen_span("1.602-19"),
            Some(share(PaddingNode::default())),
            false
        )
        .unwrap(),
        ValueType::Float(Some(6.02e23)),
        "6.020+23",
        false
    );
    format_case!(
        float_fortran_exponent_zeros,
        ValueNode::new_as_f64(
            gen_span("1.602-0019"),
            Some(share(PaddingNode::default())),
            false
        )
        .unwrap(),
        ValueType::Float(Some(6.02e23)),
        "6.020+0023",
        false
    );
    format_case!(
        float_jump,
        ValueNode::new_as_f64(gen_span("j"), Some(share(PaddingNode::default())), false).unwrap(),
        ValueType::Float(Some(5.4)),
        "5.4 ",
        true
    );
    format_case!(
        float_stays_int,
        ValueNode::new_as_f64(gen_span("1"), Some(share(PaddingNode::default())), false).unwrap(),
        ValueType::Float(Some(2.0)),
        "2",
        false
    );
    format_case!(
        float_zero,
        ValueNode::new_as_f64(gen_span("0.5"), Some(share(PaddingNode::default())), false).unwrap(),
        ValueType::Float(Some(0.0)),
        "0.0",
        false
    );
    format_case!(
        float_negative_scientific_to_positive,
        ValueNode::new_as_f64(
            gen_span("-1.0e-2"),
            Some(share(PaddingNode::default())),
            false
        )
        .unwrap(),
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
        ValueNode::new_as_f64(gen_span("1.0"), Some(padding(&[" "])), false).unwrap(),
        ValueType::Float(Some(10.0)),
        "10.0 ",
        true
    );
    format_case!(
        str_padding_one_space,
        ValueNode::new_as_str(gen_span("hi"), Some(padding(&[" "])), false),
        ValueType::Str(Some("foo".to_string())),
        "foo ",
        true
    );
    format_case!(
        float_padding_two_spaces,
        ValueNode::new_as_f64(gen_span("1.0"), Some(padding(&["  "])), false).unwrap(),
        ValueType::Float(Some(10.0)),
        "10.0 ",
        false
    );
    format_case!(
        str_padding_two_spaces,
        ValueNode::new_as_str(gen_span("hi"), Some(padding(&["  "])), false),
        ValueType::Str(Some("foo".to_string())),
        "foo ",
        false
    );
    format_case!(
        float_padding_newline,
        ValueNode::new_as_f64(gen_span("1.0"), Some(padding(&["\n"])), false).unwrap(),
        ValueType::Float(Some(10.0)),
        "10.0\n",
        false
    );
    format_case!(
        str_padding_newline,
        ValueNode::new_as_str(gen_span("hi"), Some(padding(&["\n"])), false),
        ValueType::Str(Some("foo".to_string())),
        "foo\n",
        false
    );
    format_case!(
        float_padding_comment_line,
        ValueNode::new_as_f64(gen_span("1.0"), Some(padding(&[" ", "\n", "c hi"])), false).unwrap(),
        ValueType::Float(Some(10.0)),
        "10.0\nc hi",
        false
    );
    format_case!(
        str_padding_comment_line,
        ValueNode::new_as_str(gen_span("hi"), Some(padding(&[" ", "\n", "c hi"])), false),
        ValueType::Str(Some("foo".to_string())),
        "foo\nc hi",
        false
    );
    format_case!(
        float_padding_space_newline,
        ValueNode::new_as_f64(gen_span("1.0"), Some(padding(&["  ", "\n"])), false).unwrap(),
        ValueType::Float(Some(10.0)),
        "10.0 \n",
        false
    );
    format_case!(
        str_padding_space_newline,
        ValueNode::new_as_str(gen_span("hi"), Some(padding(&["  ", "\n"])), false),
        ValueType::Str(Some("foo".to_string())),
        "foo \n",
        false
    );
    format_case!(
        str_longer,
        ValueNode::new_as_str(gen_span("hi"), Some(share(PaddingNode::default())), false),
        ValueType::Str(Some("foo".to_string())),
        "foo",
        true
    );
    format_case!(
        str_cleared,
        ValueNode::new_as_str(gen_span("hi"), Some(share(PaddingNode::default())), false),
        ValueType::Str(None),
        "",
        false
    );
    format_case!(
        int_enum,
        ValueNode::new_as_i64(gen_span("1"), Some(share(PaddingNode::default())), false).unwrap(),
        ValueType::Int(Some(2)),
        "2",
        false
    );
    format_case!(
        str_enum,
        {
            let mut node =
                ValueNode::new_as_str(gen_span("p"), Some(share(PaddingNode::default())), false);
            node.convert_to_enum_str();
            node
        },
        ValueType::EnumStr(Some("PZ".to_string())),
        "PZ",
        true
    );

    #[test]
    fn precision_does_not_carry_over() {
        let mut node =
            ValueNode::new_as_f64(gen_span("1.0"), Some(share(PaddingNode::default())), false)
                .unwrap();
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
            ValueNode::new_as_f64(gen_span("1.5"), Some(share(PaddingNode::default())), false)
                .unwrap();
        let (text, _) = node.format_with(fixed_formatter(3), Tolerances::default());
        assert_eq!(text.trim_end(), "+1.500");
        assert_eq!(node.format(Tolerances::default()).0, "1.5");
    }

    #[test]
    fn format_with_never_truncates() {
        let node = ValueNode::new_as_f64(
            gen_span("1.2345"),
            Some(share(PaddingNode::default())),
            false,
        )
        .unwrap();
        let (text, _) = node.format_with(fixed_formatter(1), Tolerances::default());
        assert_eq!(text.trim_end(), "+1.2345");
    }

    #[test]
    fn float_noise_is_rounded_off() {
        let mut node =
            ValueNode::new_as_f64(gen_span("1.0"), Some(share(PaddingNode::default())), false)
                .unwrap();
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
        ValueNode::new_as_f64(
            gen_span("1.0E-2"),
            Some(share(PaddingNode::default())),
            false
        )
        .unwrap(),
        ValueType::Float(Some(2.0)),
        "2.0E+0",
        false
    );
    format_case!(
        float_uppercase_negative_exponent,
        ValueNode::new_as_f64(
            gen_span("1.5E+3"),
            Some(share(PaddingNode::default())),
            false
        )
        .unwrap(),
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
            ValueType::Str(Some("a".to_string())),
            ValueType::EnumStr(Some("a".to_string())),
        ] {
            let node = ValueNode::new_from_value(value.clone(), None, false).unwrap();
            assert!(!node._og_value.has_value());
            assert_eq!(
                std::mem::discriminant(&node._og_value),
                std::mem::discriminant(&value)
            );
        }
    }

    #[test]
    fn set_value_rejects_non_finite_numbers() {
        let mut float =
            ValueNode::new_as_f64(gen_span("1.0"), Some(share(PaddingNode::default())), false)
                .unwrap();
        let mut negatable =
            ValueNode::new_as_f64(gen_span("1.0"), Some(share(PaddingNode::default())), false)
                .unwrap();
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
