# Plan: `read` inputs in the Rust reader

## Settled
- `read` inputs stay visible, each linked to its target file. Inputs are grouped by file.
- The problem layer follows each link in place, so append order matches MCNP.
- Reading the same file twice stays an error.
- Relative paths resolve against the point of execution (the working directory), per #404.
- Block handling stays as it is. One `read` file holding several blocks is not supported.

## Changes to `src/file_reader.rs`
1. Resolve `read` targets against the working directory, not the top file's directory.
   - This differs from the Python reader, which I'd leave alone.
2. Report a missing target with its path and the file and line of the `read` input.
3. In a `read` file, flag any content that follows a blank line.
   - Emit a warning: files that load now keep loading, with the same block types.
   - Trailing blank lines stay silent.
4. Tests:
   - Paths relative to the working directory, including a nested `read`.
   - The missing file message.
   - A blank line followed by content, and a trailing blank line.
   - The current linking test relies on file-relative names, so it needs new fixtures.

## Also part of the parser rewrite
- Keeping `read` files as separate files on write, with separate output names, so files
  can be renamed, and `read` text regenerated (#143).
- Writing comments around `read` inputs back out (#524).

## Later, not part of this change
- Partial problem (#999): view and edit one file on its own. This is the intended answer
  for files that hold cells, surfaces and data.
