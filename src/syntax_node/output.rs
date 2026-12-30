//! The text being written, which keeps what follows a comment out of it.

use crate::syntax_node::constants::BLANK_SPACE_CONTINUE;
use std::fmt;
use std::ops::Deref;

/// Text built up by `format_into`.
///
/// A comment runs to the end of its line, so anything written after one must start a
/// new line. That line break is only written once there is something to put on it,
/// which never leaves a line holding only spaces. MCNP would read such a line as the
/// end of a block.
#[derive(Debug, Default)]
pub struct Output {
    text: String,
    open_comment: bool,
}

impl Output {
    pub fn push_str(&mut self, piece: &str) {
        if self.open_comment {
            self.before_writing(piece);
        }
        self.text.push_str(piece);
    }

    /// Ends the open comment if `piece` would otherwise become part of it.
    fn before_writing(&mut self, piece: &str) {
        match piece.chars().find(|&c| c != ' ') {
            // spaces alone can stay on the comment's line
            None => (),
            Some('\n') => self.open_comment = false,
            Some(_) => {
                self.close_comment();
                self.open_comment = false;
            }
        }
    }

    pub fn push(&mut self, character: char) {
        self.push_str(character.encode_utf8(&mut [0; 4]));
    }

    /// Writes a comment. A `c` comment is also given a line of its own.
    pub fn push_comment(&mut self, delimiter: &str, contents: &str) {
        if delimiter.contains('$') {
            self.close_comment();
        } else if !self.text.is_empty() && !self.text.ends_with('\n') {
            self.text.push('\n');
        }
        self.text.push_str(delimiter);
        self.text.push_str(contents);
        self.open_comment = !self.text.ends_with('\n');
    }

    /// Starts a continuation line, if a comment would swallow what comes next.
    pub fn close_comment(&mut self) {
        if std::mem::take(&mut self.open_comment) {
            self.text.push('\n');
            self.text
                .extend(std::iter::repeat_n(' ', BLANK_SPACE_CONTINUE.into()));
        }
    }

    /// Puts a space at byte `index`, to keep apart what is on either side.
    pub fn insert_space(&mut self, index: usize) {
        self.text.insert(index, ' ');
    }

    pub fn into_string(self) -> String {
        self.text
    }
}

impl Deref for Output {
    type Target = str;

    fn deref(&self) -> &str {
        &self.text
    }
}

impl fmt::Write for Output {
    fn write_str(&mut self, piece: &str) -> fmt::Result {
        self.push_str(piece);
        Ok(())
    }
}

#[cfg(test)]
mod test {
    use super::*;

    fn after_comment(pieces: &[&str]) -> String {
        let mut out = Output::default();
        out.push_str("1 ");
        out.push_comment("$ ", "hi");
        for piece in pieces {
            out.push_str(piece);
        }
        out.into_string()
    }

    #[test]
    fn a_line_break_is_added_only_when_something_follows() {
        assert_eq!(after_comment(&[]), "1 $ hi");
        assert_eq!(after_comment(&[" ", ""]), "1 $ hi ");
        assert_eq!(after_comment(&["2"]), "1 $ hi\n     2");
        assert_eq!(after_comment(&[" ", "2", " 3"]), "1 $ hi \n     2 3");
    }

    #[test]
    fn a_written_newline_ends_the_comment() {
        assert_eq!(after_comment(&["\n", "     ", "2"]), "1 $ hi\n     2");
        assert_eq!(after_comment(&["  \n     2", "3"]), "1 $ hi  \n     23");
    }

    #[test]
    fn comments_dont_run_together() {
        let mut out = Output::default();
        out.push_str("1 ");
        out.push_comment("$ ", "a");
        out.push_comment("$ ", "b");
        out.push_comment("c ", "d");
        out.push_str("2");
        assert_eq!(&*out, "1 $ a\n     $ b\nc d\n     2");
    }
}
