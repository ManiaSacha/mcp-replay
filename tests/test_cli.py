from conftest import run_cli

from mcp_replay import __version__


def test_version() -> None:
    result = run_cli("--version")
    assert result.returncode == 0
    assert result.stdout.strip() == f"mcp-replay {__version__}"


def test_help() -> None:
    result = run_cli("--help")
    assert result.returncode == 0
    assert "usage: mcp-replay" in result.stdout
