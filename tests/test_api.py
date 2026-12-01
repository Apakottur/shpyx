"""
Test the public API, `shpyx.run` and `shpyx.Runner`.
"""

from __future__ import annotations

import os
import shlex
import sys
import tempfile
from pathlib import Path
from types import MappingProxyType

import pytest

import shpyx
from shpyx._system import is_windows
from tests.utils import SEP, SYSTEM, verify_result


def test_echo_as_string() -> None:
    """Simple use case when input is a string"""
    result = shpyx.run("echo 1")
    verify_result(result, return_code=0, stdout=f"1{SEP}", stderr="")


def test_echo_as_list() -> None:
    """Simple use case when input is a list"""
    result = shpyx.run(["echo", "1"])
    verify_result(result, return_code=0, stdout="1\n", stderr="")


def test_args_sequence_with_paths() -> None:
    """Arguments can be any sequence of strings and paths"""
    args = (Path(sys.executable), "-c", "print(1)")
    result = shpyx.run(args)
    verify_result(result, return_code=0, stdout=f"1{SEP}", stderr="")
    assert result.cmd == shlex.join([os.fspath(args[0]), "-c", "print(1)"])


def test_list_cmd_display() -> None:
    """The displayed command of list arguments is shell-quoted"""
    assert shpyx.run(["echo", "a b"]).cmd == "echo 'a b'"


def test_pipe() -> None:
    """Test the pipe operator, making sure an actual shell is used for strings"""
    result = shpyx.run("seq 1 5 | grep '2'")
    verify_result(result, return_code=0, stdout="2\n", stderr="")


def test_empty_command() -> None:
    result = shpyx.run("")
    verify_result(result, return_code=0, stdout="", stderr="")


def test_invalid_command() -> None:
    stderr_by_platform = {
        "Windows": [
            "'banana' is not recognized as an internal or external command,\r\noperable program or batch file.\r\n",
        ],
        "Darwin": [
            "/bin/sh: banana: command not found\n",
        ],
        "Linux": [
            # '/bin/sh' is 'dash' (e.g. Debian/Ubuntu).
            "/bin/sh: 1: banana: not found\n",
            # '/bin/sh' is 'bash' (e.g. Arch/CachyOS).
            "/bin/sh: line 1: banana: command not found\n",
        ],
    }

    with pytest.raises(shpyx.ShpyxVerificationError) as exc:
        shpyx.run("banana")

    assert exc.value.result.stderr in stderr_by_platform[SYSTEM]


def test_log_cmd(capfd: pytest.CaptureFixture[str]) -> None:
    shpyx.run("echo 1", log_cmd=True)

    cap_stdout, cap_stderr = capfd.readouterr()
    assert (cap_stdout, cap_stderr) == ("Running: echo 1\n", "")


def test_log_output(capfd: pytest.CaptureFixture[str]) -> None:
    shpyx.run("echo 1", log_output=True)

    cap_stdout, cap_stderr = capfd.readouterr()
    assert (cap_stdout, cap_stderr) == (f"1{SEP}", "")


def test_env() -> None:
    """Set a custom environment variable in the subprocess"""
    cmd = "echo $MY_VAR"
    if is_windows():
        cmd = "echo %MY_VAR%"

    result = shpyx.run(cmd, env={"MY_VAR": "10"})
    verify_result(result, return_code=0, stdout=f"10{SEP}", stderr="")

    # Any mapping is supported.
    result = shpyx.run(cmd, env=MappingProxyType({"MY_VAR": "20"}))
    verify_result(result, return_code=0, stdout=f"20{SEP}", stderr="")


def test_env_remove(monkeypatch: pytest.MonkeyPatch) -> None:
    """Remove an environment variable of the parent process from the subprocess"""
    monkeypatch.setenv("MY_PARENT_VAR", "parent")
    monkeypatch.delenv("MY_MISSING_VAR", raising=False)
    cmd = [
        sys.executable,
        "-c",
        "import os; print(os.environ.get('MY_PARENT_VAR'), os.environ.get('MY_MISSING_VAR'), os.environ.get('MY_VAR'))",
    ]

    # The parent's variables are inherited by default.
    result = shpyx.run(cmd)
    verify_result(result, return_code=0, stdout=f"parent None None{SEP}", stderr="")

    # A `None` value removes the variable, and is ignored if the parent doesn't have it. Other values are still set.
    result = shpyx.run(cmd, env={"MY_PARENT_VAR": None, "MY_MISSING_VAR": None, "MY_VAR": "10"})
    verify_result(result, return_code=0, stdout=f"None None 10{SEP}", stderr="")

    # The parent process environment is not modified.
    assert os.environ["MY_PARENT_VAR"] == "parent"


def test_exec_dir() -> None:
    """Execute a command from a different directory"""
    with tempfile.TemporaryDirectory() as temp_dir:
        with open(Path(temp_dir) / "test.txt", "w") as test_file:
            test_file.write("avocado")

        result = shpyx.run("test -f test.txt", verify_return_code=False)
        verify_result(result, return_code=1, stdout="", stderr="")

        result = shpyx.run("test -f test.txt", exec_dir=temp_dir, verify_return_code=False)
        verify_result(result, return_code=0, stdout="", stderr="")

        result = shpyx.run("cat test.txt", exec_dir=temp_dir)
        verify_result(result, return_code=0, stdout="avocado", stderr="")


@pytest.mark.skipif(SYSTEM == "Windows", reason="pass_fds is POSIX only")
@pytest.mark.parametrize("unix_raw", [False, True])
def test_pass_fds(*, unix_raw: bool) -> None:
    """Pass an extra file descriptor to the command, which writes a result to it apart from its output"""
    code = "import os, sys; os.write(int(sys.argv[1]), sys.argv[2].encode()); print('output')"
    if unix_raw:
        stdout = {"Darwin": "^D\x08\x08output\r\n", "Linux": "output\r\n"}[SYSTEM]
    else:
        stdout = "output\n"

    read_fd, write_fd = os.pipe()
    with os.fdopen(read_fd, "rb") as read_file:
        try:
            # A list command, run directly.
            result = shpyx.run([sys.executable, "-c", code, str(write_fd), "1"], pass_fds=[write_fd], unix_raw=unix_raw)
            verify_result(result, stdout=stdout)

            # A string command, run through a shell.
            cmd = shlex.join([sys.executable, "-c", code, str(write_fd), "2"])
            result = shpyx.run(cmd, pass_fds=(write_fd,), unix_raw=unix_raw)
            verify_result(result, stdout=stdout)
        finally:
            os.close(write_fd)

        # The results are read untouched, apart from the output.
        assert read_file.read() == b"12"


@pytest.mark.skipif(SYSTEM == "Windows", reason="pass_fds is POSIX only")
def test_pass_fds_default() -> None:
    """File descriptors of the parent process are not passed to the command by default"""
    read_fd, write_fd = os.pipe()
    try:
        code = "import os, sys; os.write(int(sys.argv[1]), b'1')"
        result = shpyx.run([sys.executable, "-c", code, str(write_fd)], verify_return_code=False)
        assert result.return_code != 0
        assert "Bad file descriptor" in result.stderr
    finally:
        os.close(read_fd)
        os.close(write_fd)


def test_unix_raw_enabled() -> None:
    """
    Test the `unix_raw` argument.
    """
    cur_dir = Path(__file__).parent

    # Verify that an indicative exception is raised when attempting to use `unix_raw` on Windows.
    if is_windows():
        with pytest.raises(shpyx.ShpyxOSNotSupportedError):
            shpyx.run("echo 1", unix_raw=True)

        return

    # Print a standard "Hello" to the terminal.
    output_by_platform = {
        "Darwin": "^D\x08\x08Hello\r\n",
        "Linux": "Hello\r\n",
    }
    result = shpyx.run(
        "./print_hello.py",
        exec_dir=cur_dir,
        unix_raw=True,
    )
    verify_result(result, return_code=0, stdout=output_by_platform[SYSTEM], stderr="")

    # Print a colorful "Hello" without using 'unix_raw'.
    output_by_platform = {
        "Darwin": "\x1b[6;30;42mHello\x1b[0m\n",
        "Linux": "\x1b[6;30;42mHello\x1b[0m\n",
    }
    result = shpyx.run(
        "./print_hello.py",
        exec_dir=cur_dir,
        env={"TEST_ENABLE_COLOR": "1"},
    )
    verify_result(result, return_code=0, stdout=output_by_platform[SYSTEM], stderr="")

    # Print a colorful "Hello" with 'unix_raw'.
    output_by_platform = {
        "Darwin": "^D\x08\x08\x1b[6;30;42mHello\x1b[0m\r\n",
        "Linux": "\x1b[6;30;42mHello\x1b[0m\r\n",
    }
    result = shpyx.run(
        "./print_hello.py",
        exec_dir=cur_dir,
        env={"TEST_ENABLE_COLOR": "1"},
        unix_raw=True,
    )
    verify_result(result, return_code=0, stdout=output_by_platform[SYSTEM], stderr="")

    # Run a failing command in unix_raw mode and verify the output object.
    stderr_by_platform = {
        "Darwin": "^D\x08\x08hi\r\n",
        "Linux": "hi\r\n",
    }
    result = shpyx.run(
        "echo 'hi' && exit 123",
        unix_raw=True,
        verify_return_code=False,
    )
    assert result.return_code == 123
    assert result.all_output == stderr_by_platform[SYSTEM]

    # List arguments are supported as well.
    output_by_platform = {
        "Darwin": "^D\x08\x08a b\r\n",
        "Linux": "a b\r\n",
    }
    result = shpyx.run(["echo", "a b"], unix_raw=True)
    verify_result(result, return_code=0, stdout=output_by_platform[SYSTEM], stderr="")
