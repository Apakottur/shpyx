"""
Test the platform system specific code.
"""

from __future__ import annotations

import sys

import pytest
import pytest_mock

import shpyx
from shpyx._system import System, get_system, get_unix_raw_cmd, is_windows
from tests.utils import SEP, verify_result


@pytest.mark.parametrize(
    ("system", "expected"),
    [
        (System.LINUX, "script --return --quiet --command 'echo 1' /dev/null"),
        (System.DARWIN, "script -q /dev/null /bin/sh -c 'echo 1'"),
    ],
)
def test_unix_raw_cmd(mocker: pytest_mock.MockerFixture, system: System, expected: str) -> None:
    """Test the `script` command built for `unix_raw`, on every supported platform."""
    mocker.patch("shpyx._system._SYSTEM", system)
    assert get_unix_raw_cmd("echo 1") == expected


@pytest.mark.skipif(not is_windows(), reason="Windows only")
def test_pass_fds_windows() -> None:
    """`pass_fds` raises on Windows, where `subprocess` does not support it."""
    with pytest.raises(shpyx.ShpyxOSNotSupportedError, match=r"not supported on Windows"):
        shpyx.run("echo 1", pass_fds=[5])

    # Without file descriptors to pass, commands still run.
    result = shpyx.run([sys.executable, "-c", "print(1)"], pass_fds=[])
    verify_result(result, stdout=f"1{SEP}")


def test_unsupported_system(mocker: pytest_mock.MockerFixture) -> None:
    """A system without specific support is detected as such, but plain commands still work on it."""
    mocker.patch("shpyx._system.platform.system", return_value="FreeBSD")
    assert get_system() is None

    mocker.patch("shpyx._system._SYSTEM", None)
    result = shpyx.run([sys.executable, "-c", "print(1)"])
    verify_result(result, stdout=f"1{SEP}")

    # Only `unix_raw` is unavailable, and only when used.
    with pytest.raises(shpyx.ShpyxOSNotSupportedError, match="Unsupported system: FreeBSD"):
        shpyx.run("echo 1", unix_raw=True)
