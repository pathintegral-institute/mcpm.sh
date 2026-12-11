# FastMCP Proxy with Multiple Transport Types

The MCPM FastMCP proxy now supports aggregating servers with different transport types (stdio, HTTP, SSE) into a single unified interface.

## Supported Server Types

### 1. STDIO Servers (Local Command-based)
```yaml
name: local-python-server
command: python
args: ["-m", "my_mcp_server"]
env:
  API_KEY: ${MY_API_KEY}
```

### 2. Remote HTTP/SSE Servers
```yaml
name: remote-api-server
url: https://api.example.com/mcp
headers:
  Authorization: Bearer ${TOKEN}
```

### 3. Custom Server Configurations (Client-Specific)
```yaml
name: custom-websocket-server
config:
  url: wss://ws.example.com/mcp
  transport: websocket
  custom_field: value
```

**Note**: CustomServerConfig is used for parsing non-standard MCP configs from client configuration files (like Claude Desktop, Goose, etc.) and is **not processed by MCPM's proxy system**. These are client-specific configurations that don't go through the proxy.

## Secret References

Write `${NAME}` instead of a literal API key or token, so `servers.json` never holds the secret itself. MCPM resolves the references each time it starts a server through its proxy (`mcpm run`, `mcpm profile run`, `mcpm share`, `mcpm profile share`, `mcpm inspect`).

- **Where references work**: stdio `env` values, the remote `url`, and string values in remote `headers`. Other fields, including `command` and `args`, are passed through unchanged. A reference can be the whole value or part of it, as in `Bearer ${TOKEN}`.
- **Lookup order**: the environment of the `mcpm` process first, then the secrets file. An environment variable set to an empty string counts as unset.
- **Secrets file**: `~/.config/mcpm/secrets.env` by default; set `MCPM_SECRETS_FILE` to use another path. Write one `NAME=value` per line. Blank lines, `#` comments, an optional `export ` prefix and one pair of surrounding quotes are allowed; values are otherwise taken literally. Make it readable only by you with `chmod 600 ~/.config/mcpm/secrets.env` (MCPM warns when other users can read it).
- **Literal `${`**: write `$${` to keep a literal `${` in a value. Names must match `[A-Za-z_][A-Za-z0-9_]*`; anything else, such as `${foo bar}`, is left as written.
- **Missing values**: a server with a reference that cannot be resolved is skipped, and the error names the missing variables (never any values). The other servers in the profile still start; if no server is left, the command fails.
- **Redaction**: resolved values of 8 characters or more are replaced with `***` in everything the MCPM process logs (including fastmcp's and uvicorn's logs), in its error messages, in errors the proxy returns to MCP clients, and in the access log.
- **Limitation**: output written by the server processes themselves is not redacted.

```bash
# ~/.config/mcpm/secrets.env
MY_API_KEY=your-api-key
export TOKEN="your-token"
```

## Example: Mixed Profile

You can create a profile that combines servers with different transports:

```bash
# Add a local stdio server
mcpm add mcp-server-time --profile mixed-demo

# Add a remote HTTP server (hypothetical)
mcpm client add --global --server remote-weather --url https://weather-api.com/mcp

# Run the profile - FastMCP proxy handles all transport types
mcpm profile run mixed-demo

# Or run in HTTP mode for sharing
mcpm profile run --http mixed-demo
```

## How It Works

1. **STDIO Servers**: The proxy runs the command directly with the specified arguments and environment
2. **HTTP/SSE Servers**: The proxy connects to the remote URL, forwarding headers as needed
3. **Custom Servers**: These are skipped by the proxy system (client-specific configurations)

## Benefits

- **Unified Interface**: Access all servers through a single endpoint
- **Transport Bridging**: Expose HTTP-only servers via stdio or vice versa
- **Authentication**: Add MCPM authentication layer to any server type
- **Monitoring**: Track usage across all server types uniformly

## FastMCP Proxy Configuration

When MCPM creates the FastMCP proxy, it generates a configuration like:

```json
{
  "mcpServers": {
    "local-server": {
      "command": ["python", "-m", "server"],
      "env": {"KEY": "value"}
    },
    "remote-server": {
      "url": "https://api.example.com/mcp",
      "transport": "http",
      "headers": {"Authorization": "Bearer token"}
    }
  }
}
```

**Note**: CustomServerConfig entries are not included in the proxy configuration as they are client-specific and not processed by MCPM's proxy system.

FastMCP handles the complexity of connecting to each supported server type and presents a unified MCP interface.