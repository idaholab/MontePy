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

pub mod cell;
pub(crate) mod error;
mod geometry;
mod parameters;
pub mod primitives;
mod sequences;
pub mod surface;
pub mod text_block;

use crate::file_reader::*;
use crate::mcnp_input::mcnp_input::{BlockType, Input, InputFile};
use rayon::prelude::*;

use std::fs::File;
use std::io;
use std::path::Path;
use std::sync::mpsc;
use std::thread::spawn;

pub fn parse_file(
    path: &Path,
    jit_parse: bool,
    n_processes: Option<usize>,
    cst_parse: bool,
    start_block: Option<BlockType>,
    version: McnpVersion,
) -> Result<(), ReadError> {
    parse_stream(
        Source::Path(path.to_path_buf()),
        Some(InputFile::new(Some(path.to_path_buf()))),
        jit_parse,
        n_processes,
        cst_parse,
        start_block,
        version,
    )
}

pub fn parse_stream(
    source: Source,
    input_file: Option<InputFile>,
    jit_parse: bool,
    n_processes: Option<usize>,
    cst_parse: bool,
    start_block: Option<BlockType>,
    version: McnpVersion,
) -> Result<(), ReadError> {
    let (chunk_rx, reader_handle) = spawn_reader(source, start_block, version);
    let max_batch = n_processes.unwrap_or(1) * 2;
    while let Ok(first) = chunk_rx.recv() {
        let batch: Vec<_> = std::iter::once(first)
            .chain(chunk_rx.try_iter().take(max_batch - 1))
            .collect();
        let parsed: Vec<_> = batch
            .into_par_iter()
            .map(|mut i| {
                if jit_parse {
                    i.parse::<primitives::Ast, primitives::Jit>()
                } else {
                    if cst_parse {
                        i.parse::<primitives::Cst, primitives::Full>()
                    } else {
                        i.parse::<primitives::AstComment, primitives::Full>()
                    }
                }
            })
            .collect();
    }

    reader_handle
        .join()
        .map_err(|_| ReadError::ReaderPanicked)??;
    Ok(())
}
