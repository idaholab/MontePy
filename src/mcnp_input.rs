use pyo3::prelude::*;

#[pymodule]
pub mod mcnp_input {
    use crate::parser;
    use crate::parser::primitives::{Depth, Padding};
    use crate::syntax_node::syntax_node::SyntaxNode;
    use std::path::{Path, PathBuf};
    use std::sync::Arc;

    #[derive(Copy, Clone, Debug, PartialEq)]
    pub enum BlockType {
        Message,
        Title,
        Cell,
        Surface,
        Data,
    }

    #[derive(Clone, Debug)]
    pub struct Input {
        _input_file: Arc<InputFile>,
        _block_type: BlockType,
        _line_no: usize,
        _input_text: Option<Box<str>>,
        _root_node: Option<SyntaxNode>,
        _read_target: Option<Arc<InputFile>>,
    }

    impl Input {
        pub fn new(
            input_file: Arc<InputFile>,
            block_type: BlockType,
            line_no: usize,
            input_text: Arc<str>,
        ) -> Self {
            Self {
                _input_file: input_file,
                _block_type: block_type,
                _line_no: line_no,
                _input_text: input_text,
                _root_node: None,
                _read_target: None,
            }
        }

        /// The file whose inputs MCNP inserts after this one, if this is a
        /// `read` input.
        pub fn read_target(&self) -> Option<&Arc<InputFile>> {
            self._read_target.as_ref()
        }

        pub(crate) fn set_read_target(&mut self, target: Arc<InputFile>) {
            self._read_target = Some(target);
        }

        pub fn block_type(&self) -> BlockType {
            self._block_type
        }

        /// The line this input started on, starting at 1.
        pub fn line_no(&self) -> usize {
            self._line_no
        }

        pub fn input_text(&self) -> &str {
            &self._input_text
        }

        pub fn parse<P: Padding, D: Depth>(&mut self) -> winnow::Result<&Self> {
            self._root_node = Some(match self._block_type {
                BlockType::Message | BlockType::Title => todo!(),
                BlockType::Cell | _ => parser::cell::cell::<P, D>(&mut self.input_text()),
                BlockType::Surface => parser::surface::surface::<P, D>(&mut self.input_text()),
                BlockType::Data => todo!(),
            });
            self._input_text = None;
            Ok(self)
        }
    }

    #[derive(Clone, Debug, PartialEq, Eq, Hash)]
    pub struct InputFile {
        _path: Option<PathBuf>,
    }

    impl InputFile {
        pub fn new(path: Option<PathBuf>) -> Self {
            Self { _path: path }
        }

        pub fn path(&self) -> Option<&Path> {
            self._path.as_deref()
        }
    }
}
