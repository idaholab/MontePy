use crate::syntax_node::padding_node::PaddingNode;
use crate::syntax_node::syntax_node::Node;
use std::sync::Arc;

enum ValueType {
    Int(i64),
    Float(f64),
    NegatableId(u64, bool),
    NegatableFloat(f64, bool),
    Str(String),
}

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

pub struct ValueNode {
    _value: ValueType,
    _token: StrSpan,
    _og_value: ValueType,
    _padding: Option<PaddingNode>,
    _never_pad: bool,
}

impl ValueNode {
    pub fn as_str(token: StrSpan, padding: Option<PaddingNode>, never_pad: bool) -> Self {
        Self {
            _value: ValueType::Str(token.to_string()),
            // copied to avoid pointer to something mutable
            _og_value: ValueType::Str(token.to_string()),
            _token: token,
            _padding: padding,
            _never_pad: never_pad,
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
}

impl Node for ValueNode {
    fn format(&self) -> String {
        match self._value {
            ValueType::Str(ref str_value) => str_value.to_string(),
            ValueType::Int(int_value) => format!("{}", int_value),
            ValueType::Float(float_value) => format!("{}", float_value),
            ValueType::NegatableId(int_value, is_neg) => {
                let mult = if is_neg { -1 } else { 1 };
                format!("{}", int_value as i64 * mult)
            }
            ValueType::NegatableFloat(float_value, is_neg) => {
                let mult = if is_neg { -1.0 } else { 1.0 };
                format!("{}", float_value * mult)
            }
        }
    }
}
