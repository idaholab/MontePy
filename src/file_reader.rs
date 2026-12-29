use crate::mcnp_input::mcnp_input::{BlockType, Input, InputFile};
use std::collections::VecDeque;
use std::fs::File;
use std::io;
use std::sync::Arc;

const MAX_ASCII: u8 = 127;
const CONTINUE_SPACE: &str = "     ";

fn read_inputs_from_file(path: &std::path::Path) -> io::Result<VecDeque<Input>> {
    read_inputs(
        io::BufReader::new(File::open(path)?),
        Some(InputFile::new(Some(path.to_path_buf()))),
    )
}

fn read_inputs<R: io::BufRead>(
    mut reader: R,
    input_file: Option<InputFile>,
) -> io::Result<VecDeque<Input>> {
    // TODO doc ignores /r
    let inp_file = if let Some(inp) = input_file {
        Arc::new(inp)
    } else {
        Arc::new(InputFile::new(None))
    };
    let mut line: Vec<u8> = Vec::new();
    let mut inputs = VecDeque::<Input>::new();
    let mut block = BlockType::Title;
    let mut current_str: Option<String> = None;
    let mut start_lineno: Option<usize> = None;
    let mut line_no: usize = 0;
    let prev_continue = false;

    fn flush_input(
        in_str: &String,
        current_str: &mut Option<String>,
        start_lineno: &mut Option<usize>,
        inp_file: Arc<InputFile>,
        block: BlockType,
        line_no: usize,
    ) -> Input {
        let inp = Input::new(inp_file.clone(), block, line_no, Arc::from(in_str.as_str()));
        current_str = None;
        start_lineno = None;
        inp
    };
    loop {
        line.clear();
        line_no += 1;
        // reads in line and returns number of lines
        if reader.read_until(b"\n"[0], &mut line)? == 0 {
            break;
        }
        clean(&mut line)?;
        let text = std::str::from_utf8(&line).expect("This is only ASCII! How did it fail???");

        let continuation =
            prev_continue || block == BlockType::Message || text.starts_with(CONTINUE_SPACE);

        let input_str = current_str.get_or_insert_with(String::new);
        // TODO handle message
        // advance to next block
        if text.trim().is_empty() || block == BlockType::Title {
            inputs.push_back(flush_input(
                input_str,
                &mut current_str,
                &mut start_lineno,
                inp_file,
                block,
                start_lineno.unwrap(),
            ));
            if let Some(next) = next_block(block) {
                block = next;
            // it's after the data
            } else {
                break;
            }
            continue;
        }

        if start_lineno.is_none() {
            start_lineno = Some(line_no);
        }

        if !continuation {
            inputs.push_back(flush_input(
                input_str,
                &mut current_str,
                &mut start_lineno,
                inp_file,
                block,
                start_lineno.unwrap(),
            ));
            let mut buffer = text.to_string();
            buffer.push_str("\n");
            current_str = Some(buffer);
            continue;
        }

        input_str.push_str(text);
        input_str.push_str("\n");
    }
    Ok(inputs)
}

fn next_block(block: BlockType) -> Option<BlockType> {
    match block {
        BlockType::Message | BlockType::Title => Some(BlockType::Cell),
        BlockType::Cell => Some(BlockType::Surface),
        BlockType::Surface => Some(BlockType::Data),
        BlockType::Data => None,
    }
}
fn clean(line: &mut Vec<u8>) -> io::Result<()> {
    // pop off \n
    if line.last() == Some(&b"\n"[0]) {
        line.pop();
    }
    // pop off \r if it's there
    if line.last() == Some(&b"\r"[0]) {
        line.pop();
    }
    if line.contains(&b'\r') {
        return Err(io::Error::new(
            io::ErrorKind::InvalidData,
            "lone CR line endings are not supported; convert the file to LF or CRLF",
        ));
    }
    // swap out higher chars to be spaces.
    for byte in line.iter_mut() {
        if *byte > MAX_ASCII {
            *byte = b" "[0];
        }
    }
    Ok(())
}
