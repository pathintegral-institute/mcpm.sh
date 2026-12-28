"""
Test that the FastMCP proxy performs the MCP handshake only once per stdio server process.
"""

import sys

import fastmcp
import pytest
from fastmcp import Client
from mcp import McpError

from mcpm.core.schema import STDIOServerConfig
from mcpm.fastmcp_integration.proxy import MCPMProxyFactory
from mcpm.monitor.sqlite import SQLiteAccessMonitor

# A stdio MCP server that, like some real servers, accepts `initialize` only once per connection.
# It appends every request method it receives to the file given as its first argument.
# With a gate file as second argument, the first `initialize` is not answered until that file exists;
# with "fail" as third argument it is answered with an error instead for as long as the file is missing.
STRICT_SERVER = """
import json, os, sys, time

initialized = False

def reply(i, result=None, error=None):
    msg = {"jsonrpc": "2.0", "id": i, **({"error": error} if error else {"result": result})}
    print(json.dumps(msg), flush=True)

for line in sys.stdin:
    msg = json.loads(line)
    method, i = msg.get("method"), msg.get("id")
    if i is None:
        continue  # notification
    with open(sys.argv[1], "a") as log:
        log.write(method + "\\n")
    if method == "initialize":
        if initialized:
            reply(i, error={"code": -32600, "message": 'duplicate "initialize" received'})
            continue
        if sys.argv[3:] == ["fail"] and not os.path.exists(sys.argv[2]):
            reply(i, error={"code": -32603, "message": "not ready"})
            continue
        initialized = True
        while len(sys.argv) > 2 and not os.path.exists(sys.argv[2]):
            time.sleep(0.01)
        reply(i, {"protocolVersion": msg["params"]["protocolVersion"],
                  "capabilities": {"tools": {}}, "serverInfo": {"name": "strict", "version": "0"}})
    elif method == "tools/list":
        reply(i, {"tools": [{"name": "ping", "inputSchema": {"type": "object"}}]})
    elif method == "tools/call":
        reply(i, {"content": [{"type": "text", "text": "pong"}]})
    else:
        reply(i, {})
"""


class TestProxyStdioHandshake:
    def _strict_server(self, tmp_path, name, *gate_args):
        """Create a strict stdio server config and return it with the path of its request log."""
        script = tmp_path / "strict_server.py"
        script.write_text(STRICT_SERVER)
        log = tmp_path / f"{name}.log"
        args = [str(script), str(log), *map(str, gate_args)]
        return STDIOServerConfig(name=name, command=sys.executable, args=args), log

    async def _list_and_call_tools(self, proxy):
        """Open one client session on the proxy, list its tools and call each of them."""
        async with Client(proxy) as client:
            names = sorted(tool.name for tool in await client.list_tools())
            results = [await client.call_tool(name, {}, raise_on_error=False) for name in names]
            return names, [result.content[0].text for result in results]

    async def _stop_servers(self, proxy):
        """Stop the stdio server processes that the proxy keeps alive between sessions."""
        await proxy.client_factory().transport.close()

    @pytest.mark.asyncio
    async def test_single_server_initialized_once_across_sessions(self, tmp_path):
        """Test that one stdio server (mcpm run) keeps working over several client sessions."""
        server, log = self._strict_server(tmp_path, "strict")
        factory = MCPMProxyFactory(access_monitor=SQLiteAccessMonitor(db_path=str(tmp_path / "monitor.db")))
        proxy = await factory.create_proxy_for_servers([server], "test")

        try:
            for _ in range(3):
                assert await self._list_and_call_tools(proxy) == (["ping"], ["pong"])
        finally:
            await self._stop_servers(proxy)

        assert log.read_text().split().count("initialize") == 1

    @pytest.mark.asyncio
    async def test_profile_servers_initialized_once_across_sessions(self, tmp_path):
        """Test that several stdio servers (a profile) keep working over several client sessions."""
        first, first_log = self._strict_server(tmp_path, "first")
        second, second_log = self._strict_server(tmp_path, "second")
        factory = MCPMProxyFactory(access_monitor=SQLiteAccessMonitor(db_path=str(tmp_path / "monitor.db")))
        proxy = await factory.create_proxy_for_servers([first, second], "test")

        try:
            for _ in range(3):
                assert await self._list_and_call_tools(proxy) == (["first_ping", "second_ping"], ["pong", "pong"])
        finally:
            await self._stop_servers(proxy)

        assert first_log.read_text().split().count("initialize") == 1
        assert second_log.read_text().split().count("initialize") == 1

    @pytest.mark.asyncio
    async def test_handshake_not_repeated_after_init_timeout(self, tmp_path, monkeypatch):
        """Test that a handshake still in flight when a client's init timeout hits is not sent again."""
        monkeypatch.setattr(fastmcp.settings, "client_init_timeout", 1.0)
        gate = tmp_path / "gate"
        server, log = self._strict_server(tmp_path, "slow", gate)
        factory = MCPMProxyFactory(access_monitor=SQLiteAccessMonitor(db_path=str(tmp_path / "monitor.db")))
        proxy = await factory.create_proxy_for_servers([server], "test")

        try:
            async with Client(proxy) as client:
                # The server holds back its `initialize` reply, so the first request runs into the timeout
                with pytest.raises(McpError, match="Failed to initialize server session"):
                    await client.list_tools()
                gate.touch()
                result = await client.call_tool("ping", {}, raise_on_error=False)
                assert result.content[0].text == "pong"
            assert await self._list_and_call_tools(proxy) == (["ping"], ["pong"])
        finally:
            gate.touch()
            await self._stop_servers(proxy)

        assert log.read_text().split().count("initialize") == 1

    @pytest.mark.asyncio
    async def test_failed_handshake_is_retried_once(self, tmp_path):
        """Test that a handshake the server answered with an error is retried, and only until it succeeds."""
        gate = tmp_path / "gate"
        server, log = self._strict_server(tmp_path, "flaky", gate, "fail")
        factory = MCPMProxyFactory(access_monitor=SQLiteAccessMonitor(db_path=str(tmp_path / "monitor.db")))
        proxy = await factory.create_proxy_for_servers([server], "test")

        try:
            async with Client(proxy) as client:
                with pytest.raises(McpError, match="not ready"):
                    await client.list_tools()
                gate.touch()
                for _ in range(2):
                    result = await client.call_tool("ping", {}, raise_on_error=False)
                    assert result.content[0].text == "pong"
        finally:
            await self._stop_servers(proxy)

        assert log.read_text().split().count("initialize") == 2
