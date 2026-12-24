"""
mcpm's own files that cannot be read must never be overwritten
"""

from unittest.mock import Mock

import pytest
from click.testing import CliRunner

from mcpm.commands.client import client
from mcpm.commands.config import config
from mcpm.commands.edit import edit
from mcpm.commands.new import new
from mcpm.commands.profile.edit import edit_profile
from mcpm.commands.profile.remove import remove_profile
from mcpm.commands.uninstall import uninstall
from mcpm.core.schema import STDIOServerConfig
from mcpm.core.source import GitSource, NpxSource, SourcesManager
from mcpm.global_config import GlobalConfigManager
from mcpm.migration import V1ToV2Migrator
from mcpm.profile.profile_config import ProfileConfigManager
from mcpm.utils.config import ConfigManager

SERVER = STDIOServerConfig(name="new", command="npx")


@pytest.mark.parametrize(
    "content",
    [
        b'{"old": {"name": "old", "command": "a"},}',
        b'{"old": {"name": "old", "command": "\xff"}}',
        b'{"old": {"name": "old", "command": "a"}, "half": {"name": "half"}}',
    ],
)
def test_unreadable_servers_file_is_left_untouched(tmp_path, content):
    path = tmp_path / "servers.json"
    path.write_bytes(content)
    manager = GlobalConfigManager(config_path=path, metadata_path=tmp_path / "profiles_metadata.json")

    with pytest.raises(SystemExit) as exit_info:
        manager.add_server(SERVER)

    assert exit_info.value.code == 1
    assert str(path) in manager.load_error
    assert path.read_bytes() == content


@pytest.mark.parametrize(
    "content", [b'{"p": {"name": "p"},}', b'{"p": {"name": "p"}, "half": {"description": "no name"}}']
)
def test_unreadable_profile_metadata_is_left_untouched(tmp_path, content):
    path = tmp_path / "profiles_metadata.json"
    path.write_bytes(content)
    manager = GlobalConfigManager(config_path=tmp_path / "servers.json", metadata_path=path)

    with pytest.raises(SystemExit):
        manager.create_profile_metadata("q")

    assert path.read_bytes() == content


@pytest.mark.parametrize("content", [b"", b"\n", b"\xef\xbb\xbf{}"])
def test_blank_file_and_byte_order_mark_are_readable(tmp_path, content):
    path = tmp_path / "servers.json"
    path.write_bytes(content)
    manager = GlobalConfigManager(config_path=path, metadata_path=tmp_path / "profiles_metadata.json")

    assert manager.load_error is None
    assert manager.add_server(SERVER) is True


@pytest.mark.parametrize(
    "command, args",
    [
        (uninstall, ["old", "--force"]),
        (edit, ["old", "--command", "b"]),
        (edit_profile, ["p", "--name", "z"]),
        (remove_profile, ["p", "--force"]),
    ],
)
def test_commands_stop_on_an_unreadable_servers_file(tmp_path, monkeypatch, command, args):
    path = tmp_path / "servers.json"
    path.write_text("{oops")
    metadata_path = tmp_path / "profiles_metadata.json"
    metadata_path.write_text('{"p": {"name": "p", "description": "mine"}}')
    manager = GlobalConfigManager(config_path=path, metadata_path=metadata_path)
    profiles = ProfileConfigManager(global_config_manager=manager)
    monkeypatch.setattr("mcpm.commands.uninstall.global_config_manager", manager)
    monkeypatch.setattr("mcpm.commands.edit.global_config_manager", manager)
    # the profile package re-exports names that shadow these modules, so patch the command globals
    for profile_command in (edit_profile, remove_profile):
        monkeypatch.setitem(profile_command.callback.__globals__, "profile_config_manager", profiles)

    result = CliRunner().invoke(command, args)

    assert result.exit_code == 1
    assert "Cannot read" in result.output
    assert path.read_text() == "{oops"
    assert metadata_path.read_text() == '{"p": {"name": "p", "description": "mine"}}'


@pytest.mark.parametrize(
    "name, write",
    [
        ("config.json", lambda manager: manager.set_config("node_executable", "npx")),
        ("auth.json", lambda manager: manager.save_auth_config("new-key")),
    ],
)
def test_unreadable_settings_are_left_untouched(tmp_path, name, write):
    path = tmp_path / name
    path.write_text('{"api_key": "mine",}')
    manager = ConfigManager(config_path=tmp_path / "config.json", auth_path=tmp_path / "auth.json")

    with pytest.raises(SystemExit) as exit_info:
        write(manager)

    assert exit_info.value.code == 1
    assert path.read_text() == '{"api_key": "mine",}'


def test_config_unset_stops_on_an_unreadable_file(tmp_path, monkeypatch):
    path = tmp_path / "config.json"
    path.write_text("{oops")
    monkeypatch.setattr(
        "mcpm.commands.config.ConfigManager",
        lambda: ConfigManager(config_path=path, auth_path=tmp_path / "auth.json"),
    )

    result = CliRunner().invoke(config, ["unset", "node_executable"])

    assert result.exit_code == 1
    assert "Cannot read" in result.output
    assert path.read_text() == "{oops"


@pytest.mark.parametrize("content", ["{oops", '{"old": {"type": "npx", "package": "a"}, "half": {"type": "npx"}}'])
def test_unreadable_sources_file_is_left_untouched(tmp_path, content):
    path = tmp_path / "sources.json"
    path.write_text(content)

    with pytest.raises(SystemExit) as exit_info:
        SourcesManager(path).set("new", NpxSource(package="b"))

    assert exit_info.value.code == 1
    assert path.read_text() == content


@pytest.mark.parametrize("content", ["null", "[]", '[{"name": "old"}]', '"text"'])
def test_json_that_is_not_an_object_is_left_untouched(tmp_path, content):
    paths = [tmp_path / name for name in ("servers", "metadata", "config", "auth", "sources")]
    for path in paths:
        path.write_text(content)
    servers, metadata, config_path, auth, sources = paths
    manager = GlobalConfigManager(config_path=servers, metadata_path=metadata)
    settings = ConfigManager(config_path=config_path, auth_path=auth)
    writes = [
        lambda: manager.add_server(SERVER),
        lambda: manager.create_profile_metadata("q"),
        lambda: settings.set_config("node_executable", "npx"),
        lambda: settings.save_auth_config("key"),
        lambda: SourcesManager(sources).set("new", NpxSource(package="b")),
    ]

    assert settings.get_config() == {}
    for write in writes:
        with pytest.raises(SystemExit):
            write()
    assert [path.read_text() for path in paths] == [content] * len(paths)


@pytest.mark.parametrize(
    "command, args",
    [(uninstall, ["old", "--force"]), (new, ["n", "--type", "stdio", "--command", "echo"])],
)
def test_commands_check_sources_before_changing_the_server_list(tmp_path, monkeypatch, command, args):
    servers = tmp_path / "servers.json"
    servers.write_text('{"old": {"name": "old", "command": "a"}}')
    sources = tmp_path / "sources.json"
    sources.write_text('{"old": {"type": "npx", "package": "a"}, "half": {"type": "npx"}}')
    manager = GlobalConfigManager(config_path=servers, metadata_path=tmp_path / "profiles_metadata.json")
    name = command.callback.__module__
    monkeypatch.setattr(f"{name}.global_config_manager", manager)
    monkeypatch.setattr(f"{name}.SourcesManager", lambda: SourcesManager(sources))
    before = servers.read_text()

    result = CliRunner().invoke(command, args)

    assert result.exit_code == 1
    assert servers.read_text() == before


@pytest.mark.parametrize("unreadable", ["servers.json", "profiles_metadata.json"])
def test_import_and_migrate_check_both_files_first(tmp_path, monkeypatch, unreadable):
    (tmp_path / unreadable).write_text("{oops")
    manager = GlobalConfigManager(
        config_path=tmp_path / "servers.json", metadata_path=tmp_path / "profiles_metadata.json"
    )
    monkeypatch.setattr("mcpm.commands.client.global_config_manager", manager)
    cursor = Mock()
    monkeypatch.setattr("mcpm.commands.client.ClientRegistry.get_client_manager", lambda *a, **kw: cursor)
    migrator = V1ToV2Migrator(config_dir=tmp_path)
    migrator.global_config = manager

    result = CliRunner().invoke(client, ["import", "cursor"])
    with pytest.raises(SystemExit):
        migrator.migrate_config()

    assert result.exit_code == 1
    cursor.get_servers.assert_not_called()
    assert [path.name for path in tmp_path.iterdir()] == [unreadable]


def test_timestamps_are_skipped_for_an_unreadable_sources_file(tmp_path):
    path = tmp_path / "sources.json"
    content = '{"repo": {"type": "git", "path": "/repo"}, "half": {"type": "npx"}}'
    path.write_text(content)
    sources = SourcesManager(path)

    sources.mark_checked("repo")
    sources.mark_updated("repo")

    assert sources.get("repo") == GitSource(path="/repo")
    assert path.read_text() == content
