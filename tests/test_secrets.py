"""
Tests for resolving ${NAME} secret references from the environment and the secrets file.
"""

import os
from pathlib import Path
from unittest.mock import patch

import pytest

from mcpm.core import secrets as secrets_module
from mcpm.core.redaction import redact
from mcpm.core.schema import RemoteServerConfig, STDIOServerConfig
from mcpm.core.secrets import (
    SECRETS_FILE_ENV_VAR,
    EnvironmentSource,
    MissingSecretError,
    SecretResolver,
    SecretsFileSource,
    get_secrets_file_path,
    parse_secrets_file,
    resolve_server_references,
)
from mcpm.utils.platform import get_config_directory

TEST_NAMES = ["A", "B", "C", "E", "F", "a"]


@pytest.fixture
def secrets_path(tmp_path, monkeypatch):
    for name in TEST_NAMES:
        monkeypatch.delenv(name, raising=False)
    path = tmp_path / "secrets.env"
    monkeypatch.setenv(SECRETS_FILE_ENV_VAR, str(path))
    return path


@pytest.fixture
def resolver(secrets_path):
    return SecretResolver([EnvironmentSource(), SecretsFileSource(secrets_path)])


def test_resolve_embedded_and_multiple(resolver, monkeypatch):
    monkeypatch.setenv("A", "alpha_value_1")
    monkeypatch.setenv("B", "beta_value_22")
    assert resolver.resolve("Bearer ${A}/${B}") == "Bearer alpha_value_1/beta_value_22"


def test_escape_produces_literal(resolver, monkeypatch):
    monkeypatch.setenv("A", "alpha_value_1")
    assert resolver.resolve("x $${A} y") == "x ${A} y"


def test_invalid_name_left_literal(resolver):
    assert resolver.resolve("${foo bar} ${1X}") == "${foo bar} ${1X}"


def test_text_without_reference_unchanged(resolver):
    assert resolver.resolve("plain $value {x}") == "plain $value {x}"


def test_env_wins_over_file(resolver, secrets_path, monkeypatch):
    secrets_path.write_text("A=from_file_123\n")
    monkeypatch.setenv("A", "from_env_123")
    assert resolver.resolve("${A}") == "from_env_123"


def test_empty_env_falls_back_to_file(resolver, secrets_path, monkeypatch):
    secrets_path.write_text("A=from_file_123\n")
    monkeypatch.setenv("A", "")
    assert resolver.resolve("${A}") == "from_file_123"


def test_missing_raises_with_all_names_and_no_values(resolver, secrets_path, monkeypatch):
    monkeypatch.setenv("C", "secret_c_value")
    with pytest.raises(MissingSecretError) as exc:
        resolver.resolve("${C}${A}${B}${A}")
    assert exc.value.names == ["A", "B"]
    assert str(secrets_path) in str(exc.value)
    assert "secret_c_value" not in str(exc.value)


def test_resolved_values_registered(resolver, monkeypatch):
    monkeypatch.setenv("A", "alpha_value_1")
    resolver.resolve("${A}")
    assert redact("alpha_value_1") == "***"


def test_missing_file_is_empty_source(tmp_path):
    assert parse_secrets_file(tmp_path / "nope.env") == {}


def test_parse_formats(tmp_path):
    path = tmp_path / "secrets.env"
    path.write_bytes(
        "\ufeff# c\r\nexport A=1234567890\r\nB='quoted value'\r\nC=\"dq\"\r\n\r\n"
        "D=abc=def==\r\nE=\r\na=lower_case_1\r\nA=last_value_x\r\n".encode()
    )
    assert parse_secrets_file(path) == {
        "A": "last_value_x",
        "B": "quoted value",
        "C": "dq",
        "D": "abc=def==",
        "E": "",
        "a": "lower_case_1",
    }


def test_empty_file_value_treated_as_unset(resolver, secrets_path):
    secrets_path.write_text("E=\n")
    with pytest.raises(MissingSecretError):
        resolver.resolve("${E}")


def test_file_values_taken_literally(resolver, secrets_path):
    secrets_path.write_text("F='p$${X}q${Y}'\n")
    assert resolver.resolve("${F}") == "p$${X}q${Y}"


def test_bad_line_warns_with_line_number_only(tmp_path, caplog):
    path = tmp_path / "secrets.env"
    path.write_text("GOOD=1\nthis is not valid secretish_text\n")
    parse_secrets_file(path)
    assert "line 2" in caplog.text
    assert "secretish_text" not in caplog.text


@pytest.mark.skipif(os.name == "nt", reason="POSIX permissions")
def test_permission_warning(tmp_path, caplog):
    path = tmp_path / "secrets.env"
    path.write_text("A=1\n")
    path.chmod(0o644)
    parse_secrets_file(path)
    assert "chmod 600" in caplog.text

    caplog.clear()
    path.chmod(0o600)
    parse_secrets_file(path)
    assert "chmod 600" not in caplog.text


def test_default_path(monkeypatch, tmp_path):
    monkeypatch.delenv(SECRETS_FILE_ENV_VAR, raising=False)
    assert get_secrets_file_path() == get_config_directory() / "secrets.env"

    custom = tmp_path / "custom.env"
    monkeypatch.setenv(SECRETS_FILE_ENV_VAR, str(custom))
    assert get_secrets_file_path() == Path(str(custom))


def test_file_read_once(secrets_path):
    secrets_path.write_text("A=from_file_123\n")
    source = SecretsFileSource(secrets_path)
    with patch.object(secrets_module, "parse_secrets_file", wraps=parse_secrets_file) as parse:
        assert source.lookup("A") == "from_file_123"
        assert source.lookup("A") == "from_file_123"
    assert parse.call_count == 1


def test_resolve_server_references_stdio_env(resolver, monkeypatch):
    monkeypatch.setenv("A", "alpha_value_1")
    server = STDIOServerConfig(name="s", command="cmd", args=["--x", "${A}"], env={"K": "${A}", "PLAIN": "x"})

    resolved = resolve_server_references(server, resolver)

    assert resolved.env == {"K": "alpha_value_1", "PLAIN": "x"}
    assert resolved.args == ["--x", "${A}"]
    assert server.env["K"] == "${A}"


def test_resolve_server_references_remote(resolver, monkeypatch):
    monkeypatch.setenv("A", "alpha_value_1")
    monkeypatch.setenv("B", "beta_value_22")
    server = RemoteServerConfig(
        name="r", url="https://h/mcp?key=${A}", headers={"Authorization": "Bearer ${B}", "X-Num": 5}
    )

    resolved = resolve_server_references(server, resolver)

    assert resolved.url == "https://h/mcp?key=alpha_value_1"
    assert resolved.headers == {"Authorization": "Bearer beta_value_22", "X-Num": 5}
    assert server.url == "https://h/mcp?key=${A}"


def test_resolve_server_references_reports_all_missing_names(resolver):
    server = RemoteServerConfig(name="r", url="https://h/mcp?key=${A}", headers={"Authorization": "Bearer ${B}"})

    with pytest.raises(MissingSecretError) as exc:
        resolve_server_references(server, resolver)

    assert exc.value.names == ["A", "B"]


@pytest.mark.skipif(os.name == "nt" or os.geteuid() == 0, reason="POSIX permissions, not as root")
def test_unreadable_file_is_treated_as_empty(secrets_path, resolver, caplog):
    secrets_path.write_text("A=from_file_123\n")
    secrets_path.chmod(0o000)
    try:
        with pytest.raises(MissingSecretError):
            resolver.resolve("${A}")
    finally:
        secrets_path.chmod(0o600)
    assert str(secrets_path) in caplog.text
    assert "from_file_123" not in caplog.text


def test_invalid_utf8_file_is_treated_as_empty(secrets_path, caplog):
    secrets_path.write_bytes(b"A=abc\xff\xfe123\n")
    secrets_path.chmod(0o600)
    assert parse_secrets_file(secrets_path) == {}
    assert str(secrets_path) in caplog.text
