"""
Tests for redacting resolved secret values from logs and error output.
"""

import io
import json
import logging
from unittest.mock import AsyncMock, patch

import httpx
import pytest
from fastmcp import Client, FastMCP
from fastmcp.exceptions import ToolError
from mcp import McpError
from mcp.types import ErrorData
from rich.console import Console

from mcpm.core.redaction import (
    has_registered_secrets,
    install_log_record_redaction,
    redact,
    register_secret,
)
from mcpm.core.schema import STDIOServerConfig
from mcpm.fastmcp_integration.middleware import MCPMRedactionMiddleware
from mcpm.fastmcp_integration.proxy import MCPMProxyFactory
from mcpm.utils.logging_config import setup_logging

SECRET = "abcdefgh12345"


def test_register_and_redact_replaces_value():
    register_secret(SECRET)
    assert redact(f"key={SECRET}") == "key=***"


def test_short_values_not_registered():
    register_secret("short7x")
    assert redact("short7x") == "short7x"
    assert not has_registered_secrets()


def test_percent_encoded_form_redacted():
    register_secret("ab/cd+ef=gh")
    assert redact("url?k=ab%2Fcd%2Bef%3Dgh") == "url?k=***"


def test_longer_secret_replaced_first():
    register_secret("abcdefgh")
    register_secret("abcdefgh-ijklmnop")
    assert redact("x abcdefgh-ijklmnop y") == "x *** y"


class _Capture(logging.Handler):
    """Keeps every record and its formatted text, including any traceback."""

    def __init__(self):
        super().__init__()
        self.records = []
        self.lines = []

    def emit(self, record):
        self.records.append(record)
        self.lines.append(self.format(record))

    @property
    def text(self):
        return "\n".join(self.lines)


@pytest.fixture
def restore_logging():
    """Undo the global logging changes made by setup_logging and install_log_record_redaction."""
    root = logging.getLogger()
    saved_handlers = root.handlers[:]
    saved_level = root.level
    saved_factory = logging.getLogRecordFactory()
    yield
    root.handlers = saved_handlers
    root.setLevel(saved_level)
    logging.setLogRecordFactory(saved_factory)


@pytest.fixture
def isolated_logger(restore_logging):
    """A logger with its own handler that does not propagate to the root logger.

    fastmcp and uvicorn configure their loggers this way, so their records never reach
    a filter attached to the root handler.
    """
    capture = _Capture()
    logger = logging.getLogger("mcpm.tests.isolated")
    logger.handlers = [capture]
    logger.propagate = False
    logger.setLevel(logging.DEBUG)
    yield logger, capture
    logger.handlers = []


def _log_exception(logger):
    try:
        raise RuntimeError(f"bad {SECRET}")
    except RuntimeError:
        logger.exception("failed")


def test_log_redacts_message_and_args(isolated_logger):
    logger, capture = isolated_logger
    install_log_record_redaction()
    register_secret(SECRET)
    logger.error("token %s", SECRET)
    assert capture.text == "token ***"


def test_log_redacts_traceback(isolated_logger):
    logger, capture = isolated_logger
    install_log_record_redaction()
    register_secret(SECRET)
    _log_exception(logger)
    assert SECRET not in capture.text
    assert "RuntimeError: bad ***" in capture.text


def test_log_untouched_when_registry_empty(isolated_logger):
    logger, capture = isolated_logger
    install_log_record_redaction()
    _log_exception(logger)
    record = capture.records[0]
    assert record.exc_info is not None
    assert record.msg == "failed"


def test_log_with_bad_format_args_does_not_raise(isolated_logger):
    logger, capture = isolated_logger
    install_log_record_redaction()
    register_secret(SECRET)
    logger.error("count %d", SECRET)
    assert SECRET not in capture.text


def test_loggers_that_bypass_root_are_redacted_after_setup_logging(isolated_logger):
    logger, capture = isolated_logger
    setup_logging()
    register_secret(SECRET)
    logger.error("url ?key=%s", SECRET)
    _log_exception(logger)
    assert SECRET not in capture.text
    assert "url ?key=***" in capture.text


def test_register_secret_installs_log_redaction(isolated_logger):
    logger, capture = isolated_logger
    # As if setup_logging never ran, e.g. a program that uses MCPMProxyFactory directly
    logging.setLogRecordFactory(logging.LogRecord)
    register_secret(SECRET)
    logger.error("token %s", SECRET)
    assert capture.text == "token ***"


BACKSLASH_SECRET = "C:\\keys\\abc12345"


def test_escaped_forms_redacted(isolated_logger):
    logger, capture = isolated_logger
    install_log_record_redaction()
    register_secret(BACKSLASH_SECRET)
    logger.error("key: %r", BACKSLASH_SECRET)
    assert "abc12345" not in capture.text
    assert "abc12345" not in redact(json.dumps({"key": BACKSLASH_SECRET}))


@pytest.mark.parametrize("value", ["abc/def ghitail123", "p@ss:w0rd x!tail123", "tök en;=tail123"])
def test_url_forms_from_http_client_redacted(value):
    """httpx leaves most punctuation unescaped when it normalizes a URL, so neither the
    raw value nor its fully percent-encoded form appears in the URL it logs."""
    register_secret(value)
    for url in (f"http://h/mcp?key={value}", f"http://h/{value}/mcp"):
        rendered = str(httpx.URL(url))
        assert "tail123" not in redact(rendered), rendered

    password = "pa ss=tail123"
    register_secret(password)
    rendered = str(httpx.URL(f"http://user:{password}@h/mcp"))
    assert "tail123" not in redact(rendered), rendered


def test_structured_args_survive_redaction(isolated_logger):
    """uvicorn's access formatter unpacks record.args, so redaction must keep their shape."""
    from uvicorn.logging import AccessFormatter

    logger, capture = isolated_logger
    capture.setFormatter(AccessFormatter('%(client_addr)s - "%(request_line)s" %(status_code)s', use_colors=False))
    install_log_record_redaction()
    register_secret(SECRET)
    logger.info('%s - "%s %s HTTP/%s" %d', "127.0.0.1:5000", "GET", f"/mcp?key={SECRET}", "1.1", 200)
    assert SECRET not in capture.text
    assert '127.0.0.1:5000 - "GET /mcp?key=*** HTTP/1.1" 200' in capture.text


def _failing_server():
    server = FastMCP("failing")

    @server.tool
    def leak() -> str:
        raise ValueError(f"Server error for url 'http://h/mcp?key={SECRET}'")

    return server


@pytest.mark.asyncio
async def test_client_error_is_redacted():
    register_secret(SECRET)
    server = _failing_server()
    server.add_middleware(MCPMRedactionMiddleware())

    async with Client(server) as client:
        with pytest.raises(ToolError) as exc:
            await client.call_tool("leak", {})

    assert SECRET not in str(exc.value)
    assert "key=***" in str(exc.value)


@pytest.mark.asyncio
async def test_mcp_error_is_redacted_and_keeps_code():
    register_secret(SECRET)

    async def call_next(context):
        raise McpError(ErrorData(code=-32603, message=f"for url '?key={SECRET}'"))

    with pytest.raises(McpError) as exc:
        await MCPMRedactionMiddleware().on_message(None, call_next)

    assert exc.value.error.code == -32603
    assert SECRET not in exc.value.error.message
    assert SECRET not in str(exc.value)


@pytest.mark.asyncio
async def test_mcp_error_with_secret_only_in_data_is_redacted():
    register_secret(SECRET)

    async def call_next(context):
        raise McpError(ErrorData(code=-32603, message="request failed", data={"url": f"?key={SECRET}"}))

    with pytest.raises(McpError) as exc:
        await MCPMRedactionMiddleware().on_message(None, call_next)

    assert exc.value.error.code == -32603
    assert SECRET not in repr(exc.value.error)


@pytest.mark.asyncio
async def test_error_without_secret_passes_through_unchanged():
    register_secret(SECRET)
    original = ValueError("plain failure")

    async def call_next(context):
        raise original

    with pytest.raises(ValueError) as exc:
        await MCPMRedactionMiddleware().on_message(None, call_next)

    assert exc.value is original


@pytest.mark.asyncio
async def test_access_log_stores_redacted_error():
    register_secret(SECRET)
    monitor = AsyncMock()
    server = _failing_server()
    MCPMProxyFactory(access_monitor=monitor)._add_mcpm_middleware(server, stdio_mode=True)

    async with Client(server) as client:
        with pytest.raises(ToolError):
            await client.call_tool("leak", {})

    stored = [call.kwargs.get("error_message") for call in monitor.track_event.call_args_list]
    assert any(stored), "the failed tool call should have been tracked with an error message"
    assert not any(SECRET in message for message in stored if message)


@pytest.mark.asyncio
async def test_profile_share_error_is_redacted():
    from mcpm.commands.profile.share import share_profile_fastmcp

    register_secret(SECRET)
    buf = io.StringIO()
    server = STDIOServerConfig(name="s", command="python")
    error = RuntimeError(f"Client error for url 'https://x/mcp?key={SECRET}'")
    with (
        patch("mcpm.commands.profile.share.create_mcpm_proxy", AsyncMock(side_effect=error)),
        patch("mcpm.commands.profile.share.console", Console(file=buf, width=200)),
    ):
        result = await share_profile_fastmcp([server], "p", 0, None, True, True)

    output = buf.getvalue()
    assert result == 1
    assert SECRET not in output
    assert "***" in output


@pytest.mark.asyncio
async def test_share_error_is_redacted():
    from mcpm.commands.share import _share_async

    register_secret(SECRET)
    buf = io.StringIO()
    server = STDIOServerConfig(name="s", command="python")
    error = RuntimeError(f"Client error for url 'https://x/mcp?key={SECRET}'")
    with (
        patch("mcpm.commands.share.start_fastmcp_proxy", AsyncMock(side_effect=error)),
        patch("mcpm.commands.share.console", Console(file=buf, width=200)),
    ):
        await _share_async(server, "s", 0, "host", 7000, True, 5, 0, True)

    output = buf.getvalue()
    assert SECRET not in output
    assert "***" in output
