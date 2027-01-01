//! The title and message blocks.
//!
//! The title is the first line of a problem, or the line after a message block. The
//! message block starts with `MESSAGE:`, and its entries are the execution line
//! options of manual section 4.4.1. It runs to a blank line, which the reader cuts out.
//!
//! The text is kept as it was read, so it can be written back exactly. The line
//! end of a title is not part of it.
//!
//! ```text
//! title    = [^\r\n]* line_end?
//! message  = 'message:' message_entries
//! line_end = '\r\n' | '\n'
//! ```

use crate::enums::MessageParameter;
use crate::parser::parameters::parameters;
use crate::parser::primitives::*;
use crate::syntax_node::syntax_node::SyntaxNode;
use crate::syntax_node::value_node::ValueNode;

use winnow::ModalResult;
use winnow::Parser;
use winnow::ascii::Caseless;
use winnow::combinator::{alt, opt};
use winnow::token::take_till;

/// The title of the problem, stored as `title`.
///
/// ```text
/// title = [^\r\n]* line_end?
/// ```
pub fn title(input: &mut &str) -> ModalResult<SyntaxNode> {
    let text = take_till(0.., ['\r', '\n']).parse_next(input)?;
    opt(alt(("\r\n", "\n"))).parse_next(input)?;
    let mut node = SyntaxNode::default();
    node.insert("title", ValueNode::new_as_str(text, None, true).into());
    Ok(node)
}

/// A message block: its keyword, stored as `keyword`, and its entries, stored as
/// `parameters`.
///
/// An entry is a file name with a value, such as `o=sphere.o`, or an option, such as
/// `tasks 4`. See [`MessageParameter`].
///
/// ```text
/// message = 'message:' parameters   (* parameters are the entries, see MessageParameter *)
/// ```
pub fn message<P: Padding>(input: &mut &str) -> ModalResult<SyntaxNode> {
    let keyword = node::<P>(Caseless("message:"), |token, padding| {
        Ok(ValueNode::from_token_str(token, padding))
    })
    .parse_next(input)?;
    let entries = parameters::<MessageParameter, P>.parse_next(input)?;
    let mut node = SyntaxNode::default();
    node.insert("keyword", keyword.into());
    node.insert("parameters", entries.into());
    Ok(node)
}

#[cfg(test)]
mod test {
    use super::*;
    use crate::mcnp_input::mcnp_input::{BlockType, Input, InputFile};
    use crate::parser::error::{Source, parse};
    use crate::parser::primitives::{Cst, Full};
    use crate::syntax_node::parameters_node::ParameterKey;
    use crate::syntax_node::syntax_node::{Node, Tolerances};
    use std::sync::Arc;

    fn written(node: &SyntaxNode) -> String {
        node.format(Tolerances::default()).0
    }

    fn source() -> Source<'static> {
        Source {
            path: "a.imcnp",
            first_line: 1,
        }
    }

    #[test]
    fn test_title_writes_what_was_read() {
        for (text, expected) in [
            ("title", "title"),
            ("title\n", "title"),
            ("title\r\n", "title"),
            ("  My  Problem \n", "  My  Problem "),
            ("", ""),
        ] {
            let node = parse(title, text, source()).unwrap_or_else(|error| panic!("{error}"));
            assert_eq!(written(&node), expected, "title of {text:?}");
        }
    }

    #[test]
    fn test_title_value() {
        let node = parse(title, "Godiva\n", source()).unwrap();
        let Some(crate::syntax_node::syntax_node::SyntaxNodeEnum::ValueNode(value)) =
            node.get("title")
        else {
            panic!("no title");
        };
        assert_eq!(value.lock().unwrap().get_value_as_str(), Some("Godiva"));
    }

    #[test]
    fn test_message_writes_what_was_read() {
        for text in [
            "Message: o=sphere.o r= sphere.r mctal= sphere.m\n",
            "message: ru=a.r\n",
            "MESSAGE:\n",
            "message:i=x tasks 4 print\n",
            "message: c 5 balance $ a comment\n",
            "message: o=sphere.o &\n   print\n",
            "message: comout=a.txt c\n",
        ] {
            let node =
                parse(message::<Cst>, text, source()).unwrap_or_else(|error| panic!("{error}"));
            assert_eq!(written(&node), text);
        }
    }

    #[test]
    fn test_message_entries_are_parameters() {
        let node = parse(message::<Cst>, "message: i=x tasks 4\n", source()).unwrap();
        let Some(crate::syntax_node::syntax_node::SyntaxNodeEnum::Parameters(entries)) =
            node.get("parameters")
        else {
            panic!("no parameters");
        };
        let entries = entries.lock().unwrap();
        assert_eq!(entries.len(), 2);
        assert!(entries.get(&ParameterKey::new("inp", None)).is_some());
        assert!(entries.get(&ParameterKey::new("tasks", None)).is_some());
    }

    #[test]
    fn test_message_names_may_be_prefixes_of_files() {
        // `o` is the only file name starting with o, and `mc` is mctal.
        for text in ["message: o=a\n", "message: mc=a\n", "message: ru=a\n"] {
            parse(message::<Cst>, text, source()).unwrap_or_else(|error| panic!("{error}"));
        }
    }

    #[test]
    fn test_message_abbreviation_is_the_same_entry() {
        // `i` and `inp` are the same file name, so giving both is an error
        let text = "message: i=a inp=b\n";
        let error = parse(message::<Cst>, text, source()).unwrap_err();
        assert!(error.to_string().contains("multiple values"), "{error}");
    }

    #[test]
    fn test_message_bad_entries() {
        for text in [
            "title\n",
            "mess: a\n",
            "message: hello\n",
            // `m` could be mctal, mdata or meshtal
            "message: m=a\n",
            // options are not abbreviated
            "message: bal\n",
            // a file name needs its value
            "message: o\n",
            // the mode options are not parsed yet
            "message: ixr\n",
            "message: tasks x\n",
        ] {
            assert!(parse(message::<Cst>, text, source()).is_err(), "{text:?}");
        }
    }

    #[test]
    fn test_message_and_title_parse_through_input() {
        let file = Arc::new(InputFile::new(None));
        for (block_type, text) in [
            (BlockType::Message, "Message: o=a tasks 2\n"),
            (BlockType::Title, "title\n"),
        ] {
            let mut input = Input::new(Arc::clone(&file), block_type, 1, text.into());
            input
                .parse::<Cst, Full>()
                .unwrap_or_else(|error| panic!("{error}"));
            assert!(input.input_text().is_none(), "{text:?} was not parsed");
            assert!(input.root_node().is_some(), "{text:?} has no tree");
        }
    }
}
