import json

import pytest

from mcpm.clients.client_registry import ClientRegistry
from mcpm.commands.client import _get_current_client_mcpm_state, _save_config_with_profiles_and_servers


def test_remove_managed_5ire_entry_by_storage_key(tmp_path):
    path = tmp_path / "mcp.json"
    native = {"name": "gateway", "command": "native"}
    managed = {"name": "mcpm_demo", "command": "mcpm", "args": ["run", "demo"]}
    path.write_text(json.dumps({"mcpServers": {"gateway": managed, "keep": native}}))
    manager = ClientRegistry.get_client_manager("5ire", str(path))
    profiles, servers = _get_current_client_mcpm_state(manager)
    assert _save_config_with_profiles_and_servers(manager, str(path), profiles, servers, [], [], "5ire")
    assert json.loads(path.read_text())["mcpServers"] == {"keep": native}


@pytest.mark.parametrize("retained", [True, False])
def test_generated_key_conflict_does_not_modify_config(tmp_path, retained):
    path = tmp_path / "mcp.json"
    existing = {"command": "mcpm", "args": ["run", "z"]} if retained else {"command": "native"}
    old = {"command": "mcpm", "args": ["run", "old"]}
    original = json.dumps({"mcpServers": {"mcpm_a": existing, "old": old}})
    path.write_text(original)
    manager = ClientRegistry.get_client_manager("rovo-cli", str(path))
    profiles, servers = _get_current_client_mcpm_state(manager)
    selected = ["a", "z"] if retained else ["a"]
    assert not _save_config_with_profiles_and_servers(manager, str(path), profiles, servers, [], selected, "Rovo CLI")
    assert path.read_text() == original


def test_profile_and_server_cannot_share_a_generated_key(tmp_path):
    path = tmp_path / "mcp.json"
    path.write_text("{}")
    manager = ClientRegistry.get_client_manager("rovo-cli", str(path))
    assert not _save_config_with_profiles_and_servers(manager, str(path), {}, {}, ["a"], ["profile_a"], "Rovo CLI")
    assert path.read_text() == "{}"
