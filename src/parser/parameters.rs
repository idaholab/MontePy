//! The `key=value` parameters of an input.

use crate::enums::{CellParameter, LikeParameter, MessageParameter};
use crate::parser::primitives::*;
use crate::parser::sequences::*;
use crate::syntax_node::classifier_node::ClassifierNode;
use crate::syntax_node::list_node::{ListItem, ListNode};
use crate::syntax_node::padding_node::PaddingNode;
use crate::syntax_node::parameters_node::{ParameterKey, ParametersNode};
use crate::syntax_node::particle_node::ParticleNode;
use crate::syntax_node::syntax_node::{Node, SyntaxNode, SyntaxNodeEnum, Tolerances, share};
use crate::syntax_node::value_node::ValueNode;

use std::str::FromStr;

use winnow::ModalResult;
use winnow::Parser;
use winnow::ascii::digit1;
use winnow::combinator::{cut_err, opt, repeat};
use winnow::error::{ContextError, ErrMode, FromExternalError, StrContext, StrContextValue};
use winnow::stream::{Accumulate, AsChar};
use winnow::token::{literal, take_till, take_while};

/// What a parameter's classifier may have besides its name.
#[derive(Clone, Copy, Debug, Default)]
pub struct ClassifierRules {
    /// Whether it may start with `*`.
    pub star: bool,
    /// Whether a number may follow the name, such as the 1 of `tmp1`.
    pub number: bool,
    /// Whether it must name particles, such as `:n`. It may not otherwise.
    pub particles: bool,
}

/// Whether a parameter's data is required, optional, or not given at all.
#[derive(Clone, Copy, Debug, Default, PartialEq, Eq)]
pub enum DataKind {
    /// The usual `name=data`, where the data must be given.
    #[default]
    Required,
    /// The data may be left out, as in the `m` of `C m`.
    Optional,
    /// There is no data, as in `print`.
    Absent,
}

/// The parameter names one type of input allows.
pub trait ParameterName: Copy + FromStr<Err: std::error::Error + Send + Sync + 'static> {
    /// The name in lower case.
    fn name(self) -> &'static str;

    fn rules(self) -> ClassifierRules;

    /// Whether the data is required, optional, or absent. Most names require it.
    fn data_kind(self) -> DataKind {
        DataKind::Required
    }

    /// Parses what follows the separator. The rule depends on the name; see the impl for
    /// each one.
    fn data<P: Padding>(self, input: &mut &str) -> ModalResult<SyntaxNodeEnum>;

    /// Parses a classifier, such as `*fill` or `imp:n,p`, without what follows it.
    ///
    /// ```text
    /// classifier = '*'? name digit* ( ':' [^ \t\n=$&]+ )?
    /// name       = [a-zA-Z]+   (* must be a known name, and the rules must allow the parts *)
    /// ```
    fn classifier(input: &mut &str) -> ModalResult<(Self, ClassifierNode)> {
        let start = *input;
        let star = opt(literal("*")).parse_next(input)?;
        let (word, name) = take_while(1.., AsChar::is_alpha)
            .try_map(|word: &str| word.parse::<Self>().map(|name| (word, name)))
            .parse_next(input)?;
        let number = opt(digit1).parse_next(input)?;
        let particles = opt((":", take_till(1.., (' ', '\t', '\n', '=', '$', '&'))).take())
            .parse_next(input)?;

        // the name is known, so anything wrong from here on is an error
        let wrong = || {
            let mut error = ContextError::new();
            error.push(StrContext::Label("classifier"));
            ErrMode::Cut(error)
        };
        let rules = name.rules();
        if (star.is_some() && !rules.star)
            || (number.is_some() && !rules.number)
            || particles.is_some() != rules.particles
        {
            *input = start;
            return Err(wrong());
        }

        let mut classifier = ClassifierNode::new(share(ValueNode::from_token_str(word, None)));
        classifier.set_modifier(star.map(|star| share(ValueNode::from_token_str(star, None))));
        if let Some(digits) = number {
            let number = ValueNode::from_token_i64(digits, None).map_err(|_| wrong())?;
            classifier.set_number(Some(share(number)));
        }
        classifier.set_particles(particles.map(|token| share(ParticleNode::new(token))));
        Ok((name, classifier))
    }

    /// What a parameter with this name and `classifier` is looked up by.
    fn key(self, classifier: &ClassifierNode) -> ParameterKey {
        let mut name = self.name().to_string();
        if let Some(particles) = classifier.particles() {
            name.push_str(&particles.lock().unwrap().format(Tolerances::default()).0);
        }
        let number = classifier
            .number()
            .and_then(|number| number.lock().unwrap().get_value_as_i64())
            .and_then(|number| u64::try_from(number).ok());
        ParameterKey::new(&name, number)
    }
}

impl ParameterName for CellParameter {
    fn name(self) -> &'static str {
        self.as_str()
    }

    fn rules(self) -> ClassifierRules {
        use CellParameter::*;
        let rules = ClassifierRules::default();
        match self {
            Imp | Ext | Fcl | Elpt | Unc => ClassifierRules {
                particles: true,
                ..rules
            },
            Wwn | Dxc => ClassifierRules {
                number: true,
                particles: true,
                ..rules
            },
            Tmp | Pd => ClassifierRules {
                number: true,
                ..rules
            },
            Fill | Trcl => ClassifierRules {
                star: true,
                ..rules
            },
            Vol | Pwt | Nonu | U | Lat | Cosy | Bflcl => rules,
        }
    }

    /// The rule for each name in `CellParameter`.
    ///
    /// ```text
    /// data = real_sequence        (* imp, vol, pwt, fcl, wwn, dxc, pd, tmp, elpt *)
    ///      | integer_sequence     (* u *)
    ///      | uinteger_sequence    (* lat, nonu, cosy, bflcl, unc, and trcl without a transform *)
    ///      | word                 (* ext *)
    ///      | transform            (* trcl, in parentheses *)
    ///      | fill                 (* fill *)
    /// ```
    fn data<P: Padding>(self, input: &mut &str) -> ModalResult<SyntaxNodeEnum> {
        use CellParameter::*;
        match self {
            Imp | Vol | Pwt | Fcl | Wwn | Dxc | Pd | Tmp | Elpt => {
                real_sequence::<P>.map(Into::into).parse_next(input)
            }
            U => integer_sequence::<P>.map(Into::into).parse_next(input),
            Lat | Nonu | Cosy | Bflcl | Unc => {
                uinteger_sequence::<P>.map(Into::into).parse_next(input)
            }
            Ext => word::<P>.map(Into::into).parse_next(input),
            // the number of a transform, or the transform itself. 0 is the default.
            Trcl if input.starts_with('(') => transform::<P>.map(Into::into).parse_next(input),
            Trcl => uinteger_sequence::<P>.map(Into::into).parse_next(input),
            Fill => fill::<P>.map(Into::into).parse_next(input),
        }
    }
}

impl ParameterName for LikeParameter {
    fn name(self) -> &'static str {
        self.as_str()
    }

    fn rules(self) -> ClassifierRules {
        match self {
            Self::Mat | Self::Rho => ClassifierRules::default(),
            Self::Cell(parameter) => parameter.rules(),
        }
    }

    /// The rule for each name in `LikeParameter`: `mat` and `rho`, and the rules of
    /// `CellParameter` for the rest.
    ///
    /// ```text
    /// data = uinteger             (* mat *)
    ///      | negatable_float      (* rho *)
    ///      | (* as for CellParameter *)
    /// ```
    fn data<P: Padding>(self, input: &mut &str) -> ModalResult<SyntaxNodeEnum> {
        match self {
            // 0 makes the cell a void
            Self::Mat => uinteger::<P>.map(Into::into).parse_next(input),
            Self::Rho => negatable_float::<P>.map(Into::into).parse_next(input),
            Self::Cell(parameter) => parameter.data::<P>(input),
        }
    }
}

impl ParameterName for MessageParameter {
    fn name(self) -> &'static str {
        self.as_str()
    }

    fn rules(self) -> ClassifierRules {
        ClassifierRules::default()
    }

    /// Options such as `print` have no data, and `c` may leave out its dump number.
    fn data_kind(self) -> DataKind {
        use MessageParameter::*;
        match self {
            Balance | Eol | Fatal | Notek | Print => DataKind::Absent,
            C => DataKind::Optional,
            Cn | Dbug | Tasks => DataKind::Required,
            _ => DataKind::Required,
        }
    }

    /// The rule for each name in `MessageParameter`.
    ///
    /// ```text
    /// data = word                (* a file name, as in o=sphere.o *)
    ///      | uinteger            (* cn, c, dbug and tasks *)
    ///      | (* none *)          (* balance, eol, fatal, notek and print *)
    /// ```
    fn data<P: Padding>(self, input: &mut &str) -> ModalResult<SyntaxNodeEnum> {
        use MessageParameter::*;
        match self {
            C | Cn | Dbug | Tasks => uinteger::<P>.map(Into::into).parse_next(input),
            Balance | Eol | Fatal | Notek | Print => Err(ErrMode::Backtrack(ContextError::new())),
            _ => word::<P>.map(Into::into).parse_next(input),
        }
    }
}

/// A word, such as the `.7X` of `ext`.
///
/// ```text
/// word = [^ \t\n$&]+
/// ```
fn word<P: Padding>(input: &mut &str) -> ModalResult<ValueNode> {
    node::<P>(
        take_till(1.., (' ', '\t', '\n', '$', '&')),
        |word, padding| Ok(ValueNode::from_token_str(word, padding)),
    )
    .parse_next(input)
}

/// A transform in parentheses: its number, or its entries.
///
/// ```text
/// transform = '(' sequence ')'   (* real values, with jumps; a lone 0 is an error *)
/// ```
fn transform<P: Padding>(input: &mut &str) -> ModalResult<SyntaxNode> {
    let open = punctuation::<P>("(").parse_next(input)?;
    let start = *input;
    let data = cut_err(sequence::<P, Real, true>)
        .context(StrContext::Label("transform"))
        .parse_next(input)?;
    // a lone entry is the number of a transform
    let lone = (data.len() == 1)
        .then(|| data.get(0).and_then(ListItem::as_value))
        .flatten();
    if lone.is_some_and(|value| value.lock().unwrap().get_value_as_f64() == Some(0.0)) {
        return Err(zero_id(input, start));
    }
    let close = cut_err(punctuation::<P>(")"))
        .context(StrContext::Label("transform"))
        .context(StrContext::Expected(StrContextValue::CharLiteral(')')))
        .parse_next(input)?;

    let mut node = SyntaxNode::default();
    node.insert("open", open.into());
    node.insert("data", data.into());
    node.insert("close", close.into());
    Ok(node)
}

/// The bounds of a lattice in one direction, such as `-1:2`.
///
/// ```text
/// index_pair = integer ':' integer
/// ```
fn index_pair<P: Padding>(input: &mut &str) -> ModalResult<SyntaxNode> {
    let min = integer::<P>.parse_next(input)?;
    let separator = punctuation::<P>(":").parse_next(input)?;
    let max = cut_err(integer::<P>)
        .context(StrContext::Label("lattice index"))
        .parse_next(input)?;

    let mut node = SyntaxNode::default();
    node.insert("min", min.into());
    node.insert("separator", separator.into());
    node.insert("max", max.into());
    Ok(node)
}

/// The data of a `fill`: a universe and maybe a transform, or the bounds of a lattice
/// and its universes.
///
/// TODO: of the transforms on elements of a lattice, only one after the last universe
/// is parsed, as in `montepy/input_parser/cell_parser.py`.
///
/// ```text
/// fill = index_pair index_pair index_pair uinteger_sequence transform?   (* a lattice *)
///      | uinteger transform?                                          (* one universe *)
/// ```
fn fill<P: Padding>(input: &mut &str) -> ModalResult<SyntaxNode> {
    let mut indices = SyntaxNode::default();
    let mut transformation = SyntaxNode::default();
    let universes = if let Some(x) = opt(index_pair::<P>).parse_next(input)? {
        indices.insert("x", x.into());
        for direction in ["y", "z"] {
            let pair = cut_err(index_pair::<P>)
                .context(StrContext::Label("lattice index"))
                .parse_next(input)?;
            indices.insert(direction, pair.into());
        }
        let universes = cut_err(uinteger_sequence::<P>)
            .context(StrContext::Label("lattice universes"))
            .parse_next(input)?;
        if input.starts_with('(') {
            transformation = transform::<P>(input)?;
            if input.starts_with(|next: char| next.is_ascii_digit()) {
                return Err(unsupported(input, "transforms on lattice elements"));
            }
        }
        universes
    } else {
        let universe: ListNode = repeat(1..=1, uinteger::<P>).parse_next(input)?;
        if input.starts_with('(') {
            transformation = transform::<P>(input)?;
        }
        universe
    };

    let mut node = SyntaxNode::default();
    node.insert("indices", indices.into());
    node.insert("universes", universes.into());
    node.insert("transform", transformation.into());
    Ok(node)
}

/// What is between a parameter's classifier and its data: padding, an `=`, or both.
///
/// ```text
/// separator = padding? '='? padding?   (* at least one of them *)
/// ```
fn separator<P: Padding>(input: &mut &str) -> ModalResult<PaddingNode> {
    let start = input.len();
    let before = opt(padding::<P>).parse_next(input)?.flatten();
    let equals = opt(literal("=")).parse_next(input)?;
    let after = opt(padding::<P>).parse_next(input)?.flatten();
    if input.len() == start {
        return Err(ErrMode::Backtrack(ContextError::new()));
    }

    let mut node = before.unwrap_or_default();
    node.accumulate(equals.and_then(P::make_whitespace));
    if let Some(after) = after {
        node.extend(after);
    }
    Ok(node)
}

/// One parameter, and what it's looked up by.
///
/// ```text
/// parameter = classifier separator data
/// ```
pub fn parameter<K: ParameterName, P: Padding>(
    input: &mut &str,
) -> ModalResult<(ParameterKey, SyntaxNode)> {
    let (name, classifier) = K::classifier(input)?;
    let key = name.key(&classifier);
    let mut node = SyntaxNode::default();
    node.insert("classifier", classifier.into());
    match name.data_kind() {
        DataKind::Required => {
            let separator = cut_err(separator::<P>)
                .context(StrContext::Label("parameter"))
                .context(StrContext::Expected(StrContextValue::Description(
                    "`=` or a space",
                )))
                .parse_next(input)?;
            node.insert("seperator", separator.into());
            let data = cut_err(|input: &mut &str| name.data::<P>(input))
                .context(StrContext::Label("parameter data"))
                .parse_next(input)?;
            node.insert("data", data);
        }
        DataKind::Optional | DataKind::Absent => {
            // a name with no data may still be followed by padding, so it may be the last
            if let Some(separator) = opt(separator::<P>).parse_next(input)? {
                node.insert("seperator", separator.into());
            }
            if name.data_kind() == DataKind::Optional {
                if let Some(data) =
                    opt(|input: &mut &str| name.data::<P>(input)).parse_next(input)?
                {
                    node.insert("data", data);
                }
            }
        }
    }
    Ok((key, node))
}

/// Zero or more parameters.
///
/// A name that isn't a `K` ends the list. Giving a parameter twice is an error.
///
/// ```text
/// parameters = parameter*
/// ```
pub fn parameters<K: ParameterName, P: Padding>(input: &mut &str) -> ModalResult<ParametersNode> {
    let mut parameters = ParametersNode::default();
    loop {
        let start = *input;
        let Some((key, node)) = opt(parameter::<K, P>).parse_next(input)? else {
            return Ok(parameters);
        };
        parameters
            .append_keyed(key, share(node), false)
            .map_err(|error| {
                *input = start;
                ErrMode::Cut(ContextError::from_external_error(input, error))
            })?;
    }
}

#[cfg(test)]
mod test {
    use super::*;
    use crate::parser::error::Source;

    fn parse(text: &str) -> (ParameterKey, SyntaxNode) {
        parameter::<CellParameter, Cst>.parse(text).unwrap()
    }

    #[test]
    fn test_parameter_writes_what_was_read() {
        for text in [
            "imp:n=1",
            "IMP:N,P 0.5 ",
            "vol = 1.5 $ a\n",
            "u=-1",
            "lat\n     1",
            "fill=2",
            "*FILL=3 ",
            "tmp1=2.53-8",
            "TMP 1 2 3",
            "pwt=-1",
            "ext:n .7X ",
            "fcl:n=1",
            "wwn1:n=0.5",
            "wwn:p 1 2",
            "dxc1:n=.5",
            "nonu=2",
            "pd12=0",
            "elpt:n=0.1",
            "cosy=1",
            "bflcl=2",
            "unc:n=0",
            "trcl=3",
            "trcl=0",
            "*TRCL = ( 0 0 1 ) ",
            "trcl=(1)",
            "fill=1 (2)",
            "*fill=1(0 0 5 10 80 90 100 10 90 90 90 0 1)",
            "fill=-1:0 0:1 0:0 1 2r 3 $ a\n",
            "lat=1",
            "fill=0:1 0:0 0:0 1 2 (5) ",
        ] {
            let (_, node) = parse(text);
            assert_eq!(node.format(Tolerances::default()).0, text);
        }
    }

    #[test]
    fn test_parameter_key() {
        for (text, name, number) in [
            ("IMP:N,P=1", "imp:n,p", None),
            ("*fill=2", "fill", None),
            ("Tmp12=1", "tmp", Some(12)),
            ("tmp=1", "tmp", None),
        ] {
            let (key, node) = parse(text);
            assert_eq!(key, ParameterKey::new(name, number), "{text}");
            // the same as what `ParametersNode` finds in the tree
            assert_eq!(ParameterKey::of(&node).unwrap(), key, "{text}");
        }
    }

    #[test]
    fn test_parameter_redundant() {
        let mut parameters = ParametersNode::default();
        parameters.append(share(parse("fill=1").1), false).unwrap();
        assert!(parameters.append(share(parse("*fill=2").1), false).is_err());
    }

    #[test]
    fn test_parameters() {
        for (text, length) in [
            ("", 0),
            ("u=1", 1),
            ("imp:n=1 imp:p=0 $ a\nc b\n     *fill=2 tmp1=1 tmp2=2\n", 5),
        ] {
            let list = parameters::<CellParameter, Cst>.parse(text).unwrap();
            assert_eq!(list.len(), length, "{text:?}");
            assert_eq!(list.format(Tolerances::default()).0, text);
        }
        // what isn't a parameter is left
        let mut input = "u=1 foo=2";
        parameters::<CellParameter, Cst>(&mut input).unwrap();
        assert_eq!(input, "foo=2");
    }

    #[test]
    fn test_parameters_given_twice() {
        let source = Source {
            path: "",
            first_line: 1,
        };
        for text in ["fill=1\n     *fill=2", "imp:n=1\n     IMP:N=2 u=1"] {
            let error = crate::parser::error::parse(parameters::<CellParameter, Cst>, text, source)
                .unwrap_err();
            assert_eq!((error.line, error.column), (2, 6), "{error}");
            assert!(error.message.contains("multiple values"), "{error}");
        }
    }

    #[test]
    fn test_parameter_bad() {
        for text in [
            "foo=1",
            "un=1",
            "*vol=1",
            "u1=1",
            "imp=1",
            "vol:n=1",
            "u1",
            "vol",
            "vol=",
            "vol==1",
            "lat=-1",
            "fill=1 2",
            "fill=1 (0)",
            "fill=1 (2",
            "fill=0:1 0:0 1 2",
            "fill=0:1 0:0 0:0 1 (2) 3",
            "trcl=(0)",
        ] {
            let result = parameter::<CellParameter, Cst>.parse(text);
            assert!(result.is_err(), "{text:?}");
        }
    }

    #[test]
    fn test_parameter_errors_are_not_backtracked() {
        for (text, message) in [
            ("vol=1 fill=x", "invalid parameter data"),
            ("vol=1 *u=2", "invalid classifier"),
            ("vol=1 lat", "invalid parameter\nexpected `=` or a space"),
            ("vol=1 u=1 2j", "jumps aren't allowed here"),
        ] {
            let parameters: ModalResult<Vec<_>> =
                repeat(1.., parameter::<CellParameter, Cst>).parse_next(&mut &*text);
            let Err(ErrMode::Cut(error)) = parameters else {
                panic!("{text:?} should stop the parse");
            };
            assert!(error.to_string().contains(message), "{text:?}: {error}");
        }
    }

    #[test]
    fn test_parameter_stops_at_the_next() {
        for next in ["vol=1", "*fill=2", "elpt:n=1", "imp:n=1", "ext:n=s"] {
            let text = format!("u=1 {next}");
            let mut input = text.as_str();
            parameter::<CellParameter, Cst>(&mut input).unwrap();
            assert_eq!(input, next);
        }
    }
}
