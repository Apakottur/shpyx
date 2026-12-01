from __future__ import annotations

import contextlib
import os
import queue
import shlex
import subprocess
import sys
import threading
import time
from typing import TYPE_CHECKING

import psutil

from shpyx._errors import ShpyxInternalError, ShpyxOSNotSupportedError, ShpyxTimeoutError
from shpyx._output import OutputStream, read_stream
from shpyx._result import ShellCmdResult
from shpyx._system import get_unix_raw_cmd, is_windows
from shpyx._verify import verify_result

if TYPE_CHECKING:
    from collections.abc import Collection, Mapping, Sequence
    from pathlib import Path
    from types import TracebackType

    from shpyx._output import DecoderFactory

# The maximal time (in seconds) to wait for output before checking for a pending interrupt (e.g. CTRL-C).
_INTERRUPT_CHECK_INTERVAL = 0.1


class Process(subprocess.Popen[bytes]):
    """Custom child process, with additional cleanup on exit."""

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        value: BaseException | None,
        traceback: TracebackType | None,
    ) -> None:
        # On an exception (including `KeyboardInterrupt`), kill the child process instead of waiting for it to finish.
        if exc_type is not None:
            self.kill_tree()
            self.wait()
        super().__exit__(exc_type, value, traceback)

    def kill_tree(self) -> None:
        """
        Kill the child process along with its descendants, since otherwise they are left running (e.g. the commands of
        a shell), and may keep the output pipes open.
        """
        # Collect the descendants before killing the child, as they are re-parented once it exits.
        # A failure here must not hide an original exception, so the descendants are then left running.
        descendants: list[psutil.Process] = []
        with contextlib.suppress(psutil.Error):
            descendants = psutil.Process(self.pid).children(recursive=True)

        self.kill()
        for descendant in descendants:
            with contextlib.suppress(psutil.Error):
                descendant.kill()


def _log(msg: str) -> None:
    """
    Log a message to the standard output.
    """
    sys.stdout.write(msg)
    sys.stdout.flush()


def _env_var_key(name: str) -> str:
    """
    Get the key used to compare environment variable names, which are case-insensitive on Windows.
    """
    return name.upper() if is_windows() else name


def execute(
    args: str | Sequence[str | os.PathLike[str]],
    *,
    log_cmd: bool,
    log_output: bool,
    verify_return_code: bool,
    verify_stderr: bool,
    use_signal_names: bool,
    env: Mapping[str, str | None] | None,
    exec_dir: Path | str | None,
    unix_raw: bool,
    pass_fds: Collection[int],
    decoder_factory: DecoderFactory,
    timeout: float | None,
) -> ShellCmdResult:
    """
    Run a shell command, with a fully resolved configuration (see `Runner.run`).

    Raises:
        ShpyxOSNotSupportedError: The current OS is not supported for this operation.
        ShpyxInternalError: Internal error when executing the command.
        ShpyxVerificationError: If verification failed.
        ShpyxTimeoutError: If the command did not finish within the timeout.
    """
    # The command as a single string, used for logging and in the result.
    if isinstance(args, str):
        cmd_str = args
    else:
        cmd_str = shlex.join(os.fspath(arg) for arg in args)

    # Passing file descriptors is POSIX only, like in `subprocess`.
    if pass_fds and is_windows():
        raise ShpyxOSNotSupportedError(  # pragma: windows-only
            "Passing file descriptors (pass_fds) is not supported on Windows"
        )

    if unix_raw:
        # The `script` utility receives the command as a single shell string, for both string and list arguments.
        args = get_unix_raw_cmd(cmd_str)

    # A string is run through an actual shell, to support shell logic like bash piping.
    # A list is run directly, with no need for a shell.
    use_shell = isinstance(args, str)

    # Log the command, if required.
    if log_cmd:
        _log(f"Running: {cmd_str}\n")

    # Build the command environment variables.
    cmd_env = os.environ.copy()
    if env is not None:
        # The provided env vars take precedence over existing ones, and a `None` value removes the variable.
        for name, value in env.items():
            if value is None:
                cmd_env = {k: v for k, v in cmd_env.items() if _env_var_key(k) != _env_var_key(name)}
            else:
                cmd_env[name] = value

    # Prepare the execution path.
    if exec_dir is not None:
        exec_dir = str(exec_dir)

    # Initialize the subprocess object.
    try:
        p = Process(
            args,
            shell=use_shell,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            # Unbuffered, so that each read returns as soon as any data is available.
            bufsize=0,
            env=cmd_env,
            cwd=exec_dir,
            # All other file descriptors of the parent process are closed in the child.
            pass_fds=pass_fds,
        )
    except Exception as e:
        raise ShpyxInternalError("Failed to initialize subprocess (subprocess.Popen)") from e

    with p:
        # Verify that all the pipes were properly configured.
        if not p.stdout:
            raise ShpyxInternalError("Failed to initialize subprocess (stdout pipe)")
        if not p.stderr:
            raise ShpyxInternalError("Failed to initialize subprocess (stderr pipe)")

        # Initialize the result object.
        result = ShellCmdResult(cmd=cmd_str)

        # Create the output streams, each with a fresh decoder.
        all_output: list[str] = []
        stdout = OutputStream(decoder_factory(), all_output)
        stderr = OutputStream(decoder_factory(), all_output)

        # Read each output stream in its own thread, so that a command blocked on one full pipe can't deadlock the
        # read of the other. The chunks are consumed here in arrival order.
        chunks: queue.SimpleQueue[tuple[int, bytes]] = queue.SimpleQueue()
        for stream_id, stream in enumerate((p.stdout, p.stderr)):
            threading.Thread(target=read_stream, args=(stream, stream_id, chunks), daemon=True).start()

        deadline = None if timeout is None else time.monotonic() + timeout
        timed_out = False

        streams = (stdout, stderr)
        open_streams = len(streams)
        while open_streams:
            # Once the time is up, kill the command, and keep reading the output written so far until the streams close.
            if deadline is not None and time.monotonic() >= deadline:
                p.kill_tree()
                deadline = None
                timed_out = True

            # Wait with a timeout, since an indefinite wait can not be interrupted (e.g. by CTRL-C) on Windows.
            try:
                stream_id, chunk = chunks.get(timeout=_INTERRUPT_CHECK_INTERVAL)
            except queue.Empty:
                continue

            # An empty chunk marks the end of the stream, flushing any trailing incomplete bytes.
            final = not chunk
            if final:
                open_streams -= 1

            # Add the partial output to the result and log it, if needed.
            data = streams[stream_id].add(chunk, final=final)
            if data and log_output:
                _log(data)

    # Combine all the collected output parts.
    result.stdout = stdout.text()
    result.stderr = stderr.text()
    result.all_output = "".join(all_output)

    # Save return code (the process context manager waits for the process to exit).
    result.return_code = p.returncode

    if timed_out:
        reason = f"The command '{result.cmd}' timed out after {timeout} seconds.\n\nAll output:\n{result.all_output}"
        raise ShpyxTimeoutError(reason=reason, result=result)

    # Verify that the command result is valid, based on the verification configuration.
    verify_result(
        result=result,
        verify_return_code=verify_return_code,
        verify_stderr=verify_stderr,
        use_signal_names=use_signal_names,
    )

    return result
