use pyo3::prelude::*;

#[pymodule]
pub mod mcnp_input {
    use crate::syntax_node::syntax_node::SyntaxNode;
    use std::path::PathBuf;
    use std::sync::Arc;

    #[derive(Copy, Clone, Debug, PartialEq)]
    pub enum BlockType {
        Message,
        Title,
        Cell,
        Surface,
        Data,
    }

    pub struct Input {
        _input_file: Arc<InputFile>,
        _block_type: BlockType,
        _line_no: usize,
        _input_text: Arc<str>,
        _root_node: Option<SyntaxNode>,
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
            }
        }
    }

    #[derive(Clone, Debug)]
    pub struct InputFile {
        _path: Option<PathBuf>,
    }

    impl InputFile {
        pub fn new(path: Option<PathBuf>) -> Self {
            Self { _path: path }
        }
    }
}
