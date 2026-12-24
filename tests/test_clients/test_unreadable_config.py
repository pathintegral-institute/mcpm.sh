"""
A client config that cannot be parsed must never be overwritten or renamed
"""

import pytest
from click.testing import CliRunner

from mcpm.clients.managers.claude_desktop import ClaudeDesktopManager
from mcpm.clients.managers.codex_cli import CodexCliManager
from mcpm.clients.managers.continue_extension import ContinueManager
from mcpm.clients.managers.cursor import CursorManager
from mcpm.clients.managers.goose import GooseClientManager
from mcpm.clients.managers.opencode import OpenCodeManager
from mcpm.clients.managers.vscode import VSCodeManager
from mcpm.commands.client import client
from mcpm.core.schema import STDIOServerConfig

SERVER = STDIOServerConfig(name="new", command="npx", args=["x"])

UNREADABLE = [
    (CodexCliManager, b'model = "o3"\n[mcp_servers.old]\ncommand = "a"\nbad line\n'),
    (GooseClientManager, b"GOOSE_PROVIDER: openai\nextensions:\n\told: {}\n"),
    (ContinueManager, b"name: x\nmcpServers: [\n"),
    (CursorManager, b'{"mcpServers": {"old": {"command": "a"}},}'),
    (ClaudeDesktopManager, b'{"mcpServers": {"old": {"command": "a"}}'),
    (ClaudeDesktopManager, b'{"mcpServers": {"old": {"command": "\xff"}}}'),
    (VSCodeManager, b'// my servers\n{"servers": {"old": {"command": "a"}}, "inputs": []}'),
    (OpenCodeManager, b'{"mcp": {"old": {}} /* unsupported */ }'),
    # Parses, but has the wrong shape
    (CursorManager, b"null"),
    (CursorManager, b'["mcpServers"]'),
    (CursorManager, b'{"mcpServers": null}'),
    (ClaudeDesktopManager, b'{"mcpServers": []}'),
    (VSCodeManager, b"[]"),
    (VSCodeManager, b'{"servers": null}'),
    (OpenCodeManager, b"null"),
    (OpenCodeManager, b'{"mcp": []}'),
    (CodexCliManager, b"mcp_servers = 1\n"),
    (CodexCliManager, b"[[mcp_servers]]\n"),
    (GooseClientManager, b"[]\n"),
    (GooseClientManager, b"just text\n"),
    (GooseClientManager, b"extensions: []\n"),
    (ContinueManager, b"- a\n"),
    (ContinueManager, b"mcpServers: {}\n"),
    (ContinueManager, b"mcpServers:\n  - a\n"),
]


@pytest.mark.parametrize("manager_class, content", UNREADABLE)
def test_unreadable_config_is_left_untouched(tmp_path, manager_class, content):
    path = tmp_path / "config"
    path.write_bytes(content)
    manager = manager_class(config_path_override=str(path))

    assert manager.list_servers() == []
    assert str(path) in manager.load_error
    assert manager.add_server(SERVER) is False
    assert manager.remove_server("old") is False
    assert path.read_bytes() == content
    assert list(tmp_path.iterdir()) == [path]


@pytest.mark.parametrize(
    "manager_class, content",
    [
        (CodexCliManager, b'\xef\xbb\xbf[mcp_servers.old]\ncommand = "a"\n'),
        (CursorManager, b'\xef\xbb\xbf{"mcpServers": {"old": {"command": "a"}}}'),
        (VSCodeManager, b'\xef\xbb\xbf{"servers": {"old": {"command": "a"}}}'),
        (OpenCodeManager, b'\xef\xbb\xbf{"mcp": {"old": {"command": "a"}}}'),
    ],
)
def test_byte_order_mark_is_accepted(tmp_path, manager_class, content):
    path = tmp_path / "config"
    path.write_bytes(content)
    manager = manager_class(config_path_override=str(path))

    assert manager.add_server(SERVER) is True
    assert sorted(manager.list_servers()) == ["new", "old"]


@pytest.mark.parametrize(
    "manager_class", [CodexCliManager, GooseClientManager, CursorManager, VSCodeManager, OpenCodeManager]
)
def test_blank_file_is_an_empty_config(tmp_path, manager_class):
    path = tmp_path / "config"
    path.write_text("\n")
    manager = manager_class(config_path_override=str(path))

    assert manager.add_server(SERVER) is True
    assert manager.list_servers() == ["new"]


def test_repaired_file_can_be_written_again(tmp_path):
    path = tmp_path / "config"
    path.write_text("{oops")
    manager = CursorManager(config_path_override=str(path))
    assert manager.add_server(SERVER) is False

    path.write_text("{}")

    assert manager.add_server(SERVER) is True
    assert manager.load_error is None


@pytest.mark.parametrize(
    "args",
    [
        ["ls"],
        ["edit", "cursor"],
        ["edit", "cursor", "--add-server", "x"],
        ["edit", "cursor", "--force"],
        ["import", "cursor"],
    ],
)
def test_commands_report_an_unreadable_config(tmp_path, monkeypatch, args):
    path = tmp_path / "mcp.json"
    path.write_text("{oops")
    manager = CursorManager(config_path_override=str(path))
    monkeypatch.setattr("mcpm.commands.client.ClientRegistry.get_client_manager", lambda *a, **kw: manager)
    monkeypatch.setattr("mcpm.commands.client.ClientRegistry.get_supported_clients", lambda: ["cursor"])
    monkeypatch.setattr("mcpm.commands.client.ClientRegistry.detect_installed_clients", lambda: {"cursor": True})

    result = CliRunner().invoke(client, args)

    assert "Cannot read Cursor config file" in result.output
    assert "Successfully" not in result.output
    assert result.exit_code == (1 if args[0] == "edit" else 0)  # ls and import report errors with exit code 0
    assert path.read_text() == "{oops"


@pytest.mark.parametrize(
    "manager_class, content",
    [
        (GooseClientManager, "GOOSE_PROVIDER: openai\nextensions:\n"),
        (GooseClientManager, "GOOSE_PROVIDER: openai\nextensions: null\n"),
        (ContinueManager, "name: mine\nmcpServers:\n"),
        (ContinueManager, "name: mine\nmcpServers: null\n"),
        (GooseClientManager, "# nothing here yet\n"),
    ],
)
def test_empty_yaml_section_is_usable(tmp_path, manager_class, content):
    path = tmp_path / "config.yaml"
    path.write_text(content)
    manager = manager_class(config_path_override=str(path))

    assert manager.list_servers() == []
    assert manager.add_server(SERVER) is True
    assert manager.list_servers() == ["new"]
    kept = [line for line in content.splitlines() if line.startswith(("GOOSE_PROVIDER", "name:"))]
    assert all(line in path.read_text() for line in kept)
