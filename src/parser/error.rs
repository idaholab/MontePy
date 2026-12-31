//! Turns a failed parse into a message for the user, like `ParsingError` in
//! `montepy/exceptions.py`.

use std::fmt;

use annotate_snippets::{AnnotationKind, Level, Renderer, Snippet};
use winnow::Parser;
use winnow::error::{ContextError, ErrMode, ParseError};

/// A longer input only shows the lines around the problem.
const LINES_SHOWN_IN_FULL: usize = 10;

/// Where the text of an input came from.
#[derive(Clone, Copy, Debug)]
pub struct Source<'a> {
    /// The file, or `""` for an input that didn't come from one.
    pub path: &'a str,
    /// The line of the file the input starts on, counting from 1.
    pub first_line: usize,
}

/// An input that couldn't be parsed. `Display` shows the input with the problem marked.
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct ParsingError {
    pub path: String,
    /// The line of the file with the problem.
    pub line: usize,
    /// Counts characters from 1.
    pub column: usize,
    /// What's wrong, without the input.
    pub message: String,
    report: String,
}

impl fmt::Display for ParsingError {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        f.write_str(&self.report)
    }
}

impl std::error::Error for ParsingError {}

impl ParsingError {
    fn new(error: ParseError<&str, ContextError>, text: &str, source: Source) -> Self {
        let offset = error.offset();
        let rest = &text[offset..];
        let ended = rest.trim().is_empty();
        // mark the word the parse stopped on, or else just after the last one
        let span = if ended {
            let end = text.trim_end().len();
            end..end
        } else {
            let length = rest
                .find(|c: char| c.is_whitespace() || "=$():".contains(c))
                .unwrap_or(rest.len());
            let first = rest.chars().next().map_or(0, char::len_utf8);
            offset..offset + length.max(first)
        };
        let title = if ended {
            "the input ended prematurely".to_string()
        } else {
            format!("there was an error parsing {:?}", &text[span.clone()])
        };
        let mut detail = error.inner().to_string().replace('\n', ", ");
        if detail.is_empty() {
            detail = "not expected here".to_string();
        }

        let before = &text[..span.start];
        let line = source.first_line + before.matches('\n').count();
        let column = before.chars().rev().take_while(|c| *c != '\n').count() + 1;

        let mut snippet = Snippet::source(text)
            .line_start(source.first_line)
            .fold(text.lines().count() > LINES_SHOWN_IN_FULL)
            .annotation(AnnotationKind::Primary.span(span).label(detail.as_str()));
        if !source.path.is_empty() {
            snippet = snippet.path(source.path);
        }
        let report = [Level::ERROR.primary_title(title.as_str()).element(snippet)];
        let report = Renderer::plain().render(&report);

        Self {
            path: source.path.to_string(),
            line,
            column,
            message: format!("{title}: {detail}"),
            report,
        }
    }
}

/// Parses all of `text` with `parser`.
pub fn parse<'s, O>(
    mut parser: impl Parser<&'s str, O, ErrMode<ContextError>>,
    text: &'s str,
    source: Source,
) -> Result<O, ParsingError> {
    parser
        .parse(text)
        .map_err(|error| ParsingError::new(error, text, source))
}

#[cfg(test)]
mod test {
    use super::*;
    use crate::enums::CellParameter;
    use crate::parser::parameters::parameter;
    use crate::parser::primitives::Cst;
    use winnow::ModalResult;
    use winnow::combinator::repeat;

    fn parameters(input: &mut &str) -> ModalResult<Vec<()>> {
        repeat(1.., parameter::<CellParameter, Cst>.void()).parse_next(input)
    }

    fn fail(text: &str) -> ParsingError {
        let source = Source {
            path: "a.imcnp",
            first_line: 10,
        };
        parse(parameters, text, source).unwrap_err()
    }

    #[test]
    fn test_parsing_error_report() {
        let error = fail("vol=1 $ a\n     fill=x\n     u=2\n");
        let report = [
            "error: there was an error parsing \"x\"",
            "  --> a.imcnp:11:11",
            "   |",
            "10 | vol=1 $ a",
            "11 |      fill=x",
            "   |           ^ invalid parameter data",
            "12 |      u=2",
            "   |",
        ]
        .join("\n");
        assert_eq!(error.to_string().trim_end(), report);
    }

    #[test]
    fn test_parsing_error_position() {
        for (text, line, column, message) in [
            // left over
            ("vol=1 foo=2", 10, 7, "parsing \"foo\": not expected here"),
            (
                "vol=1\n     *u=2",
                11,
                6,
                "parsing \"*u\": invalid classifier",
            ),
            (
                "vol=1\n     lat\n",
                11,
                9,
                "ended prematurely: invalid parameter",
            ),
            // shortcuts are marked where they are, not after their padding
            (
                "vol=1 2j\n     u=1",
                10,
                7,
                "\"2j\": invalid parameter data",
            ),
            ("lat=1 0r\n     u=1", 10, 7, "a shortcut's count must be"),
            (
                "u=1 2i 2\n     lat=1",
                10,
                5,
                "\"2i\": invalid parameter data",
            ),
            (
                "u=1 2i 2.5\n     lat=1",
                10,
                8,
                "\"2.5\": invalid interpolate end value",
            ),
        ] {
            let error = fail(text);
            assert_eq!(
                (error.line, error.column),
                (line, column),
                "{text:?}\n{error}"
            );
            assert!(
                error.message.contains(message),
                "{text:?}: {}",
                error.message
            );
        }
    }

    #[test]
    fn test_parsing_error_without_a_file_or_of_a_long_input() {
        let source = Source {
            path: "",
            first_line: 1,
        };
        let text = format!("vol=1\n{}     foo", "     u=1\n".repeat(20));
        let report = parse(parameters, &text, source).unwrap_err().to_string();
        assert!(!report.contains("-->"), "{report}");
        assert!(report.contains("22 |      foo"), "{report}");
        assert!(!report.contains("vol"), "{report}");
    }
}
