from __future__ import annotations

from typing import TYPE_CHECKING, TypeVar

from shpyx._execute import execute
from shpyx._output import default_decoder_factory

if TYPE_CHECKING:
    import os
    from collections.abc import Collection, Mapping, Sequence
    from pathlib import Path

    from shpyx._output import DecoderFactory
    from shpyx._result import ShellCmdResult


_T = TypeVar("_T")


def _resolve(user: _T | None, default: _T) -> _T:
    """
    Returns the value of a setting, which is the one passed by the user, or the default of the runner if it is `None`.
    """
    return default if user is None else user


class Runner:
    """
    An instance of a shell command runner, used to run shell commands with a specific runner configuration.
    """

    def __init__(
        self,
        *,
        log_cmd: bool = False,
        log_output: bool = False,
        verify_return_code: bool = True,
        verify_stderr: bool = False,
        use_signal_names: bool = True,
        decoder_factory: DecoderFactory = default_decoder_factory,
        timeout: float | None = None,
    ) -> None:
        """
        Create a command runner.

        The configuration defines the default behavior of the subprocess which runs the shell command.
        Any of the settings can be overridden in individual calls to `run`.

        Args:
            log_cmd: Whether to log the executed command.
            log_output: Whether to log the live output of the command (while it is being executed).
            verify_return_code: Whether to raise an exception if the shell return code of the command is not `0`.
            verify_stderr: Whether to raise an exception if anything was written to stderr during the execution.
            use_signal_names: Whether to log the name of the signal that killed the command (negative return code),
                in case of result verification failure.
            decoder_factory: Callable that returns a fresh incremental decoder, used to decode the command output.
            timeout: The maximal time (in seconds) the command may run. Once it is up, the command is killed (along
                with all of its descendants) and `ShpyxTimeoutError` is raised. `None` means no time limit.
        """
        self._log_cmd = log_cmd
        self._log_output = log_output
        self._verify_return_code = verify_return_code
        self._verify_stderr = verify_stderr
        self._use_signal_names = use_signal_names
        self._decoder_factory = decoder_factory
        self._timeout = timeout

    def run(
        self,
        args: str | Sequence[str | os.PathLike[str]],
        *,
        # Runner configuration.
        log_cmd: bool | None = None,
        log_output: bool | None = None,
        verify_return_code: bool | None = None,
        verify_stderr: bool | None = None,
        use_signal_names: bool | None = None,
        timeout: float | None = None,
        # Command execution configuration.
        env: Mapping[str, str | None] | None = None,
        exec_dir: Path | str | None = None,
        unix_raw: bool = False,
        pass_fds: Collection[int] = (),
        decoder_factory: DecoderFactory | None = None,
    ) -> ShellCmdResult:
        """
        Run a shell command.

        Args:
            args: The shell command arguments, can be a string (with the full command) or a sequence of strings
                and paths.
            log_cmd: Whether to log the executed command.
                Runner default: `False`.
            log_output: Whether to log the live output of the command (while it is being executed).
                Runner default: `False`.
            verify_return_code: Whether to raise an exception if the shell return code of the command is not `0`.
                Runner default: `True`.
            verify_stderr: Whether to raise an exception if anything was written to stderr during the execution.
                Runner default: `False`.
            use_signal_names: Whether to log the name of the signal that killed the command (negative return code),
                in case of result verification failure.
                Runner default: `True`.
            timeout: The maximal time (in seconds) the command may run. Once it is up, the command is killed (along
                with all of its descendants) and `ShpyxTimeoutError` is raised, holding the output written so far.
                Runner default: `None` (no time limit).
            env: Environment variables to set during the execution of the command (in addition to those of the parent
                process, which will also be available to the subprocess). A value of `None` removes the variable from
                the subprocess environment, if the parent process has it.
            exec_dir: Custom path to execute the command in.
                Default: `None`, which uses the current directory.
            unix_raw: (UNIX ONLY) Whether to use the `script` Unix utility to run the command.
                This allows capturing all characters from the command output, including cursor movement and
                colors. This can be useful when the command is an interactive shell, like `psql`.
                Supported for both string and list arguments; the command is always run through a shell.
                Supported on Linux and macOS, raises `ShpyxOSNotSupportedError` on any other system.
                Default: `False`.
            pass_fds: (POSIX ONLY) File descriptors of the parent process to keep open in the command, on top of
                stdin, stdout and stderr (all others are closed). For example, the write end of an `os.pipe`, to read
                a result the command writes to it separately from its output. Forwarded to `subprocess.Popen`.
                Supported for both string and list arguments, and with `unix_raw`.
                Raises `ShpyxOSNotSupportedError` on Windows.
                Default: `()` (none).
            decoder_factory: Callable that returns a fresh incremental decoder, used to decode the command output.
                Runner default: UTF-8, replacing invalid bytes.

        Returns:
            The result, as a `ShellCmdResult` object.

        Raises:
            ShpyxVerificationError: The command failed one of the enabled result verifications.
            ShpyxTimeoutError: The command did not finish within the timeout.
            ShpyxOSNotSupportedError: The current OS is not supported for this operation.
            ShpyxInternalError: Internal error when executing the command.
        """
        return execute(
            args,
            log_cmd=_resolve(log_cmd, self._log_cmd),
            log_output=_resolve(log_output, self._log_output),
            verify_return_code=_resolve(verify_return_code, self._verify_return_code),
            verify_stderr=_resolve(verify_stderr, self._verify_stderr),
            use_signal_names=_resolve(use_signal_names, self._use_signal_names),
            timeout=_resolve(timeout, self._timeout),
            env=env,
            exec_dir=exec_dir,
            unix_raw=unix_raw,
            pass_fds=pass_fds,
            decoder_factory=_resolve(decoder_factory, self._decoder_factory),
        )


# A runner object with default configuration.
_default_runner = Runner()

# The default run function, which can be used with `shpyx.run`.
run = _default_runner.run
