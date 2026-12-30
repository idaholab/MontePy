//! Padding: everything that doesn't carry a value, such as spaces and comments.

use crate::syntax_node::constants::BLANK_SPACE_CONTINUE;
use crate::syntax_node::output::Output;
use crate::syntax_node::syntax_node::{LineExpansion, Node, Shared, Tolerances, share};

use regex::Regex;
use serde::{Deserialize, Serialize};

use std::fmt;
use std::sync::{Arc, LazyLock};

use winnow::stream::Accumulate;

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
    delimiter: Box<str>,
    data: Box<str>,
}

impl CommentNode {
    /// A token that doesn't look like a comment is kept whole as the delimiter.
    pub fn new(token: &str) -> Self {
        let (delimiter, data) = match COMMENT_MATCHER.captures(token) {
            Some(captures) => (
                captures.name("delim").map_or("", |m| m.as_str()),
                captures.name("contents").map_or("", |m| m.as_str()),
            ),
            None => (token, ""),
        };
        Self {
            delimiter: delimiter.into(),
            data: data.into(),
        }
    }

    pub fn parsed((delimiter, data): (&str, &str)) -> Self {
        Self {
            delimiter: delimiter.into(),
            data: data.into(),
        }
    }

    pub fn delimiter(&self) -> &str {
        &self.delimiter
    }

    /// The text of the comment, without its delimiter.
    pub fn contents(&self) -> &str {
        &self.data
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
    fn format_into(
        &self,
        out: &mut Output,
        _tolerances: Tolerances,
        _expansions: &mut Vec<LineExpansion>,
    ) {
        out.push_comment(self.delimiter(), self.contents());
    }
    // a comment holds no other nodes
    fn comments(&self) -> Vec<Shared<CommentNode>> {
        Vec::new()
    }

    fn trailing_comment(&self) -> Option<Vec<PaddingElement>> {
        None
    }

    fn delete_trailing_comment(&mut self) {}

    fn grab_beginning_comment(
        &mut self,
        extra: Vec<PaddingElement>,
    ) -> Option<Vec<PaddingElement>> {
        Some(extra)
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
    /// A newline on its own, or text without one.
    pub(crate) fn from_text(text: &str) -> Self {
        if text == "\n" {
            Self::NewLine
        } else {
            Self::from_line(text)
        }
    }

    /// Classifies text that has no newline in it.
    fn from_line(line: &str) -> Self {
        if line.trim().is_empty() {
            Self::Space(line.into())
        } else {
            Self::Text(line.into())
        }
    }

    pub(crate) fn from_comment(comment: CommentNode) -> Self {
        Self::Comment(share(comment))
    }

    /// The element's text, or `None` for a comment.
    fn text(&self) -> Option<&str> {
        match self {
            Self::Space(span) | Self::Text(span) => Some(span),
            Self::NewLine => Some("\n"),
            Self::Comment(_) => None,
        }
    }

    fn write_to(&self, out: &mut Output) {
        match self {
            Self::Comment(comment) => {
                let comment = comment.lock().unwrap();
                out.push_comment(comment.delimiter(), comment.contents());
            }
            other => out.push_str(other.text().unwrap_or_default()),
        }
    }
}

/// A run of padding elements, in order.
#[derive(Clone, Debug, Default, Serialize, Deserialize)]
pub struct PaddingNode {
    nodes: Vec<PaddingElement>,
}

impl PaddingNode {
    /// Padding made from the given text.
    pub fn new(text: &str) -> Self {
        let mut padding = Self::default();
        padding.append_text(text);
        padding
    }

    pub fn with_capacity(size: usize) -> Self {
        Self {
            nodes: Vec::<PaddingElement>::with_capacity(size),
        }
    }

    pub fn append(&mut self, elem: PaddingElement) {
        self.nodes.push(elem)
    }

    /// Adds text that isn't a comment, giving each newline its own element.
    pub fn append_text(&mut self, text: &str) {
        if !text.contains('\n') {
            self.nodes.push(PaddingElement::from_line(text));
            return;
        }
        for piece in text.split_inclusive('\n') {
            let line = piece.strip_suffix('\n');
            let content = line.unwrap_or(piece);
            if !content.is_empty() {
                self.nodes.push(PaddingElement::from_line(content));
            }
            if line.is_some() {
                self.nodes.push(PaddingElement::NewLine);
            }
        }
    }

    pub fn append_comment(&mut self, token: &str) {
        self.nodes
            .push(PaddingElement::Comment(share(CommentNode::new(token))));
    }

    /// Adds a comment that has lost its place.
    pub(crate) fn push_moved_comment(&mut self, comment: Shared<CommentNode>) {
        if !matches!(self.nodes.last(), Some(PaddingElement::Space(_))) {
            self.append_text(" ");
        }
        self.nodes.push(PaddingElement::Comment(comment));
    }

    /// Moves all of `other`'s elements to the end of this node.
    pub fn extend(&mut self, other: PaddingNode) {
        self.nodes.extend(other.nodes);
    }

    /// Replaces every element.
    pub fn set_elements(&mut self, elements: Vec<PaddingElement>) {
        self.nodes = elements;
    }

    pub fn elements(&self) -> &[PaddingElement] {
        &self.nodes
    }

    /// The number of elements.
    pub fn len(&self) -> usize {
        self.nodes.len()
    }

    pub fn is_empty(&self) -> bool {
        self.nodes.is_empty()
    }

    /// Whether element `i` is only spaces, or `None` if there's no element `i`.
    pub fn is_space(&self, i: usize) -> Option<bool> {
        self.nodes
            .get(i)
            .map(|node| matches!(node, PaddingElement::Space(_)))
    }

    /// Whether there's any space outside of comments.
    pub fn has_space(&self) -> bool {
        self.nodes
            .iter()
            .any(|node| matches!(node, PaddingElement::Space(_)))
    }

    /// The text of element `i`, or `None` if it's a comment or doesn't exist.
    pub fn text(&self, i: usize) -> Option<&str> {
        self.nodes.get(i).and_then(PaddingElement::text)
    }

    /// The text of every element from `start` on.
    pub fn format_from(&self, start: usize) -> String {
        let mut out = Output::default();
        self.write_from(start, &mut out);
        out.into_string()
    }

    /// Appends the text of every element from `start` on to `out`.
    pub fn write_from(&self, start: usize, out: &mut Output) {
        for node in self.nodes.iter().skip(start) {
            node.write_to(out);
        }
    }

    /// Where the first `c` style comment is.
    fn first_c_comment(&self) -> Option<usize> {
        self.nodes.iter().position(|node| {
            matches!(node, PaddingElement::Comment(comment) if !comment.lock().unwrap().is_dollar())
        })
    }

    /// Whether a comment would swallow whatever is written after this padding, as in
    /// `imp:n=1 $ grave yard Vol=1`.
    pub fn has_graveyard_comment(&self) -> bool {
        let last_comment = self
            .nodes
            .iter()
            .rposition(|node| matches!(node, PaddingElement::Comment(_)));
        match last_comment.map(|i| &self.nodes[i..]) {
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

impl Accumulate<Option<PaddingElement>> for PaddingNode {
    fn initial(capacity: Option<usize>) -> Self {
        Self::with_capacity(capacity.unwrap_or(0))
    }

    fn accumulate(&mut self, acc: Option<PaddingElement>) {
        if let Some(node) = acc {
            self.append(node);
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
    fn format_into(
        &self,
        out: &mut Output,
        _tolerances: Tolerances,
        _expansions: &mut Vec<LineExpansion>,
    ) {
        self.write_from(0, out);
    }
    fn comments(&self) -> Vec<Shared<CommentNode>> {
        self.nodes
            .iter()
            .filter_map(|node| match node {
                PaddingElement::Comment(comment) => Some(Arc::clone(comment)),
                _ => None,
            })
            .collect()
    }

    fn trailing_comment(&self) -> Option<Vec<PaddingElement>> {
        self.first_c_comment().map(|i| self.nodes[i..].to_vec())
    }

    fn delete_trailing_comment(&mut self) {
        if let Some(i) = self.first_c_comment() {
            self.nodes.truncate(i);
        }
    }

    fn grab_beginning_comment(
        &mut self,
        mut extra: Vec<PaddingElement>,
    ) -> Option<Vec<PaddingElement>> {
        if extra
            .last()
            .is_some_and(|last| !matches!(last, PaddingElement::NewLine))
        {
            extra.push(PaddingElement::NewLine);
        }
        extra.append(&mut self.nodes);
        self.nodes = extra;
        None
    }
}

#[cfg(test)]
mod test {
    //! Cases ported from `tests/test_syntax_parsing.py`.
    use super::*;

    fn comment(text: &str) -> CommentNode {
        CommentNode::new(text)
    }

    #[test]
    fn append_splits_on_newlines() {
        let mut padding = PaddingNode::new(" ");
        for (text, length) in [("\n", 2), (" ", 3), (" \n", 5)] {
            padding.append_text(text);
            assert_eq!(padding.len(), length);
        }
        padding.append_comment("$ hi");
        assert_eq!(padding.len(), 6);
        assert_eq!(padding.format_from(0), " \n  \n$ hi");
    }

    #[test]
    fn append_keeps_consecutive_newlines() {
        let padding = PaddingNode::new(" \n\n     ");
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
        padding.append_comment("$ hi");
        assert_eq!(padding.is_space(0), Some(false));
        assert_eq!(padding.is_space(5), None);
        assert!(!padding.has_space());
        padding.append_text("    ");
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
        padding.append_comment("$ keep");
        assert!(padding.trailing_comment().is_none());
        padding.append_text("\n");
        padding.append_comment("c drop");
        padding.append_text("\n");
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
        extra.append_comment("c hi");
        extra.append_text("\n");
        extra.append_comment("c foo");
        let mut padding = PaddingNode::new(" ");
        padding.grab_beginning_comment(extra.elements().to_vec());
        assert_eq!(padding.len(), 5);
        assert_eq!(padding.format_from(0), "c hi\nc foo\n ");
    }

    #[test]
    fn graveyard_comment() {
        let mut padding = PaddingNode::new(" ");
        assert!(!padding.has_graveyard_comment());
        padding.append_comment("$ test");
        assert!(padding.has_graveyard_comment());
        padding.append_text(" ");
        assert!(padding.has_graveyard_comment());
        padding.append_text("\n");
        assert!(!padding.has_graveyard_comment());

        let mut lone = PaddingNode::default();
        lone.append_comment("C\n");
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
        padding.append_comment("$ hi");
        let tolerances = Tolerances::default();
        assert_eq!(padding.format(tolerances), (" $ hi".to_string(), None));
        assert_eq!(
            comment("c hi").format(tolerances),
            ("c hi".to_string(), None)
        );
        assert_eq!(padding.text(1), None);
    }
}
