use pyo3::prelude::*;

#[pymodule]
pub mod mcnp_input {
    use std::path::PathBuf;
    use std::sync::Arc;

    pub enum BlockType {
        Cell,
        Surface,
        Data,
    }

    pub struct Input {
        _block_type: BlockType,
        _input_file: Arc<InputFile>,
        _line_no: u32,
        _input_text: Arc<str>,
    }

    pub struct InputFile {
        _path: PathBuf,
    }
}
