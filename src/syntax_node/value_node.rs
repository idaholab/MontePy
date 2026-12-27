use crate::syntax_node::padding_node::PaddingNode;
use crate::syntax_node::syntax_node::Node;
use serde::{Deserialize, Serialize};
use std::fmt;
use std::sync::Arc;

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

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum SetValueError {
    /// The new value is a different `ValueType` variant than the current one.
    TypeChanged,
    /// A negatable value holds its sign in its flag, so the number must be positive.
    NegativeMagnitude,
}

impl fmt::Display for SetValueError {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        f.write_str(match self {
            SetValueError::TypeChanged => "the type of a value can't be changed",
            SetValueError::NegativeMagnitude => "a negatable value must be positive",
        })
    }
}

impl std::error::Error for SetValueError {}

/// The same test as Python's `math.isclose`.
fn is_close(a: f64, b: f64, rel_tol: f64, abs_tol: f64) -> bool {
    a == b || (a - b).abs() <= (rel_tol * a.abs().max(b.abs())).max(abs_tol)
}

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
    pub zero_padding: usize,   // int and float
    pub sign: Sign,            // int and float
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
    _token: Option<StrSpan>,     // None for nodes made from scratch
    _og_value: ValueType,        // has no value for nodes made from scratch
    _formatter: Option<ValueFormatter>,
    _padding: Option<PaddingNode>,
    _never_pad: bool,
}

impl ValueNode {
    // TODO: a jump (`j`) is kept as text here, where Python gives it no value.
    // Numeric constructors already treat it as unset.
    pub fn new_as_str(token: StrSpan, padding: Option<PaddingNode>, never_pad: bool) -> Self {
        Self {
            _value: ValueType::Str(Some(token.to_string())),
            // copied to avoid pointer to something mutable
            _og_value: ValueType::Str(Some(token.to_string())),
            _token: Some(token),
            _padding: padding,
            _formatter: None,
            _never_pad: never_pad,
        }
    }

    pub fn new_as_f64(token: StrSpan, padding: Option<PaddingNode>, never_pad: bool) -> Self {
        let flt_value = (!Self::is_jump(&token)).then(|| {
            token.to_str().parse::<f64>().unwrap_or_else(|_| {
                panic!(
                    "Given value: {}, can't be interpreted as a number",
                    token.to_str()
                )
            })
        });
        Self {
            _value: ValueType::Float(flt_value),
            _og_value: ValueType::Float(flt_value),
            _token: Some(token),
            _padding: padding,
            _formatter: None,
            _never_pad: never_pad,
        }
    }

    pub fn new_as_i64(token: StrSpan, padding: Option<PaddingNode>, never_pad: bool) -> Self {
        let int_value = (!Self::is_jump(&token)).then(|| {
            token.to_str().parse::<i64>().unwrap_or_else(|_| {
                panic!(
                    "Given value: {}, can't be interpreted as an integer",
                    token.to_str()
                )
            })
        });
        Self {
            _value: ValueType::Int(int_value),
            _og_value: ValueType::Int(int_value),
            _token: Some(token),
            _padding: padding,
            _formatter: None,
            _never_pad: never_pad,
        }
    }

    fn is_jump(token: &StrSpan) -> bool {
        token.to_str().eq_ignore_ascii_case("j")
    }

    /// Makes a node from scratch, with no original token.
    pub fn new_from_value(value: ValueType, padding: Option<PaddingNode>, never_pad: bool) -> Self {
        Self {
            _og_value: value.emptied(),
            _value: value,
            _token: None,
            _padding: padding,
            _formatter: None,
            _never_pad: never_pad,
        }
    }

    pub fn set_value(&mut self, value: ValueType) -> Result<(), SetValueError> {
        if std::mem::discriminant(&self._value) != std::mem::discriminant(&value) {
            return Err(SetValueError::TypeChanged);
        }
        if let ValueType::NegatableFloat(Some(magnitude), _) = value {
            if magnitude < 0.0 {
                return Err(SetValueError::NegativeMagnitude);
            }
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
            let flt_value = str_value.as_ref().map(|value| value.parse::<f64>().unwrap());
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
    fn format(&self) -> String {
        let value = match &self._value {
            ValueType::Str(value) | ValueType::EnumStr(value) => value.clone(),
            ValueType::Float(value) => value.map(|value| self.format_float(value)),
            ValueType::NegatableFloat(..) => self
                ._value
                .signed_float()
                .map(|value| self.format_float(value)),
            ValueType::Int(_) | ValueType::NegatableId(..) => {
                self._value.signed_int().map(|value| value.to_string())
            }
        };
        // an unset value writes nothing, not even its padding
        let Some(value) = value else {
            return String::new();
        };
        let padding = self._padding.as_ref().map(Node::format).unwrap_or_default();
        format!("{value}{padding}")
    }
}

impl ValueNode {
    fn format_float(&self, value: f64) -> String {
        "".to_string()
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

    #[test]
    fn test_value_init() {
        let node = ValueNode::new_as_str(gen_span("hi"), None, false);
    }

    #[test]
    fn test_new_as_str_getters() {
        let node = ValueNode::new_as_str(gen_span("hi"), None, false);
        assert_eq!(node.get_value_as_str(), Some("hi"));
        assert_eq!(node.get_value_as_f64(), None);
        assert_eq!(node.get_value_as_i64(), None);
    }

    #[test]
    fn test_new_as_f64_getters() {
        let node = ValueNode::new_as_f64(gen_span("2.5"), None, false);
        assert_eq!(node.get_value_as_f64(), Some(2.5));
        assert_eq!(node.get_value_as_str(), None);
        assert_eq!(node.get_value_as_i64(), None);
    }

    #[test]
    fn test_new_as_i64_getters() {
        let node = ValueNode::new_as_i64(gen_span("-7"), None, false);
        assert_eq!(node.get_value_as_i64(), Some(-7));
        assert_eq!(node.get_value_as_f64(), None);
        assert_eq!(node.get_value_as_str(), None);
    }

    #[test]
    #[should_panic(expected = "Given value: abc, can't be interpreted as a number")]
    fn test_new_as_f64_bad_token_panics_with_token() {
        let _ = ValueNode::new_as_f64(gen_span("abc"), None, false);
    }

    #[test]
    #[should_panic(expected = "Given value: 1.5, can't be interpreted as an integer")]
    fn test_new_as_i64_bad_token_panics_with_token() {
        let _ = ValueNode::new_as_i64(gen_span("1.5"), None, false);
    }

    #[test]
    fn test_new_keeps_token_and_never_pad() {
        let node = ValueNode::new_as_i64(gen_span("12"), None, true);
        assert_eq!(node._token.as_ref().map(StrSpan::to_str), Some("12"));
        assert!(node._never_pad);
        assert!(node._padding.is_none());
        assert!(node._formatter.is_none());
    }

    #[test]
    fn test_new_from_value_has_no_token() {
        let node = ValueNode::new_from_value(ValueType::Int(Some(3)), None, false);
        assert_eq!(node.get_value_as_i64(), Some(3));
        assert!(node._token.is_none());
        assert!(matches!(node._og_value, ValueType::Int(None)));
        assert!(node._formatter.is_none());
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
        let mut node = ValueNode::new_as_str(gen_span("hi"), None, false);
        assert_eq!(node.set_value(ValueType::Str(Some("bye".to_string()))), Ok(()));
        assert_eq!(node.get_value_as_str(), Some("bye"));
        // original value is kept separately
        assert!(matches!(node._og_value, ValueType::Str(Some(ref s)) if s == "hi"));
    }

    #[test]
    fn test_set_value_rejects_type_change() {
        let mut node = ValueNode::new_as_str(gen_span("hi"), None, false);
        assert_eq!(node.set_value(ValueType::Int(Some(3))), Err(SetValueError::TypeChanged));
        assert_eq!(node.get_value_as_str(), Some("hi"));
    }

    #[test]
    fn test_set_value_negatable_float_must_be_positive() {
        let mut node = ValueNode::new_as_f64(gen_span("-2.5"), None, false);
        node.set_is_negatable_float(true);
        assert_eq!(
            node.set_value(ValueType::NegatableFloat(Some(-1.0), false)),
            Err(SetValueError::NegativeMagnitude)
        );
        assert_eq!(node.set_value(ValueType::Float(Some(1.0))), Err(SetValueError::TypeChanged));
        assert_eq!(node.set_value(ValueType::NegatableFloat(Some(1.0), false)), Ok(()));
        assert_eq!(node.get_value_as_f64(), Some(1.0));
    }

    #[test]
    fn test_value_changed_str_is_case_sensitive() {
        let mut node = ValueNode::new_as_str(gen_span("sO"), None, false);
        assert!(!node.value_changed(1e-9, 0.0));
        node.set_value(ValueType::Str(Some("SO".to_string()))).unwrap();
        assert!(node.value_changed(1e-9, 0.0));
    }

    #[test]
    fn test_value_changed_enum_str_ignores_case() {
        let mut node = ValueNode::new_as_str(gen_span("sO"), None, false);
        node.convert_to_enum_str();
        node.set_value(ValueType::EnumStr(Some("SO".to_string()))).unwrap();
        assert!(!node.value_changed(1e-9, 0.0));
        node.set_value(ValueType::EnumStr(Some("PZ".to_string()))).unwrap();
        assert!(node.value_changed(1e-9, 0.0));
    }

    #[test]
    fn test_value_changed_float_uses_tolerance() {
        let mut node = ValueNode::new_as_f64(gen_span("1.0"), None, false);
        node.set_value(ValueType::Float(Some(1.0 + 1e-12))).unwrap();
        assert!(!node.value_changed(1e-9, 0.0));
        node.set_value(ValueType::Float(Some(1.001))).unwrap();
        assert!(node.value_changed(1e-9, 0.0));
    }

    #[test]
    fn test_value_changed_negatable_compares_sign() {
        let mut node = ValueNode::new_as_i64(gen_span("-5"), None, false);
        node.set_is_negatable_id(true);
        assert!(!node.value_changed(1e-9, 0.0));
        node.set_value(ValueType::NegatableId(Some(5), false)).unwrap();
        assert!(node.value_changed(1e-9, 0.0));
    }

    #[test]
    fn test_value_changed_from_scratch() {
        let node = ValueNode::new_from_value(ValueType::Int(Some(3)), None, false);
        assert!(node.value_changed(1e-9, 0.0));
    }

    #[test]
    fn test_convert_to_int_from_str_truncates() {
        let mut node = ValueNode::new_as_str(gen_span("1.5"), None, false);
        node.convert_to_int();
        assert_eq!(node.get_value_as_i64(), Some(1));
    }

    #[test]
    fn test_convert_to_int_from_float_truncates_toward_zero() {
        let mut node = ValueNode::new_as_f64(gen_span("2.7"), None, false);
        node.convert_to_int();
        assert_eq!(node.get_value_as_i64(), Some(2));

        let mut node = ValueNode::new_as_f64(gen_span("-2.7"), None, false);
        node.convert_to_int();
        assert_eq!(node.get_value_as_i64(), Some(-2));
    }

    #[test]
    fn test_convert_to_int_noop_on_int() {
        let mut node = ValueNode::new_as_i64(gen_span("4"), None, false);
        node.convert_to_int();
        assert_eq!(node.get_value_as_i64(), Some(4));
    }

    #[test]
    fn test_negatable_id_round_trip() {
        let mut node = ValueNode::new_as_i64(gen_span("-5"), None, false);
        node.set_is_negatable_id(true);
        assert!(matches!(node._value, ValueType::NegatableId(Some(5), true)));
        node.set_is_negatable_id(false);
        assert_eq!(node.get_value_as_i64(), Some(-5));
    }

    #[test]
    fn test_negatable_id_getter_returns_magnitude() {
        // sign is held separately on purpose; the getter is always positive
        let mut node = ValueNode::new_as_i64(gen_span("-5"), None, false);
        node.set_is_negatable_id(true);
        assert_eq!(node.get_value_as_i64(), Some(5));
    }

    #[test]
    fn test_negatable_id_ignores_positive_without_flag() {
        let mut node = ValueNode::new_as_i64(gen_span("5"), None, false);
        node.set_is_negatable_id(false);
        assert!(matches!(node._value, ValueType::Int(Some(5))));
    }

    #[test]
    fn test_negatable_float_round_trip() {
        let mut node = ValueNode::new_as_f64(gen_span("-2.5"), None, false);
        node.set_is_negatable_float(true);
        assert!(matches!(node._value, ValueType::NegatableFloat(Some(v), true) if v == 2.5));
        node.set_is_negatable_float(false);
        assert!(matches!(node._value, ValueType::Float(Some(v)) if v == -2.5));
    }

    #[test]
    fn test_format_str() {
        let node = ValueNode::new_as_str(gen_span("hi"), None, false);
        assert_eq!(node.format(), "hi");
    }

    #[test]
    fn test_format_int() {
        let node = ValueNode::new_as_i64(gen_span("42"), None, false);
        assert_eq!(node.format(), "42");
    }

    #[test]
    fn test_format_negatable_id() {
        let mut node = ValueNode::new_as_i64(gen_span("-5"), None, false);
        node.set_is_negatable_id(true);
        assert_eq!(node.format(), "-5");
    }

    #[test]
    fn test_jump_has_type_but_no_value() {
        for token in ["j", "J"] {
            let node = ValueNode::new_as_f64(gen_span(token), None, false);
            assert!(matches!(node._value, ValueType::Float(None)));
            assert_eq!(node._token.as_ref().map(StrSpan::to_str), Some(token));
        }
        let node = ValueNode::new_as_i64(gen_span("j"), None, false);
        assert!(matches!(node._value, ValueType::Int(None)));
    }

    #[test]
    fn test_set_value_on_jump() {
        let mut node = ValueNode::new_as_i64(gen_span("j"), None, false);
        assert_eq!(node.set_value(ValueType::Float(Some(1.0))), Err(SetValueError::TypeChanged));
        assert_eq!(node.set_value(ValueType::Int(Some(5))), Ok(()));
        assert!(node.value_changed(1e-9, 0.0));
        assert_eq!(node.format(), "5");
    }

    #[test]
    fn test_unset_value_formats_as_nothing() {
        let node = ValueNode::new_from_value(ValueType::Int(None), None, false);
        assert_eq!(node.format(), "");
    }
}
