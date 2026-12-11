import os
import subprocess
import sys
from pathlib import Path

SRC = str(Path(__file__).resolve().parent.parent / "src")


def cli_env() -> dict[str, str]:
    """Environment that lets `python -m mcp_replay` run from a source checkout."""
    env = dict(os.environ)
    env["PYTHONPATH"] = SRC + os.pathsep + env.get("PYTHONPATH", "")
    return env


def run_cli(*args: str, **kwargs) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, "-m", "mcp_replay", *args],
        capture_output=True,
        text=True,
        timeout=30,
        env=cli_env(),
        **kwargs,
    )
