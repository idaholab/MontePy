//! The `key=value` parameters of an input.

use crate::enums::CellParameter;
use crate::parser::primitives::*;
use crate::parser::sequences::*;
use crate::syntax_node::classifier_node::ClassifierNode;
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

/// The parameter names one type of input allows.
pub trait ParameterName: Copy + FromStr<Err: std::error::Error + Send + Sync + 'static> {
    /// The name in lower case.
    fn name(self) -> &'static str;

    fn rules(self) -> ClassifierRules;

    /// Parses what follows the separator.
    fn data<P: Padding>(self, input: &mut &str) -> ModalResult<SyntaxNodeEnum>;

    /// Parses a classifier, such as `*fill` or `imp:n,p`, without what follows it.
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
        let rules = ClassifierRules::default();
        match self {
            Self::Imp => ClassifierRules {
                particles: true,
                ..rules
            },
            Self::Fill => ClassifierRules {
                star: true,
                ..rules
            },
            Self::Tmp => ClassifierRules {
                number: true,
                ..rules
            },
            Self::Vol | Self::U | Self::Lat => rules,
        }
    }

    fn data<P: Padding>(self, input: &mut &str) -> ModalResult<SyntaxNodeEnum> {
        match self {
            Self::Imp | Self::Vol | Self::Tmp => {
                real_sequence::<P>.map(Into::into).parse_next(input)
            }
            Self::U => integer_sequence::<P>.map(Into::into).parse_next(input),
            Self::Lat => uinteger_sequence::<P>.map(Into::into).parse_next(input),
            Self::Fill => fill::<P>(input),
        }
    }
}

/// The data of a `fill`.
///
/// TODO: only a single universe. The lattice indices and the transform aren't parsed.
fn fill<P: Padding>(input: &mut &str) -> ModalResult<SyntaxNodeEnum> {
    let universes: crate::syntax_node::list_node::ListNode =
        repeat(1..=1, uinteger::<P>).parse_next(input)?;
    let mut node = SyntaxNode::default();
    node.insert("indices", SyntaxNode::default().into());
    node.insert("universes", universes.into());
    node.insert("transform", SyntaxNode::default().into());
    Ok(node.into())
}

/// What is between a parameter's classifier and its data: padding, an `=`, or both.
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
pub fn parameter<K: ParameterName, P: Padding>(
    input: &mut &str,
) -> ModalResult<(ParameterKey, SyntaxNode)> {
    let (name, classifier) = K::classifier(input)?;
    let key = name.key(&classifier);
    let mut node = SyntaxNode::default();
    node.insert("classifier", classifier.into());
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
    Ok((key, node))
}

/// Zero or more parameters.
///
/// A name that isn't a `K` ends the list. Giving a parameter twice is an error.
pub fn parameters<K: ParameterName, P: Padding>(input: &mut &str) -> ModalResult<ParametersNode> {
    let mut parameters = ParametersNode::default();
    loop {
        let start = *input;
        let Some((_, node)) = opt(parameter::<K, P>).parse_next(input)? else {
            return Ok(parameters);
        };
        parameters.append(share(node), false).map_err(|error| {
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
            "fill=1 (2)",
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
        for next in ["vol=1", "*fill=2", "elpt:n=1", "imp:n=1"] {
            let text = format!("u=1 {next}");
            let mut input = text.as_str();
            parameter::<CellParameter, Cst>(&mut input).unwrap();
            assert_eq!(input, next);
        }
    }
}
