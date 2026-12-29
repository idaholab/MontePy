//! Padding: everything that doesn't carry a value, such as spaces and comments.

use crate::syntax_node::constants::BLANK_SPACE_CONTINUE;
use crate::syntax_node::syntax_node::{Formatted, Node, Shared, Tolerances, share};
use crate::syntax_node::value_node::StrSpan;
use regex::Regex;
use serde::{Deserialize, Serialize};
use std::boxed::Box;
use std::fmt;
use std::sync::{Arc, LazyLock};

static COMMENT_MATCHER: LazyLock<Regex> = LazyLock::new(|| {
    // TODO move to parsing
    Regex::new(&format!(
        r"(?i)^(?P<delim>(\s{{0,{}}}C\s?)|(\$\s?))(?P<contents>.*)",
        BLANK_SPACE_CONTINUE - 1
    ))
    .unwrap()
});

/// One comment: either a `c` line or a `$` comment.
#[derive(Clone, Debug, Serialize, Deserialize)]
pub struct CommentNode {
    _delimiter: Box<str>,
    _data: Box<str>,
}

impl CommentNode {
    /// A token that doesn't look like a comment is kept whole as the delimiter.
    pub fn new(token: StrSpan) -> Self {
        let span =
            |start: usize, end: usize| token.sub_slice(token.start() + start, token.start() + end);
        let (delimiter, data) = match COMMENT_MATCHER.captures(token.to_str()) {
            Some(captures) => {
                let delimiter = &captures["delim"];
                let contents = captures.name("contents").map_or(0..0, |m| m.range());
                (span(0, delimiter.len()), span(contents.start, contents.end))
            }
            None => {
                let end = token.to_str().len();
                (span(0, end), span(end, end))
            }
        };
        Self {
            _delimiter: delimiter,
            _data: data,
        }
    }

    pub fn delimiter(&self) -> &str {
        self._delimiter.to_str()
    }

    /// The text of the comment, without its delimiter.
    pub fn contents(&self) -> &str {
        self._data.to_str()
    }

    /// Whether this is a `$` comment.
    pub fn is_dollar(&self) -> bool {
        self.delimiter().contains('$')
    }
}

impl fmt::Display for CommentNode {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        write!(f, "{}{}", self.delimiter(), self.contents())
    }
}

impl Node for CommentNode {
    fn format(&self, _tolerances: Tolerances) -> Formatted {
        (self.to_string(), None)
    }
}

#[derive(Clone, Debug, Serialize, Deserialize)]
pub enum PaddingElement {
    /// Only whitespace, without a newline. An empty string counts.
    Space(Box<str>),
    NewLine,
    /// Syntax without a value, such as `(`, `:`, `&` or ` = `.
    Text(Box<str>),
    /// Shared, so Python can hold the same comment that's in the tree.
    Comment(Shared<CommentNode>),
}

impl PaddingElement {
    /// Classifies text that has no newline in it.
    fn from_line(span: StrSpan) -> Self {
        if span.to_str().trim().is_empty() {
            Self::Space(span)
        } else {
            Self::Text(span)
        }
    }

    /// The element's text, or `None` for a comment.
    fn text(&self) -> Option<&str> {
        match self {
            Self::Space(span) | Self::Text(span) => Some(span.to_str()),
            Self::NewLine => Some("\n"),
            Self::Comment(_) => None,
        }
    }

    fn write_to(&self, out: &mut String) {
        match self {
            Self::Comment(comment) => {
                let comment = comment.lock().unwrap();
                out.push_str(comment.delimiter());
                out.push_str(comment.contents());
            }
            other => out.push_str(other.text().unwrap_or_default()),
        }
    }
}

/// A run of padding elements, in order.
#[derive(Clone, Debug, Default, Serialize, Deserialize)]
pub struct PaddingNode {
    _nodes: Vec<PaddingElement>,
}

fn whole_span(text: &str) -> StrSpan {
    StrSpan::new(&Arc::from(text), 0, text.len())
}

impl PaddingNode {
    /// Padding made from scratch. Parsed padding should use `append_span`, which
    /// doesn't copy the text.
    pub fn new(text: &str) -> Self {
        let mut padding = Self::default();
        padding.append(text);
        padding
    }

    pub fn append(&mut self, text: &str) {
        self.append_span(whole_span(text));
    }

    /// Adds text that isn't a comment, giving each newline its own element.
    pub fn append_span(&mut self, span: StrSpan) {
        if !span.to_str().contains('\n') {
            self._nodes.push(PaddingElement::from_line(span));
            return;
        }
        let mut start = span.start();
        for piece in span.to_str().split_inclusive('\n') {
            let line = piece.strip_suffix('\n');
            let length = line.unwrap_or(piece).len();
            if length > 0 {
                let part = span.sub_slice(start, start + length);
                self._nodes.push(PaddingElement::from_line(part));
            }
            if line.is_some() {
                self._nodes.push(PaddingElement::NewLine);
            }
            start += piece.len();
        }
    }

    pub fn append_comment(&mut self, token: StrSpan) {
        self._nodes
            .push(PaddingElement::Comment(share(CommentNode::new(token))));
    }

    /// Moves all of `other`'s elements to the end of this node.
    pub fn extend(&mut self, other: PaddingNode) {
        self._nodes.extend(other._nodes);
    }

    pub fn elements(&self) -> &[PaddingElement] {
        &self._nodes
    }

    /// The number of elements.
    pub fn len(&self) -> usize {
        self._nodes.len()
    }

    pub fn is_empty(&self) -> bool {
        self._nodes.is_empty()
    }

    /// Whether element `i` is only spaces, or `None` if there's no element `i`.
    pub fn is_space(&self, i: usize) -> Option<bool> {
        self._nodes
            .get(i)
            .map(|node| matches!(node, PaddingElement::Space(_)))
    }

    /// Whether there's any space outside of comments.
    pub fn has_space(&self) -> bool {
        self._nodes
            .iter()
            .any(|node| matches!(node, PaddingElement::Space(_)))
    }

    /// The text of element `i`, or `None` if it's a comment or doesn't exist.
    pub fn text(&self, i: usize) -> Option<&str> {
        self._nodes.get(i).and_then(PaddingElement::text)
    }

    /// The text of every element from `start` on.
    pub fn format_from(&self, start: usize) -> String {
        let mut out = String::new();
        for node in self._nodes.iter().skip(start) {
            node.write_to(&mut out);
        }
        out
    }

    pub fn comments(&self) -> Vec<Shared<CommentNode>> {
        self._nodes
            .iter()
            .filter_map(|node| match node {
                PaddingElement::Comment(comment) => Some(Arc::clone(comment)),
                _ => None,
            })
            .collect()
    }

    /// Where the first `c` style comment is.
    fn first_c_comment(&self) -> Option<usize> {
        self._nodes.iter().position(|node| {
            matches!(node, PaddingElement::Comment(comment) if !comment.lock().unwrap().is_dollar())
        })
    }

    /// Everything from the first `c` style comment on.
    pub fn trailing_comment(&self) -> Option<Vec<PaddingElement>> {
        self.first_c_comment().map(|i| self._nodes[i..].to_vec())
    }

    pub fn delete_trailing_comment(&mut self) {
        if let Some(i) = self.first_c_comment() {
            self._nodes.truncate(i);
        }
    }

    /// Puts `extra` at the start of this node, ending it with a newline.
    pub fn grab_beginning_comment(&mut self, mut extra: Vec<PaddingElement>) {
        if extra
            .last()
            .is_some_and(|last| !matches!(last, PaddingElement::NewLine))
        {
            extra.push(PaddingElement::NewLine);
        }
        extra.append(&mut self._nodes);
        self._nodes = extra;
    }

    /// Whether a comment would swallow whatever is written after this padding, as in
    /// `imp:n=1 $ grave yard Vol=1`.
    pub fn has_graveyard_comment(&self) -> bool {
        let last_comment = self
            ._nodes
            .iter()
            .rposition(|node| matches!(node, PaddingElement::Comment(_)));
        match last_comment.map(|i| &self._nodes[i..]) {
            None => false,
            // a `c\n` comment holds its own newline
            Some([PaddingElement::Comment(comment)]) => {
                !comment.lock().unwrap().to_string().ends_with('\n')
            }
            Some(trail) => !trail
                .iter()
                .any(|node| matches!(node, PaddingElement::NewLine)),
        }
    }
}

impl PartialEq<str> for PaddingNode {
    fn eq(&self, other: &str) -> bool {
        self.format_from(0) == other
    }
}

impl PartialEq for PaddingNode {
    fn eq(&self, other: &Self) -> bool {
        *self == *other.format_from(0).as_str()
    }
}

impl Node for PaddingNode {
    fn format(&self, _tolerances: Tolerances) -> Formatted {
        (self.format_from(0), None)
    }
}

#[cfg(test)]
mod test {
    //! Cases ported from `tests/test_syntax_parsing.py`.
    use super::*;

    fn comment(text: &str) -> CommentNode {
        CommentNode::new(whole_span(text))
    }

    #[test]
    fn append_splits_on_newlines() {
        let mut padding = PaddingNode::new(" ");
        for (text, length) in [("\n", 2), (" ", 3), (" \n", 5)] {
            padding.append(text);
            assert_eq!(padding.len(), length);
        }
        padding.append_comment(whole_span("$ hi"));
        assert_eq!(padding.len(), 6);
        assert_eq!(padding.format_from(0), " \n  \n$ hi");
    }

    #[test]
    fn append_span_takes_part_of_a_buffer() {
        let buffer: Arc<str> = Arc::from("12 \n\n     34");
        let mut padding = PaddingNode::default();
        padding.append_span(StrSpan::new(&buffer, 2, 10));
        let texts: Vec<_> = (0..padding.len()).map(|i| padding.text(i)).collect();
        assert_eq!(texts, [Some(" "), Some("\n"), Some("\n"), Some("     ")]);
    }

    #[test]
    fn what_counts_as_space() {
        for (text, expected) in [
            (" ", true),
            ("", true),
            ("\n", false),
            ("(", false),
            (" = ", false),
        ] {
            assert_eq!(
                PaddingNode::new(text).is_space(0),
                Some(expected),
                "{text:?}"
            );
        }
        let mut padding = PaddingNode::default();
        padding.append_comment(whole_span("$ hi"));
        assert_eq!(padding.is_space(0), Some(false));
        assert_eq!(padding.is_space(5), None);
        assert!(!padding.has_space());
        padding.append("    ");
        assert!(padding.has_space());
    }

    #[test]
    fn splits_comments() {
        for (text, delimiter, contents, is_dollar) in [
            ("$ hi", "$ ", "hi", true),
            ("$", "$", "", true),
            (" c hi", " c ", "hi", false),
            ("C\n", "C\n", "", false),
            ("c costs $5", "c ", "costs $5", false),
            ("    c indented $", "    c ", "indented $", false),
            ("not a comment", "not a comment", "", false),
        ] {
            let node = comment(text);
            assert_eq!(node.delimiter(), delimiter, "{text:?}");
            assert_eq!(node.contents(), contents, "{text:?}");
            assert_eq!(node.is_dollar(), is_dollar, "{text:?}");
            assert_eq!(node.to_string(), text);
        }
    }

    #[test]
    fn trailing_comment_starts_at_first_c_comment() {
        let mut padding = PaddingNode::new(" ");
        padding.append_comment(whole_span("$ keep"));
        assert!(padding.trailing_comment().is_none());
        padding.append("\n");
        padding.append_comment(whole_span("c drop"));
        padding.append("\n");
        assert_eq!(
            padding.trailing_comment().map(|elements| elements.len()),
            Some(2)
        );
        padding.delete_trailing_comment();
        assert_eq!(padding.format_from(0), " $ keep\n");
        assert_eq!(padding.comments().len(), 1);
    }

    #[test]
    fn grab_beginning_comment() {
        let mut extra = PaddingNode::default();
        extra.append_comment(whole_span("c hi"));
        extra.append("\n");
        extra.append_comment(whole_span("c foo"));
        let mut padding = PaddingNode::new(" ");
        padding.grab_beginning_comment(extra.elements().to_vec());
        assert_eq!(padding.len(), 5);
        assert_eq!(padding.format_from(0), "c hi\nc foo\n ");
    }

    #[test]
    fn graveyard_comment() {
        let mut padding = PaddingNode::new(" ");
        assert!(!padding.has_graveyard_comment());
        padding.append_comment(whole_span("$ test"));
        assert!(padding.has_graveyard_comment());
        padding.append(" ");
        assert!(padding.has_graveyard_comment());
        padding.append("\n");
        assert!(!padding.has_graveyard_comment());

        let mut lone = PaddingNode::default();
        lone.append_comment(whole_span("C\n"));
        assert!(!lone.has_graveyard_comment());
    }

    #[test]
    fn compares_by_text() {
        let padding = PaddingNode::new(" ");
        assert!(padding == *" ");
        assert!(padding != *" hi ");
        assert!(padding == PaddingNode::new(" "));
        let mut longer = padding.clone();
        longer.extend(PaddingNode::new("\n"));
        assert!(padding != longer);
    }

    #[test]
    fn format_writes_every_element() {
        let mut padding = PaddingNode::new(" ");
        padding.append_comment(whole_span("$ hi"));
        let tolerances = Tolerances::default();
        assert_eq!(padding.format(tolerances), (" $ hi".to_string(), None));
        assert_eq!(
            comment("c hi").format(tolerances),
            ("c hi".to_string(), None)
        );
        assert_eq!(padding.text(1), None);
    }
}
