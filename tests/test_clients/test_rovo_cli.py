import json

import pytest

from mcpm.clients.client_registry import ClientRegistry
from mcpm.core.schema import RemoteServerConfig, STDIOServerConfig


def test_rovo_discovery_and_config_creation(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("USERPROFILE", str(tmp_path))
    manager = ClientRegistry.get_client_manager("rovo-cli")
    assert manager is not None
    path = tmp_path / ".rovo" / "mcp.json"
    assert manager.get_client_info()["config_file"] == str(path)
    monkeypatch.setattr("shutil.which", lambda name: None)
    assert not manager.is_client_installed()
    monkeypatch.setattr("shutil.which", lambda name: "/bin/rovo" if name == "rovo" else None)
    assert manager.is_client_installed()
    server = STDIOServerConfig(name="local", command="demo", args=["serve"], env={"MODE": "test"})
    assert manager.add_server(server)
    entry = {"command": "demo", "args": ["serve"], "env": {"MODE": "test"}, "transport": "stdio"}
    assert json.loads(path.read_text()) == {"mcpServers": {"local": entry}}
    assert manager.get_server("local") == server


def test_rovo_remote_and_existing_transports(tmp_path):
    path = tmp_path / "custom.json"
    events = {"transport": "sse", "url": "https://example.org/events"}
    instructions = {"transport": "http", "url": "https://example.org/notes", "enable_instructions": True}
    original = {"mcpServers": {"events": events, "notes": instructions}, "other": True}
    path.write_text(json.dumps(original))
    manager = ClientRegistry.get_client_manager("rovo-cli", str(path))
    remote = RemoteServerConfig(name="remote", url="https://example.org/mcp", headers={"X-Test": "demo"})
    assert manager.add_server(remote)
    assert manager.get_servers()["remote"] == {"transport": "http", "url": remote.url, "headers": remote.headers}
    assert manager.get_server("remote") == remote
    assert manager.add_server(manager.get_server("events"))
    assert manager.add_server(manager.get_server("notes"))
    assert manager.remove_server("remote")
    assert json.loads(path.read_text()) == original


@pytest.mark.parametrize(
    "content", ["{", "[]", '{"mcpServers":null}', '{"mcpServers":{"broken":null}}', '{"mcpServers":{"broken":[]}}']
)
def test_rovo_rejects_invalid_config_without_overwriting(tmp_path, content):
    path = tmp_path / "mcp.json"
    path.write_text(content)
    manager = ClientRegistry.get_client_manager("rovo-cli", str(path))
    with pytest.raises(ValueError):
        manager.add_server(STDIOServerConfig(name="local", command="demo"))
    assert path.read_text() == content
    with pytest.raises(ValueError):
        manager.get_server("broken")
    assert path.read_text() == content


@pytest.mark.parametrize("entry", [{}, {"command": 5}, {"transport": "sse"}, {"transport": "http", "command": "bad"}])
def test_invalid_server_prevents_changes(tmp_path, entry):
    path = tmp_path / "mcp.json"
    original = json.dumps({"mcpServers": {"broken": entry}})
    path.write_text(original)
    manager = ClientRegistry.get_client_manager("rovo-cli", str(path))
    with pytest.raises(ValueError):
        manager.add_server(STDIOServerConfig(name="demo", command="example"))
    assert path.read_text() == original


@pytest.mark.parametrize("original,options", [("{", []), ("{}", ["--disabled"])])
def test_edit_rejects_unsafe_add(tmp_path, monkeypatch, original, options):
    from click.testing import CliRunner

    from mcpm.commands.client import edit_client, global_config_manager

    path = tmp_path / "mcp.json"
    path.write_text(original)
    monkeypatch.setattr(
        global_config_manager, "list_servers", lambda: {"demo": STDIOServerConfig(name="demo", command="example")}
    )
    result = CliRunner().invoke(
        edit_client, ["rovo-cli", "--file", str(path), "--add-server", "demo", "--force", *options]
    )
    assert "Successfully updated" not in result.output
    assert result.exit_code == 1
    assert "Error" in result.output
    assert path.read_text() == original


def test_import_does_not_replace_native_servers(tmp_path, monkeypatch):
    from click.testing import CliRunner

    from mcpm.commands.client import import_client

    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("USERPROFILE", str(tmp_path))
    monkeypatch.setattr("shutil.which", lambda name: "/bin/rovo")
    path = tmp_path / ".rovo" / "mcp.json"
    path.parent.mkdir()
    original = json.dumps(
        {
            "mcpServers": {
                "events": {"transport": "sse", "url": "https://example.org/sse"},
                "local": {"command": "demo", "transport": "stdio"},
            }
        }
    )
    path.write_text(original)
    result = CliRunner().invoke(import_client, ["rovo-cli"])
    assert "import is not supported" in result.output
    assert path.read_text() == original


def test_invalid_server_error_does_not_echo_environment(tmp_path):
    path = tmp_path / "mcp.json"
    entry = {"command": "demo", "env": ["private-value"]}
    path.write_text(json.dumps({"mcpServers": {"broken": entry}}))
    manager = ClientRegistry.get_client_manager("rovo-cli", str(path))
    with pytest.raises(ValueError) as error:
        manager.get_server("broken")
    assert "private-value" not in str(error.value)


def test_failed_removal_reports_failure(tmp_path, monkeypatch):
    from click.testing import CliRunner

    from mcpm.commands.client import edit_client, global_config_manager

    path = tmp_path / "mcp.json"
    entry = {"command": "mcpm", "args": ["run", "demo"], "transport": "stdio"}
    original = json.dumps({"mcpServers": {"mcpm_demo": entry}})
    path.write_text(original)
    manager = ClientRegistry.get_client_manager("rovo-cli", str(path))
    monkeypatch.setattr(type(manager), "_save_config", lambda self, config: False)
    monkeypatch.setattr(
        global_config_manager, "list_servers", lambda: {"demo": STDIOServerConfig(name="demo", command="example")}
    )
    result = CliRunner().invoke(edit_client, ["rovo-cli", "--file", str(path), "--remove-server", "demo", "--force"])
    assert "Successfully updated" not in result.output
    assert result.exit_code == 1
    assert "Failed to remove" in result.output
    assert path.read_text() == original
