//! The Python classes for the syntax nodes.
//!
//! Each holds the [`Shared`] handle of its node, so Python and any tree holding the
//! node see the same one. Each method locks only as long as it needs to, and never
//! holds a lock while taking that of another Python object.

use crate::enums::SurfaceType;
use crate::syntax_node::classifier_node::ClassifierNode;
use crate::syntax_node::geometry_tree::{GeometryChild, GeometryTree, Operator};
use crate::syntax_node::list_node::{
    GroupNode, LatticeCell, LatticeElement, LatticeIndex, LatticeNode, ListItem, ListNode,
    NumberKind, PathLevel, ShortcutKind, ShortcutNode,
};
use crate::syntax_node::materials_node::{MaterialEntry, MaterialsNode};
use crate::syntax_node::padding_node::{CommentNode, PaddingElement, PaddingNode};
use crate::syntax_node::parameters_node::{ParameterKey, ParametersNode};
use crate::syntax_node::particle_node::ParticleNode;
use crate::syntax_node::syntax_node::{
    LineExpansion, Node, Shared, SyntaxNode, SyntaxNodeEnum, Tolerances, share,
};
use crate::syntax_node::value_node::{ValueNode, ValueType};
use pyo3::exceptions::{
    PyIndexError, PyKeyError, PyNotImplementedError, PyTypeError, PyValueError,
};
use pyo3::prelude::*;
use pyo3::types::{PyFloat, PyInt, PyString, PyType};
use std::sync::Arc;

fn value_error(error: impl std::fmt::Display) -> PyErr {
    PyValueError::new_err(error.to_string())
}

/// The text of a node, and the `(original, new)` of each value that no longer fits.
type PyFormatted = (String, Vec<(String, String)>);

fn formatted(text: String, expansions: Option<Vec<LineExpansion>>) -> PyFormatted {
    let expansions = expansions
        .into_iter()
        .flatten()
        .map(|expansion| (expansion.og_value, expansion.new_value))
        .collect();
    (text, expansions)
}

/// Defines the class for a node type, with the methods every node has. `$extra` are
/// the methods only this type has.
macro_rules! node_class {
    ($wrap:ident, $name:literal, $node:ty, { $($extra:tt)* }) => {
        #[pyclass(name = $name)]
        pub struct $wrap(pub(crate) Shared<$node>);

        #[pymethods]
        impl $wrap {
            fn format(&self) -> PyFormatted {
                let (text, expansions) =
                    Node::format(&*self.0.lock().unwrap(), Tolerances::default());
                formatted(text, expansions)
            }

            fn comments(&self) -> Vec<CommentWrap> {
                let comments = Node::comments(&*self.0.lock().unwrap());
                comments.into_iter().map(CommentWrap).collect()
            }

            fn delete_trailing_comment(&self) {
                Node::delete_trailing_comment(&mut *self.0.lock().unwrap());
            }

            /// Whether both are the same node, rather than equal ones.
            fn is_same(&self, other: PyRef<'_, Self>) -> bool {
                Arc::ptr_eq(&self.0, &other.0)
            }

            /// A number that is the same for every wrapper of this node.
            fn key(&self) -> usize {
                Arc::as_ptr(&self.0) as usize
            }

            fn to_json(&self) -> PyResult<String> {
                serde_json::to_string(&*self.0.lock().unwrap()).map_err(value_error)
            }

            /// Makes a new node, which shares nothing with any other.
            #[staticmethod]
            fn from_json(json: &str) -> PyResult<Self> {
                let node: $node = serde_json::from_str(json).map_err(value_error)?;
                Ok(Self(share(node)))
            }

            $($extra)*
        }
    };
}

/// A comment inside a padding.
#[pyclass(name = "CommentNodeRust")]
pub struct CommentWrap(pub(crate) Shared<CommentNode>);

#[pymethods]
impl CommentWrap {
    #[new]
    fn new(token: &str) -> Self {
        Self(share(CommentNode::new(token)))
    }

    #[getter]
    fn contents(&self) -> String {
        self.0.lock().unwrap().contents().to_string()
    }

    #[getter]
    fn is_dollar(&self) -> bool {
        self.0.lock().unwrap().is_dollar()
    }

    fn __str__(&self) -> String {
        self.0.lock().unwrap().to_string()
    }
}

/// The wrapper of any node, as a Python object.
fn to_python(py: Python<'_>, node: &SyntaxNodeEnum) -> PyResult<Py<PyAny>> {
    macro_rules! wrap {
        ($wrap:ident, $shared:expr) => {
            Py::new(py, $wrap(Arc::clone($shared)))?.into_any()
        };
    }
    Ok(match node {
        SyntaxNodeEnum::SyntaxNode(node) => wrap!(SyntaxNodeWrap, node),
        SyntaxNodeEnum::ValueNode(node) => wrap!(ValueNodeWrap, node),
        SyntaxNodeEnum::PaddingNode(node) => wrap!(PaddingNodeWrap, node),
        SyntaxNodeEnum::List(node) => wrap!(ListNodeWrap, node),
        SyntaxNodeEnum::Geometry(node) => wrap!(GeometryTreeWrap, node),
        SyntaxNodeEnum::Classifier(node) => wrap!(ClassifierNodeWrap, node),
        SyntaxNodeEnum::Particle(node) => wrap!(ParticleNodeWrap, node),
        SyntaxNodeEnum::Parameters(node) => wrap!(ParametersNodeWrap, node),
        SyntaxNodeEnum::Materials(node) => wrap!(MaterialsNodeWrap, node),
    })
}

/// The node a Python wrapper holds.
fn from_python(object: &Bound<'_, PyAny>) -> PyResult<SyntaxNodeEnum> {
    macro_rules! try_as {
        ($($wrap:ident => $variant:ident),+) => {
            $(if let Ok(node) = object.cast::<$wrap>() {
                return Ok(SyntaxNodeEnum::$variant(Arc::clone(&node.borrow().0)));
            })+
        };
    }
    try_as!(
        SyntaxNodeWrap => SyntaxNode,
        ValueNodeWrap => ValueNode,
        PaddingNodeWrap => PaddingNode,
        ListNodeWrap => List,
        GeometryTreeWrap => Geometry,
        ClassifierNodeWrap => Classifier,
        ParticleNodeWrap => Particle,
        ParametersNodeWrap => Parameters,
        MaterialsNodeWrap => Materials
    );
    Err(PyTypeError::new_err("not a syntax node"))
}

fn share_of(node: PyRef<'_, ValueNodeWrap>) -> Shared<ValueNode> {
    Arc::clone(&node.0)
}

/// An index of a lattice: a value, or `(start, separator, end)`.
fn lattice_index(object: &Bound<'_, PyAny>) -> PyResult<LatticeIndex> {
    if let Ok(node) = object.cast::<ValueNodeWrap>() {
        return Ok(LatticeIndex::Single(share_of(node.borrow())));
    }
    let (start, sep, end): (
        PyRef<'_, ValueNodeWrap>,
        PyRef<'_, ValueNodeWrap>,
        PyRef<'_, ValueNodeWrap>,
    ) = object.extract()?;
    Ok(LatticeIndex::Range {
        start: share_of(start),
        sep: share_of(sep),
        end: share_of(end),
    })
}

fn list_item(item: &Bound<'_, PyAny>) -> PyResult<ListItem> {
    Ok(if let Ok(node) = item.cast::<ValueNodeWrap>() {
        ListItem::Value(Arc::clone(&node.borrow().0))
    } else if let Ok(node) = item.cast::<ShortcutNodeWrap>() {
        ListItem::Shortcut(Arc::clone(&node.borrow().0))
    } else if let Ok(node) = item.cast::<GroupNodeWrap>() {
        ListItem::Group(Arc::clone(&node.borrow().0))
    } else if let Ok(node) = item.cast::<LatticeNodeWrap>() {
        ListItem::Lattice(Arc::clone(&node.borrow().0))
    } else {
        return Err(PyTypeError::new_err("not a node a list can hold"));
    })
}

/// The kind of shortcut named as in Python's `Shortcuts`.
fn shortcut_kind(kind: &str) -> PyResult<ShortcutKind> {
    Ok(match kind {
        "r" => ShortcutKind::Repeat,
        "m" => ShortcutKind::Multiply,
        "j" => ShortcutKind::Jump,
        "i" => ShortcutKind::Interpolate,
        "ilog" => ShortcutKind::LogInterpolate,
        _ => return Err(PyValueError::new_err("unknown kind of shortcut")),
    })
}

fn number_kind(data_type: Option<&Bound<'_, PyType>>) -> PyResult<NumberKind> {
    Ok(match data_type.map(kind_of).transpose()? {
        Some(ValueType::Int(_)) => NumberKind::Int,
        _ => NumberKind::Float,
    })
}

fn material_entry(entry: &[Bound<'_, PyAny>]) -> PyResult<MaterialEntry> {
    Ok(match entry {
        [tree] => MaterialEntry::Parameter(Arc::clone(&tree.cast::<SyntaxNodeWrap>()?.borrow().0)),
        [zaid, fraction] => MaterialEntry::Nuclide {
            zaid: share_of(zaid.extract()?),
            fraction: share_of(fraction.extract()?),
        },
        _ => {
            return Err(PyTypeError::new_err(
                "not a nuclide or a material parameter",
            ));
        }
    })
}

fn insert_entry(node: &mut MaterialsNode, index: usize, entry: MaterialEntry) -> PyResult<()> {
    match entry {
        MaterialEntry::Nuclide { zaid, fraction } => {
            node.insert_nuclide(index, zaid, fraction);
            Ok(())
        }
        MaterialEntry::Parameter(tree) => node.insert_parameter(index, tree).map_err(value_error),
    }
}

fn padding_of(padding: Option<PyRef<'_, PaddingNodeWrap>>) -> Option<Shared<PaddingNode>> {
    padding.map(|padding| Arc::clone(&padding.0))
}

fn value_of(value: Option<PyRef<'_, ValueNodeWrap>>) -> Option<Shared<ValueNode>> {
    value.map(|value| Arc::clone(&value.0))
}

/// The surface type that Python's string, such as a `SurfaceType`, names.
fn surface_type_of(value: Option<&Bound<'_, PyAny>>) -> PyResult<Option<SurfaceType>> {
    value
        .map(|value| {
            let name = value.extract::<String>()?;
            name.parse::<SurfaceType>()
                .map_err(|error| PyValueError::new_err(error.to_string()))
        })
        .transpose()
}

/// A value of the named kind. `value` is a magnitude when the kind is negatable.
fn typed_value(
    kind: &str,
    value: Option<&Bound<'_, PyAny>>,
    is_negative: bool,
) -> PyResult<ValueType> {
    macro_rules! get {
        ($type:ty) => {
            value.map(|value| value.extract::<$type>()).transpose()?
        };
    }
    Ok(match kind {
        "int" => ValueType::Int(get!(i64)),
        "float" => ValueType::Float(get!(f64)),
        "negatable_id" => ValueType::NegatableId(get!(u64), is_negative),
        "negatable_float" => ValueType::NegatableFloat(get!(f64), is_negative),
        "str" => ValueType::Str(get!(String).map(Into::into)),
        "enum" => ValueType::EnumStr(get!(String).map(Into::into)),
        "surface_type" => ValueType::SurfaceType(surface_type_of(value)?),
        _ => return Err(PyValueError::new_err("unknown kind of value")),
    })
}

fn value_to_python(py: Python<'_>, value: ValueType) -> PyResult<Py<PyAny>> {
    Ok(match value {
        ValueType::Int(value) => value.into_pyobject(py)?.into_any().unbind(),
        ValueType::NegatableId(value, _) => value.into_pyobject(py)?.into_any().unbind(),
        ValueType::Float(value) | ValueType::NegatableFloat(value, _) => {
            value.into_pyobject(py)?.into_any().unbind()
        }
        ValueType::Str(value) | ValueType::EnumStr(value) => {
            value.as_deref().into_pyobject(py)?.into_any().unbind()
        }
        ValueType::SurfaceType(value) => value
            .map(SurfaceType::as_str)
            .into_pyobject(py)?
            .into_any()
            .unbind(),
    })
}

/// An empty value of the type Python asked for.
fn kind_of(token_type: &Bound<'_, PyType>) -> PyResult<ValueType> {
    let py = token_type.py();
    if token_type.is(&py.get_type::<PyInt>()) {
        Ok(ValueType::Int(None))
    } else if token_type.is(&py.get_type::<PyFloat>()) {
        Ok(ValueType::Float(None))
    } else if token_type.is(&py.get_type::<PyString>()) {
        Ok(ValueType::Str(None))
    } else {
        Err(PyValueError::new_err(
            "Only int, float, and str are allowed types.",
        ))
    }
}

node_class!(ValueNodeWrap, "ValueNodeRust", ValueNode, {
    #[new]
    #[pyo3(signature=(token, token_type, padding=None, never_pad=false))]
    fn new(
        token: Option<&str>,
        token_type: Bound<'_, PyType>,
        padding: Option<PyRef<'_, PaddingNodeWrap>>,
        never_pad: bool,
    ) -> PyResult<Self> {
        let kind = kind_of(&token_type)?;
        let padding = padding_of(padding);
        let node = match (token, &kind) {
            (None, _) if padding.is_none() => ValueNode::blank(kind, never_pad),
            (None, _) => ValueNode::new_from_value(kind, padding, never_pad)?,
            (Some(token), ValueType::Int(_)) => ValueNode::new_as_i64(token, padding, never_pad)?,
            (Some(token), ValueType::Float(_)) => ValueNode::new_as_f64(token, padding, never_pad)?,
            (Some(token), _) => ValueNode::new_as_str(token, padding, never_pad),
        };
        Ok(Self(share(node)))
    }

    /// The value. A negatable one is the magnitude, with its sign in `is_negative`.
    #[getter]
    fn value(&self, py: Python<'_>) -> PyResult<Py<PyAny>> {
        let value = self.0.lock().unwrap().value_type();
        value_to_python(py, value)
    }

    #[getter]
    fn kind(&self) -> &'static str {
        match self.0.lock().unwrap().value_type() {
            ValueType::Int(_) => "int",
            ValueType::Float(_) => "float",
            ValueType::NegatableId(..) => "negatable_id",
            ValueType::NegatableFloat(..) => "negatable_float",
            ValueType::Str(_) => "str",
            ValueType::EnumStr(_) => "enum",
            ValueType::SurfaceType(_) => "surface_type",
        }
    }

    #[getter]
    fn token(&self) -> Option<String> {
        self.0.lock().unwrap().token().map(str::to_string)
    }

    #[getter]
    fn padding(&self) -> Option<PaddingNodeWrap> {
        self.0
            .lock()
            .unwrap()
            .padding()
            .cloned()
            .map(PaddingNodeWrap)
    }

    #[getter]
    fn never_pad(&self) -> bool {
        self.0.lock().unwrap().never_pad()
    }

    /// Makes a node holding exactly what it's given.
    #[staticmethod]
    fn from_parts(
        kind: &str,
        token: Option<&str>,
        value: Option<&Bound<'_, PyAny>>,
        padding: Option<PyRef<'_, PaddingNodeWrap>>,
        never_pad: bool,
    ) -> PyResult<Self> {
        let value = typed_value(kind, value, false)?;
        let node = ValueNode::from_parts(value, token, padding_of(padding), never_pad)?;
        Ok(Self(share(node)))
    }

    /// Replaces the values, changing their type if need be.
    fn reset(
        &self,
        kind: &str,
        value: Option<&Bound<'_, PyAny>>,
        og_kind: &str,
        og_value: Option<&Bound<'_, PyAny>>,
        is_negative: bool,
    ) -> PyResult<()> {
        let value = typed_value(kind, value, is_negative)?;
        let og_value = typed_value(og_kind, og_value, false)?;
        Ok(self.0.lock().unwrap().reset(value, og_value)?)
    }

    #[getter]
    fn og_value(&self, py: Python<'_>) -> PyResult<Py<PyAny>> {
        let value = self.0.lock().unwrap().og_value();
        value_to_python(py, value)
    }

    fn value_changed(&self) -> bool {
        let tolerances = Tolerances::default();
        self.0
            .lock()
            .unwrap()
            .value_changed(tolerances.rel_tol, tolerances.abs_tol)
    }

    fn set_token(&self, token: Option<&str>) {
        self.0.lock().unwrap().set_token(token);
    }

    fn set_padding(&self, padding: Option<PyRef<'_, PaddingNodeWrap>>) {
        let padding = padding_of(padding);
        self.0.lock().unwrap().set_padding(padding);
    }

    fn set_never_pad(&self, never_pad: bool) {
        self.0.lock().unwrap().set_never_pad(never_pad);
    }

    #[setter]
    fn set_value(&self, value: Option<&Bound<'_, PyAny>>) -> PyResult<()> {
        let old = self.0.lock().unwrap().value_type();
        let new = match old {
            ValueType::Int(_) => ValueType::Int(value.map(|v| v.extract()).transpose()?),
            ValueType::Float(_) => ValueType::Float(value.map(|v| v.extract()).transpose()?),
            ValueType::NegatableId(_, is_neg) => {
                ValueType::NegatableId(value.map(|v| v.extract()).transpose()?, is_neg)
            }
            ValueType::NegatableFloat(_, is_neg) => {
                ValueType::NegatableFloat(value.map(|v| v.extract()).transpose()?, is_neg)
            }
            ValueType::Str(_) => ValueType::Str(
                value
                    .map(|v| v.extract::<String>())
                    .transpose()?
                    .map(Into::into),
            ),
            ValueType::EnumStr(_) => ValueType::EnumStr(
                value
                    .map(|v| v.extract::<String>())
                    .transpose()?
                    .map(Into::into),
            ),
            ValueType::SurfaceType(_) => ValueType::SurfaceType(surface_type_of(value)?),
        };
        Ok(self.0.lock().unwrap().set_value(new)?)
    }

    /// The sign of a negatable value, or `None` for any other.
    #[getter]
    fn is_negative(&self) -> Option<bool> {
        match self.0.lock().unwrap().value_type() {
            ValueType::NegatableId(_, is_neg) | ValueType::NegatableFloat(_, is_neg) => {
                Some(is_neg)
            }
            _ => None,
        }
    }

    #[setter]
    fn set_is_negative(&self, is_negative: bool) -> PyResult<()> {
        let mut node = self.0.lock().unwrap();
        let new = match node.value_type() {
            ValueType::NegatableId(value, _) => ValueType::NegatableId(value, is_negative),
            ValueType::NegatableFloat(value, _) => ValueType::NegatableFloat(value, is_negative),
            _ => return Err(PyValueError::new_err("the value isn't negatable")),
        };
        Ok(node.set_value(new)?)
    }

    fn convert_to_int(&self) -> PyResult<()> {
        Ok(self.0.lock().unwrap().convert_to_int()?)
    }

    fn convert_to_enum_str(&self) {
        self.0.lock().unwrap().convert_to_enum_str();
    }

    fn set_is_negatable_id(&self, negatable: bool) {
        self.0.lock().unwrap().set_is_negatable_id(negatable);
    }

    fn set_is_negatable_float(&self, negatable: bool) {
        self.0.lock().unwrap().set_is_negatable_float(negatable);
    }
});

node_class!(PaddingNodeWrap, "PaddingNodeRust", PaddingNode, {
    #[new]
    #[pyo3(signature=(text=None))]
    fn new(text: Option<&str>) -> Self {
        Self(share(
            text.map_or_else(PaddingNode::default, PaddingNode::new),
        ))
    }

    /// Adds text that isn't a comment.
    fn append(&self, text: &str) {
        self.0.lock().unwrap().append_text(text);
    }

    fn append_comment(&self, text: &str) {
        self.0.lock().unwrap().append_comment(text);
    }

    /// Each element, as its text or its comment.
    fn elements(&self, py: Python<'_>) -> PyResult<Vec<Py<PyAny>>> {
        let elements = self.0.lock().unwrap().elements().to_vec();
        elements
            .into_iter()
            .map(|element| {
                Ok(match element {
                    PaddingElement::Space(text) | PaddingElement::Text(text) => {
                        PyString::new(py, &text).into_any().unbind()
                    }
                    PaddingElement::NewLine => PyString::new(py, "\n").into_any().unbind(),
                    PaddingElement::Comment(comment) => {
                        Py::new(py, CommentWrap(comment))?.into_any()
                    }
                })
            })
            .collect()
    }

    /// Replaces the elements. Each is text, kept as it is, or a comment.
    fn set_elements(&self, elements: Vec<Bound<'_, PyAny>>) -> PyResult<()> {
        let elements = elements
            .iter()
            .map(|element| {
                if let Ok(comment) = element.cast::<CommentWrap>() {
                    Ok(PaddingElement::Comment(Arc::clone(&comment.borrow().0)))
                } else {
                    Ok(PaddingElement::from_text(&element.extract::<String>()?))
                }
            })
            .collect::<PyResult<Vec<_>>>()?;
        self.0.lock().unwrap().set_elements(elements);
        Ok(())
    }

    fn __len__(&self) -> usize {
        self.0.lock().unwrap().len()
    }
});

node_class!(SyntaxNodeWrap, "SyntaxNodeRust", SyntaxNode, {
    #[new]
    fn new(children: Vec<(String, Bound<'_, PyAny>)>) -> PyResult<Self> {
        let mut tree = SyntaxNode::default();
        for (key, node) in &children {
            tree.insert(key, from_python(node)?);
        }
        Ok(Self(share(tree)))
    }

    fn __setitem__(&self, key: &str, node: &Bound<'_, PyAny>) -> PyResult<()> {
        let node = from_python(node)?;
        self.0.lock().unwrap().insert(key, node);
        Ok(())
    }

    /// Replaces every child.
    fn reset(&self, children: Vec<(String, Bound<'_, PyAny>)>) -> PyResult<()> {
        let children = children
            .iter()
            .map(|(key, node)| Ok((key, from_python(node)?)))
            .collect::<PyResult<Vec<_>>>()?;
        let mut tree = self.0.lock().unwrap();
        tree.clear();
        for (key, node) in children {
            tree.insert(key, node);
        }
        Ok(())
    }

    fn __getitem__(&self, py: Python<'_>, key: &str) -> PyResult<Py<PyAny>> {
        let node = self.0.lock().unwrap().get(key).cloned();
        match node {
            Some(node) => to_python(py, &node),
            None => Err(PyKeyError::new_err(key.to_string())),
        }
    }

    fn __contains__(&self, key: &str) -> bool {
        self.0.lock().unwrap().get(key).is_some()
    }
});

node_class!(ParticleNodeWrap, "ParticleNodeRust", ParticleNode, {
    #[new]
    fn new(token: &str) -> Self {
        Self(share(ParticleNode::new(token)))
    }

    #[getter]
    fn token(&self) -> String {
        self.0.lock().unwrap().token().to_string()
    }

    #[getter]
    fn particles(&self) -> Vec<String> {
        let node = self.0.lock().unwrap();
        node.particles().map(str::to_string).collect()
    }

    fn set_particles(&self, symbols: Vec<String>) {
        let symbols = symbols.iter().map(String::as_str);
        self.0.lock().unwrap().set_particles(symbols);
    }

    fn add(&self, symbol: &str) {
        self.0.lock().unwrap().add(symbol);
    }

    fn remove(&self, symbol: &str) -> PyResult<()> {
        if self.0.lock().unwrap().remove(symbol) {
            Ok(())
        } else {
            Err(PyKeyError::new_err(symbol.to_string()))
        }
    }
});

node_class!(ClassifierNodeWrap, "ClassifierNodeRust", ClassifierNode, {
    #[new]
    #[pyo3(signature=(prefix=None, number=None, particles=None, modifier=None, padding=None))]
    fn new(
        prefix: Option<PyRef<'_, ValueNodeWrap>>,
        number: Option<PyRef<'_, ValueNodeWrap>>,
        particles: Option<PyRef<'_, ParticleNodeWrap>>,
        modifier: Option<PyRef<'_, ValueNodeWrap>>,
        padding: Option<PyRef<'_, PaddingNodeWrap>>,
    ) -> Self {
        let mut node = ClassifierNode::default();
        node.set_prefix(value_of(prefix));
        node.set_number(value_of(number));
        node.set_particles(particles.map(|particles| Arc::clone(&particles.0)));
        node.set_modifier(value_of(modifier));
        node.set_padding(padding_of(padding));
        Self(share(node))
    }

    #[getter]
    fn prefix(&self) -> Option<ValueNodeWrap> {
        self.0.lock().unwrap().prefix().cloned().map(ValueNodeWrap)
    }

    fn set_prefix(&self, prefix: Option<PyRef<'_, ValueNodeWrap>>) {
        let prefix = value_of(prefix);
        self.0.lock().unwrap().set_prefix(prefix);
    }

    fn set_number(&self, number: Option<PyRef<'_, ValueNodeWrap>>) {
        let number = value_of(number);
        self.0.lock().unwrap().set_number(number);
    }

    fn set_particles(&self, particles: Option<PyRef<'_, ParticleNodeWrap>>) {
        let particles = particles.map(|particles| Arc::clone(&particles.0));
        self.0.lock().unwrap().set_particles(particles);
    }

    fn set_modifier(&self, modifier: Option<PyRef<'_, ValueNodeWrap>>) {
        let modifier = value_of(modifier);
        self.0.lock().unwrap().set_modifier(modifier);
    }

    fn set_padding(&self, padding: Option<PyRef<'_, PaddingNodeWrap>>) {
        let padding = padding_of(padding);
        self.0.lock().unwrap().set_padding(padding);
    }

    #[getter]
    fn number(&self) -> Option<ValueNodeWrap> {
        self.0.lock().unwrap().number().cloned().map(ValueNodeWrap)
    }

    #[getter]
    fn modifier(&self) -> Option<ValueNodeWrap> {
        self.0
            .lock()
            .unwrap()
            .modifier()
            .cloned()
            .map(ValueNodeWrap)
    }

    #[getter]
    fn particles(&self) -> Option<ParticleNodeWrap> {
        self.0
            .lock()
            .unwrap()
            .particles()
            .cloned()
            .map(ParticleNodeWrap)
    }

    #[getter]
    fn padding(&self) -> Option<PaddingNodeWrap> {
        self.0
            .lock()
            .unwrap()
            .padding()
            .cloned()
            .map(PaddingNodeWrap)
    }
});

node_class!(ParametersNodeWrap, "ParametersNodeRust", ParametersNode, {
    #[new]
    fn new() -> Self {
        Self(share(ParametersNode::default()))
    }

    fn clear(&self) {
        self.0.lock().unwrap().clear();
    }

    #[pyo3(signature=(tree, is_default=false))]
    fn append(&self, tree: PyRef<'_, SyntaxNodeWrap>, is_default: bool) -> PyResult<()> {
        let tree = Arc::clone(&tree.0);
        self.0
            .lock()
            .unwrap()
            .append(tree, is_default)
            .map_err(value_error)
    }

    #[pyo3(signature=(name, number=None))]
    fn get(&self, name: &str, number: Option<u64>) -> Option<SyntaxNodeWrap> {
        let key = ParameterKey::new(name, number);
        self.0
            .lock()
            .unwrap()
            .get(&key)
            .cloned()
            .map(SyntaxNodeWrap)
    }

    /// Every parameter called `name`, as `(number, tree)` ordered by number.
    fn get_all(&self, name: &str) -> Vec<(Option<u64>, SyntaxNodeWrap)> {
        let node = self.0.lock().unwrap();
        node.get_all(name)
            .into_iter()
            .map(|(number, tree)| (number, SyntaxNodeWrap(Arc::clone(tree))))
            .collect()
    }

    fn keys(&self) -> Vec<(String, Option<u64>)> {
        let node = self.0.lock().unwrap();
        node.keys()
            .map(|key| (key.name.clone(), key.number))
            .collect()
    }

    fn __len__(&self) -> usize {
        self.0.lock().unwrap().len()
    }
});

node_class!(MaterialsNodeWrap, "MaterialsNodeRust", MaterialsNode, {
    #[new]
    fn new() -> Self {
        Self(share(MaterialsNode::default()))
    }

    fn append_nuclide(&self, zaid: PyRef<'_, ValueNodeWrap>, fraction: PyRef<'_, ValueNodeWrap>) {
        let (zaid, fraction) = (Arc::clone(&zaid.0), Arc::clone(&fraction.0));
        self.0.lock().unwrap().push_nuclide(zaid, fraction);
    }

    fn append_parameter(&self, tree: PyRef<'_, SyntaxNodeWrap>) -> PyResult<()> {
        let tree = Arc::clone(&tree.0);
        self.0
            .lock()
            .unwrap()
            .push_parameter(tree)
            .map_err(value_error)
    }

    /// Adds a `(zaid, fraction)` or a `(parameter,)` before the entry at `index`.
    fn insert(&self, index: usize, entry: Vec<Bound<'_, PyAny>>) -> PyResult<()> {
        let entry = material_entry(&entry)?;
        let mut node = self.0.lock().unwrap();
        if index > node.len() {
            return Err(PyIndexError::new_err("material entry out of range"));
        }
        insert_entry(&mut node, index, entry)
    }

    fn replace(&self, index: usize, entry: Vec<Bound<'_, PyAny>>) -> PyResult<()> {
        let entry = material_entry(&entry)?;
        let mut node = self.0.lock().unwrap();
        let key = node.iter().nth(index).map(|(key, _)| key.clone());
        let key = key.ok_or_else(|| PyIndexError::new_err("material entry out of range"))?;
        let old = node.remove(&key).expect("the key was just found");
        let replaced = insert_entry(&mut node, index, entry);
        if replaced.is_err() {
            insert_entry(&mut node, index, old)?;
        }
        replaced
    }

    /// The `(zaid, fraction)` or parameter tree at `index`.
    fn __getitem__(&self, py: Python<'_>, index: usize) -> PyResult<Py<PyAny>> {
        let entry = self
            .0
            .lock()
            .unwrap()
            .iter()
            .nth(index)
            .map(|(_, e)| e.clone());
        match entry {
            Some(MaterialEntry::Nuclide { zaid, fraction }) => {
                let pair = (ValueNodeWrap(zaid), ValueNodeWrap(fraction));
                Ok(pair.into_pyobject(py)?.into_any().unbind())
            }
            Some(MaterialEntry::Parameter(tree)) => {
                to_python(py, &SyntaxNodeEnum::SyntaxNode(tree))
            }
            None => Err(PyIndexError::new_err("material entry out of range")),
        }
    }

    fn remove(&self, index: usize) -> PyResult<()> {
        self.__delitem__(index)
    }

    fn __delitem__(&self, index: usize) -> PyResult<()> {
        let mut node = self.0.lock().unwrap();
        let key = node.iter().nth(index).map(|(key, _)| key.clone());
        let key = key.ok_or_else(|| PyIndexError::new_err("material entry out of range"))?;
        node.remove(&key);
        Ok(())
    }

    fn __len__(&self) -> usize {
        self.0.lock().unwrap().len()
    }
});

node_class!(ListNodeWrap, "ListNodeRust", ListNode, {
    #[new]
    #[pyo3(signature=(padding=None))]
    fn new(padding: Option<PyRef<'_, PaddingNodeWrap>>) -> Self {
        Self(share(ListNode::new(padding_of(padding))))
    }

    /// Adds a value, shortcut, group or lattice.
    fn append(&self, item: &Bound<'_, PyAny>) -> PyResult<()> {
        let item = list_item(item)?;
        self.0.lock().unwrap().push(item);
        Ok(())
    }

    fn insert(&self, index: usize, item: &Bound<'_, PyAny>) -> PyResult<()> {
        let item = list_item(item)?;
        let mut list = self.0.lock().unwrap();
        if index > list.iter().count() {
            return Err(PyIndexError::new_err("list index out of range"));
        }
        list.insert(index, item);
        Ok(())
    }

    fn replace(&self, index: usize, item: &Bound<'_, PyAny>) -> PyResult<()> {
        let item = list_item(item)?;
        let mut list = self.0.lock().unwrap();
        if index >= list.iter().count() {
            return Err(PyIndexError::new_err("list index out of range"));
        }
        list.replace(index, item);
        Ok(())
    }

    fn remove(&self, index: usize) -> PyResult<()> {
        let mut list = self.0.lock().unwrap();
        if index >= list.iter().count() {
            return Err(PyIndexError::new_err("list index out of range"));
        }
        list.remove(index);
        Ok(())
    }

    /// The items, each as the wrapper of its node.
    fn items(&self, py: Python<'_>) -> PyResult<Vec<Py<PyAny>>> {
        let items: Vec<ListItem> = self.0.lock().unwrap().iter().cloned().collect();
        items
            .into_iter()
            .map(|item| {
                Ok(match item {
                    ListItem::Value(node) => Py::new(py, ValueNodeWrap(node))?.into_any(),
                    ListItem::Shortcut(node) => Py::new(py, ShortcutNodeWrap(node))?.into_any(),
                    ListItem::Group(node) => Py::new(py, GroupNodeWrap(node))?.into_any(),
                    ListItem::Lattice(node) => Py::new(py, LatticeNodeWrap(node))?.into_any(),
                })
            })
            .collect()
    }

    /// Every value, including those shortcuts stand for.
    fn values(&self) -> Vec<ValueNodeWrap> {
        let values = self.0.lock().unwrap().all_values();
        values.into_iter().map(ValueNodeWrap).collect()
    }

    #[pyo3(signature=(values, explicit_jumps=false))]
    fn update_with_new_values(&self, values: Vec<PyRef<'_, ValueNodeWrap>>, explicit_jumps: bool) {
        let values: Vec<_> = values.iter().map(|value| Arc::clone(&value.0)).collect();
        self.0
            .lock()
            .unwrap()
            .update_with_new_values(&values, explicit_jumps);
    }

    fn convert_to_int(&self) -> PyResult<()> {
        Ok(self.0.lock().unwrap().convert_to_int()?)
    }

    fn convert_to_enum_str(&self) {
        self.0.lock().unwrap().convert_to_enum_str();
    }

    fn convert_to_negatable_id(&self) -> PyResult<()> {
        Ok(self.0.lock().unwrap().convert_to_negatable_id()?)
    }

    fn convert_to_negatable_float(&self) {
        self.0.lock().unwrap().convert_to_negatable_float();
    }

    /// The number of items, where a shortcut is one.
    fn __len__(&self) -> usize {
        self.0.lock().unwrap().iter().count()
    }
});

node_class!(ShortcutNodeWrap, "ShortcutNodeRust", ShortcutNode, {
    /// A shortcut as it was written. `kind` is as in Python's `Shortcuts`.
    #[staticmethod]
    #[pyo3(signature=(kind, letter, count=None, previous=None, end=None,
                      letter_padding=None, end_padding=None, data_type=None))]
    #[allow(clippy::too_many_arguments)]
    fn from_parse(
        kind: &str,
        letter: PyRef<'_, ValueNodeWrap>,
        count: Option<PyRef<'_, ValueNodeWrap>>,
        previous: Option<PyRef<'_, ValueNodeWrap>>,
        end: Option<PyRef<'_, ValueNodeWrap>>,
        letter_padding: Option<PyRef<'_, PaddingNodeWrap>>,
        end_padding: Option<PyRef<'_, PaddingNodeWrap>>,
        data_type: Option<Bound<'_, PyType>>,
    ) -> PyResult<Self> {
        let kind = shortcut_kind(kind)?;
        let data_type = number_kind(data_type.as_ref())?;
        let node = ShortcutNode::from_parse(
            kind,
            value_of(count),
            Arc::clone(&letter.0),
            value_of(previous),
            value_of(end),
            padding_of(letter_padding),
            padding_of(end_padding),
            data_type,
        )
        .map_err(|error| value_error(format!("{error:?}")))?;
        Ok(Self(share(node)))
    }

    #[getter]
    fn kind(&self) -> &'static str {
        match self.0.lock().unwrap().kind() {
            ShortcutKind::Repeat => "r",
            ShortcutKind::Multiply => "m",
            ShortcutKind::Jump => "j",
            ShortcutKind::Interpolate => "i",
            ShortcutKind::LogInterpolate => "ilog",
        }
    }

    /// A shortcut with no values yet.
    #[staticmethod]
    #[pyo3(signature=(kind, data_type=None))]
    fn from_kind(kind: &str, data_type: Option<Bound<'_, PyType>>) -> PyResult<Self> {
        let node = ShortcutNode::from_kind(shortcut_kind(kind)?, number_kind(data_type.as_ref())?);
        Ok(Self(share(node)))
    }

    #[pyo3(signature=(leading=None))]
    fn format_after(&self, leading: Option<f64>) -> PyFormatted {
        let (text, expansions) = self
            .0
            .lock()
            .unwrap()
            .format_after(leading, Tolerances::default());
        formatted(text, expansions)
    }

    #[getter]
    fn end_padding(&self) -> Option<PaddingNodeWrap> {
        self.0.lock().unwrap().end_padding().map(PaddingNodeWrap)
    }

    fn set_end_padding(&self, padding: Option<PyRef<'_, PaddingNodeWrap>>) {
        let padding = padding_of(padding);
        self.0.lock().unwrap().set_end_padding(padding);
    }

    fn insert(&self, index: usize, value: PyRef<'_, ValueNodeWrap>) -> PyResult<()> {
        let value = share_of(value);
        let mut node = self.0.lock().unwrap();
        let values = node.expansion_mut();
        if index > values.len() {
            return Err(PyIndexError::new_err("list index out of range"));
        }
        values.insert(index, value);
        Ok(())
    }

    fn replace(&self, index: usize, value: PyRef<'_, ValueNodeWrap>) -> PyResult<()> {
        let value = share_of(value);
        let mut node = self.0.lock().unwrap();
        let slot = node.expansion_mut().get_mut(index);
        *slot.ok_or_else(|| PyIndexError::new_err("list index out of range"))? = value;
        Ok(())
    }

    fn remove(&self, index: usize) -> PyResult<()> {
        let mut node = self.0.lock().unwrap();
        node.expansion_mut()
            .remove(index)
            .map(drop)
            .ok_or_else(|| PyIndexError::new_err("list index out of range"))
    }

    /// Gives the first value to the shortcut before, which ends on it.
    fn give_up_start(&self) {
        self.0.lock().unwrap().give_up_start();
    }

    /// The values it stands for.
    fn values(&self) -> Vec<ValueNodeWrap> {
        let values = self.0.lock().unwrap().expansion();
        values.into_iter().map(ValueNodeWrap).collect()
    }
});

node_class!(GroupNodeWrap, "GroupNodeRust", GroupNode, {
    /// Entries that share one bin.
    #[staticmethod]
    fn union(
        open: PyRef<'_, ValueNodeWrap>,
        body: PyRef<'_, ListNodeWrap>,
        close: PyRef<'_, ValueNodeWrap>,
    ) -> Self {
        let body = Arc::clone(&body.0);
        Self(share(GroupNode::new_union(
            share_of(open),
            body,
            share_of(close),
        )))
    }

    /// A `<` chain. Each level is its list and the `<` after it, if any.
    #[staticmethod]
    fn path(
        open: PyRef<'_, ValueNodeWrap>,
        levels: Vec<(PyRef<'_, ListNodeWrap>, Option<PyRef<'_, ValueNodeWrap>>)>,
        close: PyRef<'_, ValueNodeWrap>,
    ) -> Self {
        let levels = levels
            .into_iter()
            .map(|(list, sep)| PathLevel::new(Arc::clone(&list.0), value_of(sep)))
            .collect();
        Self(share(GroupNode::new_path(
            share_of(open),
            levels,
            share_of(close),
        )))
    }

    /// Every value, including those of nested groups.
    fn values(&self) -> Vec<ValueNodeWrap> {
        let values = self.0.lock().unwrap().all_values();
        values.into_iter().map(ValueNodeWrap).collect()
    }
});

node_class!(LatticeNodeWrap, "LatticeNodeRust", LatticeNode, {
    /// `cell` is a value or a shortcut. Each element is its indices and the comma
    /// after it, if any.
    #[new]
    fn new(
        cell: &Bound<'_, PyAny>,
        open: PyRef<'_, ValueNodeWrap>,
        elements: Vec<(Vec<Bound<'_, PyAny>>, Option<PyRef<'_, ValueNodeWrap>>)>,
        close: PyRef<'_, ValueNodeWrap>,
    ) -> PyResult<Self> {
        let cell = if let Ok(node) = cell.cast::<ValueNodeWrap>() {
            LatticeCell::Value(share_of(node.borrow()))
        } else if let Ok(node) = cell.cast::<ShortcutNodeWrap>() {
            LatticeCell::Shortcut(Arc::clone(&node.borrow().0))
        } else {
            return Err(PyTypeError::new_err(
                "a lattice cell is a value or a shortcut",
            ));
        };
        let elements = elements
            .into_iter()
            .map(|(indices, comma)| {
                let indices = indices.iter().map(lattice_index).collect::<PyResult<_>>()?;
                Ok(LatticeElement::new(indices, value_of(comma)))
            })
            .collect::<PyResult<_>>()?;
        Ok(Self(share(LatticeNode::new(
            cell,
            share_of(open),
            elements,
            share_of(close),
        ))))
    }
});

/// The operators are named as the values of Python's `Operator`.
const OPERATORS: [(&str, Operator); 5] = [
    ("*", Operator::Intersection),
    (":", Operator::Union),
    ("#", Operator::Complement),
    ("()", Operator::Group),
    (">", Operator::Shift),
];

fn operator_of(symbol: &str) -> PyResult<Operator> {
    OPERATORS
        .iter()
        .find(|(other, _)| *other == symbol)
        .map(|(_, operator)| *operator)
        .ok_or_else(|| PyValueError::new_err("unknown operator"))
}

fn geometry_child(object: &Bound<'_, PyAny>) -> PyResult<GeometryChild> {
    match from_python(object)? {
        SyntaxNodeEnum::Geometry(tree) => Ok(GeometryChild::Tree(tree)),
        SyntaxNodeEnum::ValueNode(leaf) => Ok(GeometryChild::Leaf(leaf)),
        SyntaxNodeEnum::PaddingNode(padding) => Ok(GeometryChild::Padding(padding)),
        _ => Err(PyTypeError::new_err("a geometry can't hold this node")),
    }
}

node_class!(GeometryTreeWrap, "GeometryTreeRust", GeometryTree, {
    #[new]
    fn new(operator: &str, children: Vec<(String, Bound<'_, PyAny>)>) -> PyResult<Self> {
        let operator = operator_of(operator)?;
        let children = children
            .iter()
            .map(|(key, child)| Ok((key.as_str(), geometry_child(child)?)))
            .collect::<PyResult<Vec<_>>>()?;
        Ok(Self(share(GeometryTree::new(operator, children))))
    }

    #[getter]
    fn operator(&self) -> &'static str {
        let operator = self.0.lock().unwrap().operator();
        OPERATORS
            .iter()
            .find(|(_, other)| *other == operator)
            .map_or("", |(symbol, _)| symbol)
    }

    fn __getitem__(&self, py: Python<'_>, key: &str) -> PyResult<Py<PyAny>> {
        let child = self.0.lock().unwrap().get(key).cloned();
        let node = match child {
            Some(GeometryChild::Tree(tree)) => SyntaxNodeEnum::Geometry(tree),
            Some(GeometryChild::Leaf(leaf)) => SyntaxNodeEnum::ValueNode(leaf),
            Some(GeometryChild::Padding(padding)) => SyntaxNodeEnum::PaddingNode(padding),
            Some(GeometryChild::Facet { .. }) => {
                return Err(PyNotImplementedError::new_err(
                    "macrobody facets aren't available from Python yet",
                ));
            }
            None => return Err(PyKeyError::new_err(key.to_string())),
        };
        to_python(py, &node)
    }

    fn __setitem__(&self, key: &str, node: &Bound<'_, PyAny>) -> PyResult<()> {
        let child = geometry_child(node)?;
        self.0.lock().unwrap().insert(key, child);
        Ok(())
    }

    /// Replaces the operator and every child. The shortcuts are kept.
    fn reset(&self, operator: &str, children: Vec<(String, Bound<'_, PyAny>)>) -> PyResult<()> {
        let operator = operator_of(operator)?;
        let children = children
            .iter()
            .map(|(key, child)| Ok((key.as_str(), geometry_child(child)?)))
            .collect::<PyResult<Vec<_>>>()?;
        self.0.lock().unwrap().reset(operator, children);
        Ok(())
    }

    fn shortcuts(&self) -> Vec<ShortcutNodeWrap> {
        let tree = self.0.lock().unwrap();
        tree.shortcuts()
            .iter()
            .cloned()
            .map(ShortcutNodeWrap)
            .collect()
    }

    fn leaves(&self) -> Vec<ValueNodeWrap> {
        let leaves = self.0.lock().unwrap().leaves();
        leaves.into_iter().map(ValueNodeWrap).collect()
    }

    fn add_shortcut(&self, shortcut: PyRef<'_, ShortcutNodeWrap>) {
        let shortcut = Arc::clone(&shortcut.0);
        self.0.lock().unwrap().add_shortcut(shortcut);
    }

    fn drop_invalid_shortcuts(&self) {
        self.0.lock().unwrap().drop_invalid_shortcuts();
    }
});
