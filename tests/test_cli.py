import os
import subprocess
import sys
from collections import deque

import pytest
from click import Group
from click.testing import CliRunner

from mcpm.cli import main


def test_cli_help():
    """Test that all commands have help options."""
    runner = CliRunner()

    def bfs(cmd):
        queue = deque([cmd])
        commands = []
        while queue:
            cmd = queue.popleft()
            sub_cmds = cmd.commands.values()
            for sub_cmd in sub_cmds:
                commands.append(sub_cmd)
                if isinstance(sub_cmd, Group):
                    queue.append(sub_cmd)
        return commands

    all_commands = bfs(main)
    for cmd in all_commands:
        result = runner.invoke(cmd, ["--help"])
        assert result.exit_code == 0
        assert "Usage:" in result.output

    for cmd in all_commands:
        result = runner.invoke(cmd, ["-h"])
        assert result.exit_code == 0
        assert "Usage:" in result.output


@pytest.mark.parametrize(
    "args, expected",
    [
        (["--version"], b"Model Context Protocol Manager v"),
        (["new", "--help"], b"Usage:"),
        (["new", "demo", "--type", "stdio", "--command", "echo", "--force"], b"? Successfully created server 'demo'"),
    ],
)
def test_output_encoding_without_emoji(tmp_path, args, expected):
    """Characters that the output encoding lacks must not make a command fail."""
    home = str(tmp_path)
    env = {**os.environ, "PYTHONIOENCODING": "cp1252", "HOME": home, "USERPROFILE": home, "LOCALAPPDATA": home}
    result = subprocess.run([sys.executable, "-m", "mcpm.cli", *args], env=env, capture_output=True, timeout=120)

    assert result.returncode == 0, result.stderr
    assert expected in result.stdout
    assert b"UnicodeEncodeError" not in result.stderr
