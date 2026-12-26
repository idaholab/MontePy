use crate::syntax_node::padding_node::PaddingNode;
use crate::syntax_node::syntax_node::Node;
use serde::{Deserialize, Serialize};
use std::sync::Arc;

#[derive(Clone, Debug, Serialize, Deserialize)]
enum ValueType {
    Int(i64),
    Float(f64),
    NegatableId(u64, bool),
    NegatableFloat(f64, bool),
    Str(String),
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
    Plus,
    #[default]
    Blank,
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
    pub divider: char,
    pub exponent_length: usize,
    pub exponent_zero_pad: usize,
    pub as_int: bool,
    pub is_scientific: bool,
}

#[derive(Clone, Debug, Serialize, Deserialize)]
pub struct ValueNode {
    _value: ValueType,
    _token: StrSpan,
    _og_value: ValueType,
    _formatter: Option<ValueFormatter>,
    _padding: Option<PaddingNode>,
    _never_pad: bool,
}

impl ValueNode {
    pub fn new_as_str(token: StrSpan, padding: Option<PaddingNode>, never_pad: bool) -> Self {
        Self {
            _value: ValueType::Str(token.to_string()),
            // copied to avoid pointer to something mutable
            _og_value: ValueType::Str(token.to_string()),
            _token: token,
            _padding: padding,
            _formatter: None,
            _never_pad: never_pad,
        }
    }

    pub fn new_as_f64(token: StrSpan, padding: Option<PaddingNode>, never_pad: bool) -> Self {
        let flt_value = token.to_str().parse::<f64>().unwrap_or_else(|_| {
            panic!(
                "Given value: {}, can't be interpreted as a number",
                token.to_str()
            )
        });
        Self {
            _value: ValueType::Float(flt_value),
            _og_value: ValueType::Float(flt_value),
            _token: token,
            _padding: padding,
            _formatter: None,
            _never_pad: never_pad,
        }
    }

    pub fn new_as_i64(token: StrSpan, padding: Option<PaddingNode>, never_pad: bool) -> Self {
        let int_value = token.to_str().parse::<i64>().unwrap_or_else(|_| {
            panic!(
                "Given value: {}, can't be interpreted as an integer",
                token.to_str()
            )
        });
        Self {
            _value: ValueType::Int(int_value),
            _og_value: ValueType::Int(int_value),
            _token: token,
            _padding: padding,
            _formatter: None,
            _never_pad: never_pad,
        }
    }

    pub fn set_value(&mut self, value: ValueType) {
        self._value = value;
    }

    pub fn get_value_as_str(&self) -> Option<&str> {
        match self._value {
            ValueType::Str(ref str_val) => Some(str_val),
            _ => None,
        }
    }

    pub fn get_value_as_f64(&self) -> Option<f64> {
        match self._value {
            ValueType::Float(flt_value) => Some(flt_value),
            ValueType::NegatableFloat(flt_value, _) => Some(flt_value),
            _ => None,
        }
    }

    pub fn get_value_as_i64(&self) -> Option<i64> {
        match self._value {
            ValueType::Int(int_value) => Some(int_value),
            ValueType::NegatableId(int_value, _) => Some(int_value as i64),
            _ => None,
        }
    }

    pub fn convert_to_int(&mut self) {
        if let ValueType::Str(str_value) = &self._value {
            let flt_value = str_value.parse::<f64>().unwrap();
            self._value = ValueType::Float(flt_value);
        }
        if let ValueType::Float(flt_value) = self._value {
            let int_value = flt_value as i64;
            self._value = ValueType::Int(int_value);
        }
    }

    pub fn set_is_negatable_id(&mut self, set_neg: bool) {
        match (&self._value, set_neg) {
            (ValueType::Int(int_value), true) => {
                let is_neg = *int_value < 0;
                self._value = ValueType::NegatableId(int_value.abs() as u64, is_neg);
            }
            (ValueType::NegatableId(int_value, is_neg), false) => {
                let mult = if *is_neg { -1 } else { 1 };
                self._value = ValueType::Int(mult * *int_value as i64);
            }
            _ => (),
        }
    }

    pub fn set_is_negatable_float(&mut self, set_neg: bool) {
        match (&self._value, set_neg) {
            (ValueType::Float(flt_value), true) => {
                let is_neg = *flt_value < 0.0;
                self._value = ValueType::NegatableFloat(flt_value.abs(), is_neg);
            }
            (ValueType::NegatableFloat(flt_value, is_neg), false) => {
                let mult = if *is_neg { -1.0 } else { 1.0 };
                self._value = ValueType::Float(mult * *flt_value);
            }
            _ => (),
        }
    }
}

impl Node for ValueNode {
    fn format(&self) -> String {
        let pad_str = if let Some(ref pad) = self._padding {
            pad.format()
        } else { "".to_string() };
        let value = match self._value {
            ValueType::Str(ref str_value) => str_value.to_string(),
            ValueType::Int(int_value) => format!("{}", int_value),
            ValueType::Float(float_value) => self.format_float(float_value),
            ValueType::NegatableId(int_value, is_neg) => {
                let mult = if is_neg { -1 } else { 1 };
                format!("{}", int_value as i64 * mult)
            }
            ValueType::NegatableFloat(float_value, is_neg) => {
                let mult = if is_neg { -1.0 } else { 1.0 };
                self.format_float(float_value * mult)
            }
        };
        format!("{}{}", value, pad_str)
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
        assert_eq!(node._token.to_str(), "12");
        assert!(node._never_pad);
        assert!(node._padding.is_none());
        assert!(node._formatter.is_none());
    }

    #[test]
    fn test_set_value() {
        let mut node = ValueNode::new_as_str(gen_span("hi"), None, false);
        node.set_value(ValueType::Int(3));
        assert_eq!(node.get_value_as_i64(), Some(3));
        assert_eq!(node.get_value_as_str(), None);
        // original value is kept separately
        assert!(matches!(node._og_value, ValueType::Str(ref s) if s == "hi"));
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
        assert!(matches!(node._value, ValueType::NegatableId(5, true)));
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
        assert!(matches!(node._value, ValueType::Int(5)));
    }

    #[test]
    fn test_negatable_float_round_trip() {
        let mut node = ValueNode::new_as_f64(gen_span("-2.5"), None, false);
        node.set_is_negatable_float(true);
        assert!(matches!(node._value, ValueType::NegatableFloat(v, true) if v == 2.5));
        node.set_is_negatable_float(false);
        assert!(matches!(node._value, ValueType::Float(v) if v == -2.5));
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
}
