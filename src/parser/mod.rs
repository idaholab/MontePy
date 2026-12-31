//! The parsers for the text of inputs.
//!
//! Grammar rules in the doc comments are written in EBNF:
//!
//! - `name = expression` defines a rule. A name in lower case is another rule here, or
//!   a description in words.
//! - `'text'` is literal text. `[a-z]` is one character from a set, and `[^...]` is one
//!   character not in it.
//! - `!x` is a lookahead that must not match. `&x` must match, and is not consumed.
//! - `a | b` is a choice, and `a b` a sequence. When the order of a choice matters,
//!   the comment says so: the first alternative that matches is taken.
//! - `x?`, `x*` and `x+` are optional, repeated, and one or more times.
//! - `(* text *)` is a comment.
//! - `sign = [+-]` and `digit = [0-9]`.
//! - Padding is left out of the rules: every token may be followed by padding, which
//!   `padding` matches.
//!
//! The rules are a summary. The code is the reference where they differ.

mod cell;
mod error;
mod geometry;
mod parameters;
mod primitives;
mod sequences;
mod surface_parser;
