"""Smoke tests for the kslauncher package scaffold."""

import kslauncher
from kslauncher.cli import main


def test_package_has_docstring() -> None:
    assert kslauncher.__doc__ is not None
    assert "Kickstart" in kslauncher.__doc__


def test_cli_main_returns_zero() -> None:
    assert main([]) == 0
