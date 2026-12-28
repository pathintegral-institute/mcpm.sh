"""
Interactive 'client edit' for Continue, whose servers are a list
"""

from unittest.mock import Mock

from click.testing import CliRunner

from mcpm.clients.managers.continue_extension import ContinueManager
from mcpm.commands.client import client
from mcpm.core.schema import STDIOServerConfig


def test_interactive_edit_adds_a_server_to_continue(tmp_path, monkeypatch):
    path = tmp_path / "config.yaml"
    path.write_text("name: mine\nmcpServers:\n  - name: keep\n    command: a\n    args: []\n")
    manager = ContinueManager(config_path_override=str(path))
    server = STDIOServerConfig(name="s1", command="x")
    monkeypatch.setattr("mcpm.commands.client.ClientRegistry.get_client_manager", lambda *a, **kw: manager)
    monkeypatch.setattr("mcpm.commands.client.global_config_manager.list_servers", lambda: {"s1": server})
    monkeypatch.setattr("mcpm.profile.profile_config.ProfileConfigManager.list_profiles", lambda self: {})
    monkeypatch.setattr("mcpm.commands.client.is_non_interactive", lambda: False)
    monkeypatch.setattr("mcpm.commands.client.should_force_operation", lambda: False)
    # Select s1 and do not add it as disabled
    checkbox = Mock(return_value=Mock(execute=Mock(return_value=["server:s1"])))
    monkeypatch.setattr("mcpm.commands.client.inquirer.checkbox", checkbox)
    monkeypatch.setattr(
        "mcpm.commands.client.inquirer.confirm", Mock(return_value=Mock(execute=Mock(return_value=False)))
    )

    result = CliRunner().invoke(client, ["edit", "continue"])

    assert result.exit_code == 0, result.exception
    assert "Successfully updated" in result.output
    assert manager.list_servers() == ["keep", "mcpm_s1"]
    assert path.read_text().startswith("name: mine\n")
