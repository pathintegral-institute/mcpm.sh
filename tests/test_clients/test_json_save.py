import json
import os
import stat

import pytest

from mcpm.clients.client_registry import ClientRegistry


@pytest.mark.parametrize("failure", ["serialize", "write", "replace"])
def test_failed_json_save_leaves_config_and_no_temp_files(tmp_path, monkeypatch, failure):
    path = tmp_path / "mcp.json"
    before = '{"mcpServers": {"old": {"command": "keep"}}}'
    path.write_text(before)
    manager = ClientRegistry.get_client_manager("rovo-cli", str(path))

    def fail_write(data, stream, **kwargs):
        stream.write("{")
        raise OSError("disk full")

    def fail_replace(source, target):
        raise OSError("replace failed")

    config = {"mcpServers": {}}
    if failure == "serialize":
        config["bad"] = object()
    elif failure == "write":
        monkeypatch.setattr(json, "dump", fail_write)
    else:
        monkeypatch.setattr(os, "replace", fail_replace)

    assert manager._save_config(config) is False
    assert path.read_text() == before
    assert list(tmp_path.iterdir()) == [path]


@pytest.mark.skipif(os.name == "nt", reason="POSIX modes and unprivileged symlinks")
def test_json_save_updates_symlink_target_and_preserves_mode(tmp_path):
    path = tmp_path / "mcp.json"
    target = tmp_path / "settings.json"
    target.write_text("{}")
    target.chmod(0o640)
    path.symlink_to(target.name)
    manager = ClientRegistry.get_client_manager("rovo-cli", str(path))
    config = {"mcpServers": {"new": {"command": "run"}}}
    assert manager._save_config(config)
    assert path.is_symlink()
    assert json.loads(target.read_text()) == config
    assert stat.S_IMODE(target.stat().st_mode) == 0o640
