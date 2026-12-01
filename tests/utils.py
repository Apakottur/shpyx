"""
Shared test utilities.
"""

import platform

import shpyx
from shpyx._system import is_windows

# Platform OS.
SYSTEM = platform.system()

# Utility constant for making tests compatible with Windows, where lines **sometimes** end with a carriage return, in
# addition to a line break.
SEP = "\r\n" if is_windows() else "\n"


def verify_result(
    result: shpyx.ShellCmdResult,
    *,
    return_code: int = 0,
    stdout: str = "",
    stderr: str = "",
) -> None:
    assert return_code == result.return_code
    assert stdout == result.stdout
    assert stderr == result.stderr
