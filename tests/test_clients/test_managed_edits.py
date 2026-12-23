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


def test_replaced_entry_is_not_removed_by_stale_selection(tmp_path):
    path = tmp_path / "mcp.json"
    path.write_text(json.dumps({"mcpServers": {"gateway": {"command": "mcpm", "args": ["run", "a"]}}}))
    manager = ClientRegistry.get_client_manager("rovo-cli", str(path))
    profiles, servers = _get_current_client_mcpm_state(manager)
    replacement = json.dumps({"mcpServers": {"gateway": {"command": "native"}}})
    path.write_text(replacement)
    assert not _save_config_with_profiles_and_servers(manager, str(path), profiles, servers, [], [], "Rovo CLI")
    assert path.read_text() == replacement


@pytest.mark.parametrize("client", ["rovo-cli", "goose-cli", "continue", "codex-cli"])
def test_replacement_is_saved_once_and_failure_keeps_old_entry(tmp_path, monkeypatch, client):
    from unittest.mock import Mock

    from mcpm.core.schema import STDIOServerConfig

    path = tmp_path / "config"
    manager = ClientRegistry.get_client_manager(client, str(path))
    assert manager.add_server(STDIOServerConfig(name="mcpm_a", command="mcpm", args=["run", "a"]))
    before = path.read_bytes()
    profiles, servers = _get_current_client_mcpm_state(manager)
    assert servers == {"a": ["mcpm_a"]}
    save = manager._save_config
    failed = Mock(side_effect=lambda config: False if "mcpm_c" in str(config) else save(config))
    monkeypatch.setattr(manager, "_save_config", failed)
    assert not _save_config_with_profiles_and_servers(manager, str(path), profiles, servers, [], ["c"], client)
    assert path.read_bytes() == before
    failed.assert_called_once()
    saved = Mock(wraps=save)
    monkeypatch.setattr(manager, "_save_config", saved)
    assert _save_config_with_profiles_and_servers(manager, str(path), profiles, servers, [], ["c"], client)
    saved.assert_called_once()
    assert _get_current_client_mcpm_state(manager) == ({}, {"c": ["mcpm_c"]})


@pytest.mark.parametrize("client", ["rovo-cli", "goose-cli"])
def test_snapshot_rechecked_before_staging(tmp_path, client):
    from mcpm.core.schema import STDIOServerConfig

    path = tmp_path / "config"
    manager = ClientRegistry.get_client_manager(client, str(path))
    snapshot = manager.get_servers()
    assert manager.add_server(STDIOServerConfig(name="mcpm_a", command="native"))
    before = path.read_bytes()
    with pytest.raises(ValueError, match="changed during edit"):
        manager.apply_server_changes(snapshot, [], [STDIOServerConfig(name="mcpm_a", command="mcpm")])
    assert path.read_bytes() == before
