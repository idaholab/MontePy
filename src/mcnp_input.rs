use pyo3::prelude::*;

#[pymodule]
pub mod mcnp_input {
    use crate::parser::error::{self, ParsingError, Source};
    use crate::parser::primitives::{Depth, Padding};
    use crate::parser;
    use crate::syntax_node::syntax_node::{Shared, SyntaxNode, share};
    use std::path::{Path, PathBuf};
    use std::sync::Arc;
    use winnow::ModalResult;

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
        /// The text, until it is parsed successfully.
        _input_text: Option<Box<str>>,
        /// The root of the syntax tree, once parsed. Shared, so that the Python wrappers can hold it.
        _root_node: Option<Shared<SyntaxNode>>,
        _read_target: Option<Arc<InputFile>>,
    }

    impl Input {
        pub fn new(
            input_file: Arc<InputFile>,
            block_type: BlockType,
            line_no: usize,
            input_text: Box<str>,
        ) -> Self {
            Self {
                _input_file: input_file,
                _block_type: block_type,
                _line_no: line_no,
                _input_text: Some(input_text),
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

        /// The text of this input, or `None` once it has been parsed.
        pub fn input_text(&self) -> Option<&str> {
            self._input_text.as_deref()
        }

        /// The root of the syntax tree, once this input has been parsed.
        pub fn root_node(&self) -> Option<&Shared<SyntaxNode>> {
            self._root_node.as_ref()
        }

        /// Parses the text into a syntax tree, then clears the text.
        ///
        /// If the text can't be parsed, the error is returned and the text is kept.
        /// Data inputs have no parser here yet, so they are left unparsed with their
        /// text kept.
        pub fn parse<P: Padding, D: Depth>(&mut self) -> Result<(), ParsingError> {
            // Already parsed.
            let Some(text) = self._input_text.as_deref() else {
                return Ok(());
            };
            let parser: fn(&mut &str) -> ModalResult<SyntaxNode> = match self._block_type {
                BlockType::Cell => parser::cell::cell::<P, D>,
                BlockType::Surface => parser::surface::surface::<P, D>,
                BlockType::Title => parser::text_block::title,
                BlockType::Message => parser::text_block::message::<P>,
                BlockType::Data => return Ok(()),
            };
            let source = Source {
                path: self._input_file.path().and_then(Path::to_str).unwrap_or(""),
                first_line: self._line_no,
            };
            let node = error::parse(parser, text, source)?;
            self._root_node = Some(share(node));
            self._input_text = None;
            Ok(())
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
