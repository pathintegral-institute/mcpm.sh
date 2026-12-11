"""
Test cases for FastMCP proxy integration with different server types.
"""

import logging
from unittest.mock import Mock, patch

import pytest

from mcpm.core.schema import CustomServerConfig, RemoteServerConfig, STDIOServerConfig
from mcpm.core.secrets import SecretResolver
from mcpm.fastmcp_integration.proxy import MCPMProxyFactory


class TestFastMCPProxy:
    @pytest.mark.asyncio
    async def test_proxy_stdio_server(self):
        """Test proxy configuration for STDIO server."""
        server = STDIOServerConfig(
            name="test-stdio", command="python", args=["-m", "test_server"], env={"API_KEY": "test123"}
        )

        factory = MCPMProxyFactory()
        with patch("mcpm.fastmcp_integration.proxy.FastMCP") as mock_fastmcp:
            mock_proxy = Mock()
            mock_fastmcp.as_proxy.return_value = mock_proxy

            await factory.create_proxy_for_servers([server], "test")

            # Verify the proxy config
            mock_fastmcp.as_proxy.assert_called_once()
            config = mock_fastmcp.as_proxy.call_args[0][0]

            assert hasattr(config, "mcpServers")
            assert "test-stdio" in config.mcpServers

            server_config = config.mcpServers["test-stdio"]
            # Command should be a string with args properly quoted
            assert server_config.command == "python"
            assert server_config.args == ["-m", "test_server"]
            assert server_config.env == {"MCPM_STDIO_SERVER": "true", "API_KEY": "test123"}

    @pytest.mark.asyncio
    async def test_proxy_remote_server(self):
        """Test proxy configuration for RemoteServerConfig (HTTP/SSE)."""
        server = RemoteServerConfig(
            name="test-remote", url="https://api.example.com/mcp", headers={"Authorization": "Bearer token123"}
        )

        factory = MCPMProxyFactory()
        with patch("mcpm.fastmcp_integration.proxy.FastMCP") as mock_fastmcp:
            mock_proxy = Mock()
            mock_fastmcp.as_proxy.return_value = mock_proxy

            await factory.create_proxy_for_servers([server], "test")

            # Verify the proxy config
            config = mock_fastmcp.as_proxy.call_args[0][0]

            assert "test-remote" in config.mcpServers
            server_config = config.mcpServers["test-remote"]
            assert server_config.url == "https://api.example.com/mcp"
            assert server_config.headers == {"Authorization": "Bearer token123"}
            # transport field is not included in our config - FastMCP handles it automatically

    @pytest.mark.asyncio
    async def test_proxy_custom_server_skipped(self):
        """Test that CustomServerConfig is skipped (not processed by proxy)."""
        custom_config = {
            "url": "wss://custom.example.com/mcp",
            "transport": "websocket",
            "custom_field": "custom_value",
        }
        server = CustomServerConfig(name="test-custom", config=custom_config)

        factory = MCPMProxyFactory()

        # This should raise an exception since CustomServerConfig is skipped
        # and no supported servers remain for the proxy
        with pytest.raises(ValueError, match="No supported servers to proxy"):
            await factory.create_proxy_for_servers([server], "test")

    @pytest.mark.asyncio
    async def test_proxy_mixed_servers(self):
        """Test proxy configuration with mixed server types."""
        servers = [
            STDIOServerConfig(name="stdio-server", command="node", args=["server.js"]),
            RemoteServerConfig(name="http-server", url="https://api.example.com/mcp"),
            CustomServerConfig(name="custom-server", config={"special": "config"}),
        ]

        factory = MCPMProxyFactory()
        with patch("mcpm.fastmcp_integration.proxy.FastMCP") as mock_fastmcp:
            mock_proxy = Mock()
            mock_fastmcp.as_proxy.return_value = mock_proxy

            await factory.create_proxy_for_servers(servers, "mixed")

            # Verify only standard servers are in the config (CustomServerConfig is skipped)
            config = mock_fastmcp.as_proxy.call_args[0][0]

            assert len(config.mcpServers) == 2  # Only stdio and http servers
            assert "stdio-server" in config.mcpServers
            assert "http-server" in config.mcpServers
            assert "custom-server" not in config.mcpServers  # Skipped

            # Verify each server has correct config
            assert config.mcpServers["stdio-server"].command == "node"
            assert config.mcpServers["stdio-server"].args == ["server.js"]
            assert config.mcpServers["http-server"].url == "https://api.example.com/mcp"

    @pytest.mark.asyncio
    async def test_proxy_auth_middleware_stdio_mode(self):
        """Test that auth middleware is skipped in stdio mode."""
        server = STDIOServerConfig(name="test", command="test")

        # Create factory with auth enabled
        factory = MCPMProxyFactory(auth_enabled=True, api_key="secret")

        with patch("mcpm.fastmcp_integration.proxy.FastMCP") as mock_fastmcp:
            mock_proxy = Mock()
            mock_proxy.add_middleware = Mock()
            mock_fastmcp.as_proxy.return_value = mock_proxy

            # Create proxy in stdio mode (default)
            await factory.create_proxy_for_servers([server], stdio_mode=True)

            # Check that auth middleware was NOT added
            middleware_types = [type(call[0][0]).__name__ for call in mock_proxy.add_middleware.call_args_list]
            assert "MCPMAuthMiddleware" not in middleware_types

    @pytest.mark.asyncio
    async def test_proxy_auth_middleware_http_mode(self):
        """Test that auth middleware is added in HTTP mode."""
        server = RemoteServerConfig(name="test", url="http://example.com")

        # Create factory with auth enabled
        factory = MCPMProxyFactory(auth_enabled=True, api_key="secret")

        with patch("mcpm.fastmcp_integration.proxy.FastMCP") as mock_fastmcp:
            mock_proxy = Mock()
            mock_proxy.add_middleware = Mock()
            mock_fastmcp.as_proxy.return_value = mock_proxy

            # Create proxy in HTTP mode
            await factory.create_proxy_for_servers([server], stdio_mode=False)

            # Check that auth middleware WAS added
            middleware_types = [type(call[0][0]).__name__ for call in mock_proxy.add_middleware.call_args_list]
            assert "MCPMAuthMiddleware" in middleware_types

    @pytest.mark.asyncio
    async def test_proxy_forwards_instructions(self):
        """Test that instructions are passed through to the FastMCP proxy."""
        server = RemoteServerConfig(name="test", url="http://example.com")
        factory = MCPMProxyFactory()

        with patch("mcpm.fastmcp_integration.proxy.FastMCP") as mock_fastmcp:
            mock_fastmcp.as_proxy.return_value = Mock()

            await factory.create_proxy_for_servers([server], instructions="Use web_search for general queries.")

            assert mock_fastmcp.as_proxy.call_args.kwargs["instructions"] == "Use web_search for general queries."

    @pytest.mark.asyncio
    async def test_proxy_without_instructions(self):
        """Test that the proxy has no instructions when none are given."""
        server = RemoteServerConfig(name="test", url="http://example.com")
        factory = MCPMProxyFactory()

        with patch("mcpm.fastmcp_integration.proxy.FastMCP") as mock_fastmcp:
            mock_fastmcp.as_proxy.return_value = Mock()

            await factory.create_proxy_for_servers([server])

            assert mock_fastmcp.as_proxy.call_args.kwargs.get("instructions") is None


class FakeSource:
    """In-memory secret source so proxy tests do not depend on the real environment or secrets file."""

    description = "fake"

    def __init__(self, values):
        self.values = values

    def lookup(self, name):
        return self.values.get(name)


SECRET_VALUES = {"A": "alpha_value_1", "B": "beta_value_22", "C": "gamma_value_333"}


def make_factory():
    return MCPMProxyFactory(access_monitor=Mock(), secret_resolver=SecretResolver([FakeSource(SECRET_VALUES)]))


class TestProxySecretReferences:
    @pytest.mark.asyncio
    async def test_proxy_resolves_env_headers_url(self):
        servers = [
            STDIOServerConfig(name="s1", command="cmd", env={"K": "${A}"}),
            RemoteServerConfig(name="r1", url="https://h/mcp?key=${B}", headers={"Authorization": "Bearer ${C}"}),
        ]

        with patch("mcpm.fastmcp_integration.proxy.FastMCP") as mock_fastmcp:
            await make_factory().create_proxy_for_servers(servers)
            config = mock_fastmcp.as_proxy.call_args[0][0]

        assert config.mcpServers["s1"].env == {"MCPM_STDIO_SERVER": "true", "K": "alpha_value_1"}
        assert config.mcpServers["r1"].url == "https://h/mcp?key=beta_value_22"
        assert config.mcpServers["r1"].headers == {"Authorization": "Bearer gamma_value_333"}

    @pytest.mark.asyncio
    async def test_proxy_skips_server_with_missing_reference(self, caplog):
        servers = [
            STDIOServerConfig(name="s1", command="cmd", env={"K": "${A}"}),
            STDIOServerConfig(name="s2", command="cmd", env={"K": "${MISSING}"}),
        ]

        with patch("mcpm.fastmcp_integration.proxy.FastMCP") as mock_fastmcp:
            await make_factory().create_proxy_for_servers(servers)
            config = mock_fastmcp.as_proxy.call_args[0][0]

        assert list(config.mcpServers) == ["s1"]
        assert "s2" in caplog.text
        assert "MISSING" in caplog.text

    @pytest.mark.asyncio
    async def test_proxy_shared_variable_only_failing_server_skipped(self):
        servers = [
            STDIOServerConfig(name="s1", command="cmd", env={"K": "${A}"}),
            STDIOServerConfig(name="s2", command="cmd", env={"K": "${A}", "L": "${MISSING}"}),
        ]

        with patch("mcpm.fastmcp_integration.proxy.FastMCP") as mock_fastmcp:
            await make_factory().create_proxy_for_servers(servers)
            config = mock_fastmcp.as_proxy.call_args[0][0]

        assert list(config.mcpServers) == ["s1"]
        assert config.mcpServers["s1"].env["K"] == "alpha_value_1"

    @pytest.mark.asyncio
    async def test_proxy_all_missing_raises(self):
        servers = [STDIOServerConfig(name="s1", command="cmd", env={"K": "${MISSING}"})]

        with pytest.raises(ValueError, match="No supported servers to proxy") as exc:
            await make_factory().create_proxy_for_servers(servers)

        assert "unresolved secret references" in str(exc.value)
        assert "s1" in str(exc.value)

    @pytest.mark.asyncio
    async def test_proxy_does_not_mutate_input(self):
        server = STDIOServerConfig(name="s1", command="cmd", env={"K": "${A}"})

        with patch("mcpm.fastmcp_integration.proxy.FastMCP"):
            await make_factory().create_proxy_for_servers([server])

        assert server.env["K"] == "${A}"

    @pytest.mark.asyncio
    async def test_proxy_logs_contain_no_values(self, caplog):
        caplog.set_level(logging.DEBUG)
        servers = [
            STDIOServerConfig(name="s1", command="cmd", env={"K": "${A}"}),
            RemoteServerConfig(name="r1", url="https://h/mcp?key=${B}", headers={"X": "${MISSING}"}),
            RemoteServerConfig(name="r2", url="https://h/mcp", headers={"Authorization": "Bearer ${C}"}),
        ]

        with patch("mcpm.fastmcp_integration.proxy.FastMCP"):
            await make_factory().create_proxy_for_servers(servers)

        for value in SECRET_VALUES.values():
            assert value not in caplog.text
