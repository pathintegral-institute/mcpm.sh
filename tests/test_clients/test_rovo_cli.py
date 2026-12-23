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
    assert result.exit_code == 1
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
    assert "Failed to save client changes" in result.output
    assert path.read_text() == original


def test_interactive_disabled_selection_keeps_existing_entries(tmp_path, monkeypatch, capsys):
    from unittest.mock import Mock

    from mcpm.commands.client import _interactive_profile_server_selection, inquirer

    path = tmp_path / "mcp.json"
    entry = {"command": "mcpm", "args": ["run", "z"], "transport": "stdio"}
    original = json.dumps({"mcpServers": {"mcpm_z": entry}})
    path.write_text(original)
    manager = ClientRegistry.get_client_manager("rovo-cli", str(path))
    monkeypatch.setattr(inquirer, "checkbox", Mock(return_value=Mock(execute=lambda: ["server:a", "server:z"])))
    monkeypatch.setattr(inquirer, "confirm", Mock(return_value=Mock(execute=lambda: True)))
    _interactive_profile_server_selection(
        manager, str(path), json.loads(original), {}, {"z": ["mcpm_z"]}, {}, {"a": {}, "z": {}}, "Rovo CLI"
    )
    output = capsys.readouterr().out
    assert path.read_text() == original, output
    assert "disabled" in output
    assert "Enabled servers" not in output


@pytest.mark.parametrize("profile", [False, True])
def test_replace_custom_managed_keys(tmp_path, monkeypatch, profile):
    from click.testing import CliRunner

    from mcpm.commands.client import edit_client, global_config_manager
    from mcpm.profile.profile_config import ProfileConfigManager

    path = tmp_path / "mcp.json"
    args = ["profile", "run", "demo"] if profile else ["run", "demo"]
    entry = {"command": "mcpm", "args": args, "transport": "stdio"}
    native = {"command": "other", "transport": "stdio"}
    path.write_text(json.dumps({"mcpServers": {"gateway": entry, "alias": entry, "keep": native}}))
    monkeypatch.setattr(
        global_config_manager, "list_servers", lambda: {"x": STDIOServerConfig(name="x", command="example")}
    )
    monkeypatch.setattr(ProfileConfigManager, "list_profiles", lambda self: {"x": []})
    option = "--set-profiles" if profile else "--set-servers"
    result = CliRunner().invoke(edit_client, ["rovo-cli", "--file", str(path), option, "x", "--force"])
    assert result.exit_code == 0, result.output
    key = "mcpm_profile_x" if profile else "mcpm_x"
    entries = json.loads(path.read_text())["mcpServers"]
    assert entries == {"keep": native, key: {**entry, "args": [*args[:-1], "x"]}}


def test_rejected_disabled_edit_preserves_custom_keys(tmp_path, monkeypatch):
    from click.testing import CliRunner

    from mcpm.commands.client import edit_client, global_config_manager

    path = tmp_path / "mcp.json"
    entry = {"command": "mcpm", "args": ["run", "old"], "transport": "stdio"}
    original = json.dumps({"mcpServers": {"gateway": entry}})
    path.write_text(original)
    monkeypatch.setattr(
        global_config_manager, "list_servers", lambda: {"x": STDIOServerConfig(name="x", command="example")}
    )
    result = CliRunner().invoke(
        edit_client, ["rovo-cli", "--file", str(path), "--set-servers", "x", "--disabled", "--force"]
    )
    assert result.exit_code == 1
    assert "does not support adding disabled servers" in result.output
    assert path.read_text() == original


def test_interactive_add_preserves_custom_keys_and_native_entries(tmp_path, monkeypatch, capsys):
    from unittest.mock import Mock

    from mcpm.commands.client import _get_current_client_mcpm_state, _interactive_profile_server_selection, inquirer

    path = tmp_path / "mcp.json"
    original = {
        "gateway": {"command": "mcpm", "args": ["run", "z"], "transport": "stdio", "enable_instructions": False},
        "mcpm_native": {"transport": "http", "url": "https://example.org/mcp"},
    }
    path.write_text(json.dumps({"mcpServers": original}))
    manager = ClientRegistry.get_client_manager("rovo-cli", str(path))
    profiles, servers = _get_current_client_mcpm_state(manager)
    monkeypatch.setattr(inquirer, "checkbox", Mock(return_value=Mock(execute=lambda: ["server:a", "server:z"])))
    monkeypatch.setattr(inquirer, "confirm", Mock(return_value=Mock(execute=lambda: False)))
    _interactive_profile_server_selection(manager, str(path), {}, profiles, servers, {}, {"a": {}, "z": {}}, "Rovo CLI")
    assert "Enabled servers: a" in capsys.readouterr().out
    assert json.loads(path.read_text())["mcpServers"] == {
        **original,
        "mcpm_a": {"command": "mcpm", "args": ["run", "a"], "transport": "stdio"},
    }
