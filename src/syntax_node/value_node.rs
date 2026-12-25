use crate::syntax_node::padding_node::PaddingNode;
use crate::syntax_node::syntax_node::Node;
use pyo3::prelude::*;
use pyo3::types::PyType;

enum ValueType {
    Int(i32),
    Float(f64),
    NegatableId(u32, bool),
    NegatableFloat(f64, bool),
    Str(String),
}

pub struct ValueNode {
    _value: ValueType,
    _token: String,
    _og_value: ValueType,
    _padding: Option<PaddingNode>,
    _never_pad: bool,
}

impl ValueNode {
    pub fn new(
        token: String,
        _node_type: &Bound<'_, PyType>,
        never_pad: Option<bool>,
    ) -> PyResult<Self> {
        let never_pad_bool = if let Some(cont) = never_pad {
            cont
        } else {
            false
        };
        Ok(Self {
            // TODO stop copying
            _value: ValueType::Str(token.to_string()),
            _token: token.to_string(),
            _og_value: ValueType::Str(token.to_string()),
            _padding: None,
            _never_pad: never_pad_bool,
        })
    }
    pub fn convert_to_int(&mut self) -> PyResult<()> {
        if let ValueType::Str(str_value) = &self._value {
            let int_value = str_value.parse::<i32>().unwrap();
            self._value = ValueType::Int(int_value);
        }
        Ok(())
    }
    pub fn new_str(token: String, never_pad: Option<bool>) -> Self {
        let never_pad_bool = if let Some(cont) = never_pad {
            cont
        } else {
            false
        };
        Self {
            _value: ValueType::Str(token.to_string()),
            _token: token.to_string(),
            _og_value: ValueType::Str(token.to_string()),
            _padding: None,
            _never_pad: never_pad_bool,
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
                format!("{}", int_value as i32 * mult)
            }
            ValueType::NegatableFloat(float_value, is_neg) => {
                let mult = if is_neg { -1.0 } else { 1.0 };
                format!("{}", float_value * mult)
            }
        }
    }
}
