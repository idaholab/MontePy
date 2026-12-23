use crate::syntax_node::padding_node::PaddingNodeRust;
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

#[pyclass(subclass)]
pub struct ValueNodeRust {
    _value: ValueType,
    _token: String,
    _og_value: ValueType,
    _padding: Option<PaddingNodeRust>,
    _never_pad: bool,
}

#[pymethods]
impl ValueNodeRust {
    #[new]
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
    pub fn format(&self) -> PyResult<String> {
        Node::format(self)
    }
}

impl ValueNodeRust {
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

impl Node for ValueNodeRust {
    fn format(&self) -> PyResult<String> {
        match self._value {
            ValueType::Str(ref str_value) => Ok(str_value.to_string()),
            ValueType::Int(int_value) => Ok(format!("{}", int_value)),
            ValueType::Float(float_value) => Ok(format!("{}", float_value)),
            ValueType::NegatableId(int_value, is_neg) => {
                let mult = if is_neg { -1 } else { 1 };
                Ok(format!("{}", int_value as i32 * mult))
            }
            ValueType::NegatableFloat(float_value, is_neg) => {
                let mult = if is_neg { -1.0 } else { 1.0 };
                Ok(format!("{}", float_value * mult))
            }
        }
    }
}
