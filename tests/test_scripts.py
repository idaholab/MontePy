import itertools
import pytest
from tests import constants
import os
import subprocess


def run_script(args):
    return subprocess.run(
        ["python", os.path.join("montepy", "_scripts", "change_to_ascii.py")] + args
    )


@pytest.fixture(scope="module")
def ascii_files():
    new_files = {}
    for input_file in constants.BAD_ENCODING_FILES:
        new_files[input_file] = {}
        for flag in {"-w", "-d"}:
            new_file = f"{input_file}{flag}.imcnp"
            result = run_script(
                [flag, os.path.join("tests", "inputs", input_file), new_file]
            )
            # a crash truncates the output file, and the zip below would then
            # stop at the short file and compare only the lines that got written
            assert result.returncode == 0
            new_files[input_file][flag] = new_file
    yield new_files
    for group in new_files.values():
        for file_name in group.values():
            try:
                os.remove(file_name)
            except FileNotFoundError:
                pass


@pytest.mark.parametrize("flag", ["-d", "-w"])
def test_ascii_script(ascii_files, flag):
    for in_file in ascii_files:
        with (
            open(os.path.join("tests", "inputs", in_file), "rb") as in_fh,
            open(ascii_files[in_file][flag], "rb") as out_fh,
        ):
            for in_line, out_line in zip(in_fh, out_fh):
                try:
                    in_line.decode("ascii")
                    assert in_line == out_line
                except UnicodeError:
                    new_line = []
                    if flag == "-w":
                        try:
                            for char in in_line.decode():
                                if ord(char) <= 127:
                                    new_line.append(char)
                                else:
                                    new_line.append(" ")
                        except UnicodeError:
                            for char in in_line:
                                if char <= 127:
                                    new_line.append(chr(char))
                                else:
                                    new_line.append(" ")
                    else:
                        for char in in_line:
                            if char <= 127:
                                new_line.append(chr(char))
                    assert "".join(new_line) == out_line.decode("ascii")

    def test_bad_arguments(self):
        ret_code = self.run_script(
            [
                "-w",
                "-d",
                os.path.join("tests", "inputs", "bad_encode.imcnp", "foo.imcnp"),
            ]
        )
        self.assertNotEqual(ret_code.returncode, 0)


from montepy._scripts import change_to_ascii

_MIXED_BYTES = "1 0 -1 $ caf\u00e9\n2 SO 5\n".encode("utf8")


def _convert(tmp_path, args):
    in_file = tmp_path / "in.imcnp"
    out_file = tmp_path / "out.imcnp"
    in_file.write_bytes(_MIXED_BYTES)
    change_to_ascii.main(args + [str(in_file), str(out_file)])
    return out_file.read_bytes()


def test_change_to_ascii_default_deletes_non_ascii(tmp_path):
    assert _convert(tmp_path, []) == b"1 0 -1 $ caf\n2 SO 5\n"


def test_change_to_ascii_delete_flag_matches_default(tmp_path):
    assert _convert(tmp_path, ["-d"]) == b"1 0 -1 $ caf\n2 SO 5\n"


def test_change_to_ascii_whitespace_flag_replaces_with_space(tmp_path):
    assert _convert(tmp_path, ["-w"]) == b"1 0 -1 $ caf \n2 SO 5\n"


def test_change_to_ascii_rejects_both_flags(tmp_path):
    with pytest.raises(SystemExit):
        change_to_ascii.main(["-d", "-w", "a", "b"])


def test_change_to_ascii_requires_both_files():
    with pytest.raises(SystemExit):
        change_to_ascii.define_args(["only_one"])
