//! Splits an MCNP input file into inputs, without parsing them.

use crate::mcnp_input::mcnp_input::{BlockType, Input, InputFile};
use std::collections::HashSet;
use std::fs::File;
use std::io;
use std::path::{Path, PathBuf};
use std::sync::Arc;
use std::sync::mpsc::{self, Receiver, Sender};
use std::thread::{self, JoinHandle};

/// The first code point which is not allowed, and is replaced with a space.
const ASCII_CEILING: u8 = 127;
/// The number of leading blank columns that make a line a continuation.
const BLANK_SPACE_CONTINUE: usize = 5;
/// The number of columns between tab stops.
const TAB_SIZE: usize = 8;
const MESSAGE_PREFIX: &str = "MESSAGE:";

pub type McnpVersion = (u32, u32, u32);

#[derive(Debug)]
pub enum ReadError {
    Io(io::Error),
    UnsupportedVersion(McnpVersion),
    LoneCarriageReturn {
        path: Option<PathBuf>,
        line_no: usize,
    },
    VerticalFormat {
        path: Option<PathBuf>,
        line_no: usize,
    },
    BadReadInput {
        path: Option<PathBuf>,
        line_no: usize,
    },
    /// A `read` input names a file which is already part of the problem.
    FileReadTwice {
        path: Option<PathBuf>,
        line_no: usize,
        target: PathBuf,
    },
    /// The receiver was dropped, so reading stopped early.
    ///
    /// [`read_inputs`] does not return this. It returns the warnings so far.
    ReceiverDropped,
    /// The thread reading the problem panicked.
    ReaderPanicked,
}

impl From<io::Error> for ReadError {
    fn from(error: io::Error) -> Self {
        ReadError::Io(error)
    }
}

#[derive(Debug, PartialEq)]
pub enum ReadWarning {
    /// Text past the allowed line length was removed.
    LineOverRun {
        path: Option<PathBuf>,
        line_no: usize,
        limit: usize,
        removed: String,
    },
    /// Text was found after the data block, and was ignored.
    UndefinedBlock {
        path: Option<PathBuf>,
        line_no: usize,
        line: String,
    },
}

/// Everything read from a problem, collected in the order MCNP reads it.
#[derive(Debug, Default)]
pub struct ReadOutput {
    /// Every input, in the order MCNP reads them.
    pub inputs: Vec<Input>,
    pub warnings: Vec<ReadWarning>,
}

/// Where the text of a problem comes from.
///
/// It is owned, so it can move to the thread that reads it. The file is opened
/// on that thread, not by the caller.
#[derive(Debug)]
pub enum Source {
    /// A file on disk. Its directory is the base for `read` file names.
    Path(PathBuf),
    /// The whole problem, already in memory.
    ///
    /// It has no directory, so `read` file names are relative to the current directory.
    Memory(Vec<u8>),
}

impl Source {
    /// Opens the source, returning its reader and the file it is.
    fn open(self) -> io::Result<(Box<dyn io::BufRead + Send>, Option<InputFile>)> {
        match self {
            Source::Path(path) => {
                let file = io::BufReader::new(File::open(&path)?);
                Ok((Box::new(file), Some(InputFile::new(Some(path)))))
            }
            Source::Memory(bytes) => Ok((Box::new(io::Cursor::new(bytes)), None)),
        }
    }
}

/// Reads the file at `path`, and every file it pulls in with `read` inputs.
///
/// The inputs are read serially, on this thread, and collected in order.
///
/// See [`read_inputs`].
pub fn read_inputs_from_file(
    path: &Path,
    start_block: Option<BlockType>,
    version: McnpVersion,
) -> Result<ReadOutput, ReadError> {
    let (reader, input_file) = Source::Path(path.to_path_buf()).open()?;
    collect(reader, input_file, start_block, version)
}

/// Reads a source on a new thread, sending each input as it is complete.
///
/// The inputs arrive on the returned receiver in MCNP read order. The thread
/// finishes with the warnings, or the error that stopped it. The receiver ends
/// when the thread does.
pub fn spawn_reader(
    source: Source,
    start_block: Option<BlockType>,
    version: McnpVersion,
) -> (
    Receiver<Input>,
    JoinHandle<Result<Vec<ReadWarning>, ReadError>>,
) {
    let (sender, receiver) = mpsc::channel();
    let handle = thread::spawn(move || {
        // The file is opened here, so an open error is returned by the thread.
        let (reader, input_file) = source.open()?;
        read_inputs(reader, &sender, input_file, start_block, version)
    });
    (receiver, handle)
}

/// Reads a stream serially, and collects its inputs in order.
///
/// See [`read_inputs`].
fn collect<R: io::BufRead>(
    reader: R,
    input_file: Option<InputFile>,
    start_block: Option<BlockType>,
    version: McnpVersion,
) -> Result<ReadOutput, ReadError> {
    let (sender, receiver) = mpsc::channel();
    let warnings = read_inputs(reader, &sender, input_file, start_block, version)?;
    // Dropping the only sender ends the iteration below.
    drop(sender);
    Ok(ReadOutput {
        inputs: receiver.into_iter().collect(),
        warnings,
    })
}

/// Splits a stream into inputs, sending each one as soon as it is complete.
///
/// If `start_block` is `None` this is a complete problem, starting with an
/// optional message block and then the title. Otherwise the stream starts
/// directly in that block.
///
/// Every file named by a `read` input is read too. They are found relative to
/// the directory of `input_file`. Inputs are sent in the order MCNP reads them:
/// a `read` input is sent, then every input of the file it names, then the rest
/// of its own file.
///
/// If the receiver of `sender` is dropped, reading stops early.
///
/// Returns the warnings found while reading.
pub fn read_inputs<R: io::BufRead>(
    reader: R,
    sender: &Sender<Input>,
    input_file: Option<InputFile>,
    start_block: Option<BlockType>,
    version: McnpVersion,
) -> Result<Vec<ReadWarning>, ReadError> {
    let input_file = Arc::new(input_file.unwrap_or_else(|| InputFile::new(None)));
    let directory = input_file
        .path()
        .and_then(Path::parent)
        .map(Path::to_path_buf)
        .unwrap_or_default();
    let mut state = ReadState {
        limit: max_line_length(version)?,
        directory,
        // The root counts as read, so a `read` of the root is an error.
        opened: input_file
            .path()
            .map(Path::to_path_buf)
            .into_iter()
            .collect(),
        sender,
        warnings: Vec::new(),
    };
    let mut lines = Lines::new(reader, Arc::clone(&input_file));
    let result = match start_block {
        Some(block) => state.read_blocks(&mut lines, block),
        None => match read_front_matter(&mut state, &mut lines) {
            Ok(()) => state.read_blocks(&mut lines, BlockType::Cell),
            Err(error) => Err(error),
        },
    };
    match result {
        Ok(()) | Err(ReadError::ReceiverDropped) => Ok(state.warnings),
        Err(error) => Err(error),
    }
}

/// The state shared by every file read for one problem.
struct ReadState<'a> {
    limit: usize,
    /// The directory that `read` file names are relative to.
    directory: PathBuf,
    /// Every file path read so far, so that no file is read twice.
    opened: HashSet<PathBuf>,
    sender: &'a Sender<Input>,
    warnings: Vec<ReadWarning>,
}

impl ReadState<'_> {
    /// Sends an input from `file`, and reads the file it names if it is a `read` input.
    fn deliver(&mut self, mut input: Input, file: &Arc<InputFile>) -> Result<(), ReadError> {
        if !is_read_input(input.input_text().unwrap_or_default()) {
            return self.send(input);
        }
        let line_no = input.line_no();
        let path = || file.path().map(Path::to_path_buf);
        let Some(name) = read_file_name(input.input_text().unwrap_or_default()) else {
            return Err(ReadError::BadReadInput {
                path: path(),
                line_no,
            });
        };
        let target_path = self.directory.join(name);
        if !self.opened.insert(target_path.clone()) {
            return Err(ReadError::FileReadTwice {
                path: path(),
                line_no,
                target: target_path,
            });
        }
        let reader = io::BufReader::new(File::open(&target_path)?);
        let block = input.block_type();
        let target = Arc::new(InputFile::new(Some(target_path)));
        input.set_read_target(Arc::clone(&target));
        self.send(input)?;
        // MCNP reads the file at this point, so its inputs come before the rest of this file.
        let mut lines = Lines::new(reader, target);
        self.read_blocks(&mut lines, block)
    }

    fn send(&self, input: Input) -> Result<(), ReadError> {
        self.sender
            .send(input)
            .map_err(|_| ReadError::ReceiverDropped)
    }
}

fn max_line_length(version: McnpVersion) -> Result<usize, ReadError> {
    match version {
        (5, 1, 60) | (6, 1, 0) => Ok(80),
        (6, 2, 0) => Ok(128),
        _ if version >= (6, 3, 0) => Ok(128),
        _ => Err(ReadError::UnsupportedVersion(version)),
    }
}

/// The lines of one file, cleaned and numbered.
struct Lines<R> {
    reader: R,
    input_file: Arc<InputFile>,
    /// The number of the line last returned, starting at 1.
    line_no: usize,
    buffer: Vec<u8>,
}

impl<R: io::BufRead> Lines<R> {
    fn new(reader: R, input_file: Arc<InputFile>) -> Self {
        Self {
            reader,
            input_file,
            line_no: 0,
            buffer: Vec::new(),
        }
    }

    fn path(&self) -> Option<PathBuf> {
        self.input_file.path().map(Path::to_path_buf)
    }

    /// The next line, without its line ending, or `None` at the end of the file.
    fn next_line(&mut self) -> Result<Option<String>, ReadError> {
        self.buffer.clear();
        if self.reader.read_until(b'\n', &mut self.buffer)? == 0 {
            return Ok(None);
        }
        self.line_no += 1;
        if self.buffer.last() == Some(&b'\n') {
            self.buffer.pop();
        }
        if self.buffer.last() == Some(&b'\r') {
            self.buffer.pop();
        }
        if self.buffer.contains(&b'\r') {
            return Err(ReadError::LoneCarriageReturn {
                path: self.path(),
                line_no: self.line_no,
            });
        }
        // Everything left is ASCII, so each byte is one char.
        let line = self
            .buffer
            .iter()
            .map(|&byte| {
                if byte < ASCII_CEILING {
                    char::from(byte)
                } else {
                    ' '
                }
            })
            .collect();
        Ok(Some(line))
    }
}

/// The input being accumulated, which has not been emitted yet.
///
/// Comments after the last code line are held back. They move to the next
/// input, unless the block ends or the next line continues this input.
#[derive(Default)]
struct Pending {
    text: String,
    start_line: usize,
    /// Whether any line in `text` is not a comment.
    has_code: bool,
    /// Comment lines after the last code line, not yet in `text`.
    held: String,
    held_line: usize,
}

impl Pending {
    fn push(&mut self, line_no: usize, line: &str, is_comment: bool) {
        if is_comment && self.has_code {
            if self.held.is_empty() {
                self.held_line = line_no;
            }
            self.held.push_str(line.trim_end());
            self.held.push('\n');
            return;
        }
        self.commit_held();
        if self.text.is_empty() {
            self.start_line = line_no;
        }
        self.text.push_str(line.trim_end());
        self.text.push('\n');
        self.has_code |= !is_comment;
    }

    /// Moves the held comments into `text`.
    fn commit_held(&mut self) {
        self.text.push_str(&self.held);
        self.held.clear();
    }

    /// Sends the input, with its held comments, at the end of a block or file.
    fn end_input(
        &mut self,
        state: &mut ReadState<'_>,
        input_file: &Arc<InputFile>,
        block: BlockType,
    ) -> Result<(), ReadError> {
        self.commit_held();
        self.emit(state, input_file, block)
    }

    /// Sends the input before a new one starts, and moves the held comments to the new one.
    fn start_input(
        &mut self,
        state: &mut ReadState<'_>,
        input_file: &Arc<InputFile>,
        block: BlockType,
    ) -> Result<(), ReadError> {
        let held = std::mem::take(&mut self.held);
        let held_line = self.held_line;
        self.emit(state, input_file, block)?;
        if !held.is_empty() {
            self.text = held;
            self.start_line = held_line;
        }
        Ok(())
    }

    /// Sends the accumulated text, if there is any, and resets for the next input.
    fn emit(
        &mut self,
        state: &mut ReadState<'_>,
        input_file: &Arc<InputFile>,
        block: BlockType,
    ) -> Result<(), ReadError> {
        if self.text.is_empty() {
            return Ok(());
        }
        // Moves everything out of self, leaving an empty Pending behind.
        let done = std::mem::take(self);
        let input = Input::new(
            Arc::clone(input_file),
            block,
            done.start_line,
            done.text.into(),
        );
        state.deliver(input, input_file)
    }
}

/// Reads the optional message block, and the title.
fn read_front_matter<R: io::BufRead>(
    state: &mut ReadState<'_>,
    lines: &mut Lines<R>,
) -> Result<(), ReadError> {
    let Some(mut line) = lines.next_line()? else {
        return Ok(());
    };
    let is_message = line
        .get(..MESSAGE_PREFIX.len())
        .is_some_and(|start| start.eq_ignore_ascii_case(MESSAGE_PREFIX));
    let mut pending = Pending::default();
    if is_message {
        // The message block ends at a blank line.
        while !line.trim().is_empty() {
            pending.push(lines.line_no, &line, false);
            match lines.next_line()? {
                Some(next) => line = next,
                None => break,
            }
        }
        pending.end_input(state, &lines.input_file, BlockType::Message)?;
        let Some(title) = lines.next_line()? else {
            return Ok(());
        };
        line = title;
    }
    // The title is always exactly one line, whatever it holds.
    let title = Input::new(
        Arc::clone(&lines.input_file),
        BlockType::Title,
        lines.line_no,
        format!("{}\n", line.trim_end()).into(),
    );
    state.deliver(title, &lines.input_file)
}

impl ReadState<'_> {
    /// Reads the cell, surface and data blocks, starting in `start_block`.
    fn read_blocks<R: io::BufRead>(
        &mut self,
        lines: &mut Lines<R>,
        start_block: BlockType,
    ) -> Result<(), ReadError> {
        let input_file = Arc::clone(&lines.input_file);
        // `None` once past the data block.
        let mut block = Some(start_block);
        let mut pending = Pending::default();
        // Whether the last line ended in " &".
        let mut continued = false;

        while let Some(line) = lines.next_line()? {
            let line = expand_tabs(&line);
            let blank = line.trim().is_empty();
            let Some(current) = block else {
                if blank {
                    continue;
                }
                self.warnings.push(ReadWarning::UndefinedBlock {
                    path: lines.path(),
                    line_no: lines.line_no,
                    line,
                });
                break;
            };
            if blank {
                pending.end_input(self, &input_file, current)?;
                block = next_block(current);
                continued = false;
                continue;
            }

            let comment = is_comment(&line);
            let margin = &line[..line.len().min(BLANK_SPACE_CONTINUE)];
            if !margin.trim().is_empty() && !comment && !continued && pending.has_code {
                pending.start_input(self, &input_file, current)?;
            }
            if !comment && margin.trim_start().starts_with('#') {
                return Err(ReadError::VerticalFormat {
                    path: lines.path(),
                    line_no: lines.line_no,
                });
            }

            let kept = match overrun(&line, comment, self.limit) {
                Some(removed) => {
                    self.warnings.push(ReadWarning::LineOverRun {
                        path: lines.path(),
                        line_no: lines.line_no,
                        limit: self.limit,
                        removed: removed.to_string(),
                    });
                    &line[..self.limit]
                }
                None => &line,
            };
            continued = kept.ends_with(" &");
            pending.push(lines.line_no, kept, comment);
        }
        if let Some(current) = block {
            pending.end_input(self, &input_file, current)?;
        }
        Ok(())
    }
}

fn next_block(block: BlockType) -> Option<BlockType> {
    match block {
        BlockType::Message => Some(BlockType::Title),
        BlockType::Title => Some(BlockType::Cell),
        BlockType::Cell => Some(BlockType::Surface),
        BlockType::Surface => Some(BlockType::Data),
        BlockType::Data => None,
    }
}

fn expand_tabs(line: &str) -> String {
    let mut expanded = String::with_capacity(line.len());
    for character in line.chars() {
        if character == '\t' {
            let width = TAB_SIZE - expanded.len() % TAB_SIZE;
            expanded.extend(std::iter::repeat_n(' ', width));
        } else {
            expanded.push(character);
        }
    }
    expanded
}

/// Whether this is a `c` style comment line.
fn is_comment(line: &str) -> bool {
    let text = line.trim_start_matches(' ');
    let indent = line.len() - text.len();
    let mut characters = text.chars();
    indent < BLANK_SPACE_CONTINUE
        && matches!(characters.next(), Some('c' | 'C'))
        && matches!(characters.next(), None | Some(' '))
}

/// The text which is lost by cutting the line to `limit`, if any matters.
///
/// Long comments, both `c` and `$` style, lose nothing.
fn overrun(line: &str, comment: bool, limit: usize) -> Option<&str> {
    if comment {
        return None;
    }
    let code = line.split('$').next().unwrap_or_default().trim_end();
    code.get(limit..).filter(|removed| !removed.is_empty())
}

/// The lines of an input which are not comments, without their `$` comments.
fn code_lines(text: &str) -> impl Iterator<Item = &str> {
    text.lines()
        .filter(|line| !is_comment(line))
        .map(|line| line.split('$').next().unwrap_or_default())
}

fn is_read_input(text: &str) -> bool {
    code_lines(text)
        .flat_map(str::split_whitespace)
        .next()
        .is_some_and(|word| word.eq_ignore_ascii_case("read"))
}

/// The file named by the `file` parameter of a `read` input.
fn read_file_name(text: &str) -> Option<&str> {
    let mut words = code_lines(text)
        .flat_map(|line| line.split(|c: char| c.is_whitespace() || c == '='))
        .filter(|word| !word.is_empty() && *word != "&");
    words.find(|word| word.eq_ignore_ascii_case("file"))?;
    words.next()
}

#[cfg(test)]
mod tests {
    use super::*;

    const VERSION: McnpVersion = (6, 3, 0);

    #[test]
    fn memory_source_is_read_on_a_thread() {
        let text = b"title\n1 0 -1\n".to_vec();
        let (receiver, handle) = spawn_reader(Source::Memory(text), None, VERSION);
        let inputs: Vec<Input> = receiver.into_iter().collect();
        let warnings = handle.join().unwrap().unwrap();
        assert!(warnings.is_empty());
        assert_eq!(inputs.len(), 2);
        assert_eq!(inputs[1].input_text().unwrap_or_default(), "1 0 -1\n");
    }

    fn read(text: &str, start_block: Option<BlockType>) -> ReadOutput {
        collect(text.as_bytes(), None, start_block, VERSION).unwrap()
    }

    /// The inputs that were read, in order.
    fn root(output: &ReadOutput) -> &[Input] {
        &output.inputs
    }

    fn chunks(output: &ReadOutput) -> Vec<(BlockType, usize, &str)> {
        root(output)
            .iter()
            .map(|input| (input.block_type(), input.line_no(), input.input_text().unwrap_or_default()))
            .collect()
    }

    fn cells(text: &str) -> Vec<String> {
        root(&read(text, Some(BlockType::Cell)))
            .iter()
            .map(|input| input.input_text().unwrap_or_default().to_string())
            .collect()
    }

    #[test]
    fn all_blocks() {
        let output = read("title\n1 0 -1\n2 0 1\n\n1 so 1\n\nm1 1001 1\nnps 10", None);
        assert_eq!(
            chunks(&output),
            [
                (BlockType::Title, 1, "title\n"),
                (BlockType::Cell, 2, "1 0 -1\n"),
                (BlockType::Cell, 3, "2 0 1\n"),
                (BlockType::Surface, 5, "1 so 1\n"),
                (BlockType::Data, 7, "m1 1001 1\n"),
                (BlockType::Data, 8, "nps 10\n"),
            ]
        );
        assert!(output.warnings.is_empty());
    }

    #[test]
    fn message_block() {
        let output = read("Message: a\n b\n\ntitle\n1 0 -1\n", None);
        assert_eq!(
            chunks(&output),
            [
                (BlockType::Message, 1, "Message: a\n b\n"),
                (BlockType::Title, 4, "title\n"),
                (BlockType::Cell, 5, "1 0 -1\n"),
            ]
        );
    }

    #[test]
    fn continuations() {
        assert_eq!(cells("1 0 -1\n     imp:n=1"), ["1 0 -1\n     imp:n=1\n"]);
        assert_eq!(cells("1 0 -1\n\timp:n=1"), ["1 0 -1\n        imp:n=1\n"]);
        assert_eq!(cells("1 0 -1 &\nimp:n=1"), ["1 0 -1 &\nimp:n=1\n"]);
    }

    #[test]
    fn trailing_comments_move_to_the_next_input() {
        assert_eq!(
            cells("c a\n1 0 -1\nc b\n2 0 1"),
            ["c a\n1 0 -1\n", "c b\n2 0 1\n"]
        );
    }

    #[test]
    fn trailing_comments_stay_at_the_end_of_a_block() {
        let output = read("1 0 -1\nc end\n\n2 0 1\n", Some(BlockType::Cell));
        assert_eq!(
            chunks(&output),
            [
                (BlockType::Cell, 1, "1 0 -1\nc end\n"),
                (BlockType::Surface, 4, "2 0 1\n"),
            ]
        );
    }

    #[test]
    fn comments_inside_a_continuation_stay_in_the_input() {
        assert_eq!(
            cells("1 0 -1 &\nc mid\n     imp:n=1"),
            ["1 0 -1 &\nc mid\n     imp:n=1\n"]
        );
    }

    #[test]
    fn leading_comments_start_the_first_input() {
        let output = read("c top\n1 0 -1\n", Some(BlockType::Cell));
        assert_eq!(chunks(&output), [(BlockType::Cell, 1, "c top\n1 0 -1\n")]);
    }

    #[test]
    fn comments_before_a_read_input_stay_with_it() {
        let path = Path::new("tests/inputs/testRead.imcnp");
        let output = read_inputs_from_file(path, None, VERSION).unwrap();
        let read = root(&output)
            .iter()
            .find(|input| input.read_target().is_some())
            .unwrap();
        assert_eq!(
            read.input_text().unwrap_or_default(),
            "C this is a comment\nread file=testReadTarget.imcnp\n"
        );
    }

    #[test]
    fn each_blank_line_advances_a_block() {
        let output = read("title\n1 0 -1\n\n\nm1 1001 1\n", None);
        assert_eq!(
            chunks(&output)[1..],
            [
                (BlockType::Cell, 2, "1 0 -1\n"),
                (BlockType::Data, 5, "m1 1001 1\n"),
            ]
        );
    }

    #[test]
    fn replaces_non_ascii() {
        assert_eq!(cells("1 0 -1 $ é\x7f\r\n"), ["1 0 -1 $\n"]);
    }

    #[test]
    fn long_lines() {
        let code = format!("1 0 {}", "1 ".repeat(40));
        let output = collect(code.as_bytes(), None, Some(BlockType::Cell), (6, 1, 0)).unwrap();
        assert_eq!(
            root(&output)[0].input_text().unwrap_or_default(),
            format!("{}\n", code[..80].trim_end())
        );
        assert!(matches!(
            output.warnings[..],
            [ReadWarning::LineOverRun {
                line_no: 1,
                limit: 80,
                ..
            }]
        ));

        for long in [format!("c {code}"), format!("1 0 -1 $ {code}")] {
            let text = long.repeat(2);
            let output = read(&text, Some(BlockType::Cell));
            assert_eq!(
                root(&output)[0].input_text().unwrap_or_default(),
                format!("{}\n", text.trim_end())
            );
            assert!(output.warnings.is_empty());
        }
    }

    #[test]
    fn text_after_data_block() {
        let output = read("m1 1001 1\n\n\nextra\n", Some(BlockType::Data));
        assert_eq!(root(&output).len(), 1);
        assert!(matches!(
            output.warnings[..],
            [ReadWarning::UndefinedBlock { line_no: 4, .. }]
        ));
    }

    #[test]
    fn errors() {
        let read = |text: &str| collect(text.as_bytes(), None, Some(BlockType::Data), VERSION);
        assert!(matches!(
            read("# m1 m2"),
            Err(ReadError::VerticalFormat { line_no: 1, .. })
        ));
        assert!(matches!(
            read("nps 1\rmode n"),
            Err(ReadError::LoneCarriageReturn { line_no: 1, .. })
        ));
        assert!(matches!(
            read("read 1"),
            Err(ReadError::BadReadInput { line_no: 1, .. })
        ));
        assert!(matches!(
            collect(&b""[..], None, None, (4, 0, 0)),
            Err(ReadError::UnsupportedVersion(_))
        ));
    }

    #[test]
    fn read_files_are_sent_in_mcnp_order() {
        let path = Path::new("tests/inputs/testReadRec1.imcnp");
        let output = read_inputs_from_file(path, None, VERSION).unwrap();
        assert!(output.warnings.is_empty());
        let sent: Vec<_> = root(&output)
            .iter()
            .map(|input| {
                let target = input
                    .read_target()
                    .and_then(|file| file.path())
                    .and_then(Path::file_name)
                    .map(|name| name.to_str().unwrap().to_string());
                (input.input_text().unwrap_or_default().to_string(), target)
            })
            .collect();
        // Each `read` input is followed by the inputs of the file it names.
        assert_eq!(
            sent,
            [
                ("Recursion start\n".to_string(), None),
                (
                    "read file=testReadRec2.imcnp\n".to_string(),
                    Some("testReadRec2.imcnp".to_string())
                ),
                (
                    "read file=testReadRec3.imcnp\n".to_string(),
                    Some("testReadRec3.imcnp".to_string())
                ),
                ("1 0 -1\n".to_string(), None),
                ("1 SO 5.0\n".to_string(), None),
                ("mode p\n".to_string(), None),
            ]
        );
    }

    #[test]
    fn reading_a_file_twice_is_an_error() {
        let text = b"read file=testReadTarget.imcnp\nread file=testReadTarget.imcnp\n";
        let root = InputFile::new(Some(PathBuf::from("tests/inputs/root.imcnp")));
        let result = collect(&text[..], Some(root), Some(BlockType::Cell), VERSION);
        assert!(matches!(
            result,
            Err(ReadError::FileReadTwice { line_no: 2, .. })
        ));
    }
}
