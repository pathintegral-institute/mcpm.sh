"""Rovo CLI MCP configuration."""

import json
import shutil
from pathlib import Path
from typing import Any

from mcpm.clients.base import JSONClientManager
from mcpm.core.schema import CustomServerConfig, RemoteServerConfig, ServerConfig


class RovoCliManager(JSONClientManager):
    # MCPM import replaces native settings with stdio commands, losing transport and instructions.
    supports_import = False
    supports_disabled_servers = False
    client_key = "rovo-cli"
    display_name = "Rovo CLI"
    download_url = "https://community.atlassian.com/forums/discussion/3315222/introducing-rovo-cli-beta"

    def __init__(self, config_path_override: str | None = None):
        super().__init__(config_path_override or str(Path.home() / ".rovo" / "mcp.json"))

    def is_client_installed(self) -> bool:
        return shutil.which("rovo") is not None

    def _load_config(self) -> dict[str, Any]:
        # Never move or replace an invalid user file, even during client discovery.
        try:
            config = json.loads(Path(self.config_path).read_text(encoding="utf-8"))
        except FileNotFoundError:
            return {"mcpServers": {}}
        if not isinstance(config, dict) or not isinstance(config.setdefault("mcpServers", {}), dict):
            raise ValueError("Expected a Rovo CLI configuration with an mcpServers object")
        if not all(isinstance(entry, dict) for entry in config["mcpServers"].values()):
            raise ValueError("Expected each Rovo CLI server entry to be an object")
        for name, entry in config["mcpServers"].items():
            transport = entry.get("transport", "http" if "url" in entry else "stdio")
            field = (
                {"http": "url", "sse": "url", "stdio": "command"}.get(transport) if isinstance(transport, str) else None
            )
            if not field or not isinstance(entry.get(field), str) or not entry[field].strip():
                raise ValueError(f"Invalid Rovo CLI server entry: {name}")
            try:
                super().from_client_format(name, entry)
            except ValueError:
                # Validation details can contain environment variables or request headers.
                raise ValueError(f"Invalid Rovo CLI server entry: {name}") from None
        return config

    def to_client_format(self, server_config: ServerConfig) -> dict[str, Any]:
        if server_config.enabled is False:
            raise ValueError("Rovo CLI disabled state cannot be set in mcp.json")
        if isinstance(server_config, CustomServerConfig):
            return server_config.config.copy()
        if isinstance(server_config, RemoteServerConfig):
            entry: dict[str, Any] = {"transport": "http", "url": server_config.url}
            if server_config.headers:
                entry["headers"] = server_config.headers
            return entry
        return {**super().to_client_format(server_config), "transport": "stdio"}

    @classmethod
    def from_client_format(cls, server_name: str, client_config: dict[str, Any]) -> ServerConfig:
        # Preserve Rovo-specific options and SSE, which the generic remote model cannot express.
        if client_config.get("transport") == "sse" or "enable_instructions" in client_config:
            return CustomServerConfig(name=server_name, config=client_config)
        return super().from_client_format(server_name, client_config)
