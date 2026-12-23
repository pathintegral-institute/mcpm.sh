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
