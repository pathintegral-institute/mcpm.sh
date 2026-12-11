"""
Runtime resolution of ${NAME} secret references in server configurations.

servers.json may contain references such as ``Bearer ${DEVIN_API_KEY}`` instead of
plaintext secrets. When MCPM starts a server, each reference is looked up in an
ordered list of sources: the MCPM process environment first, then the secrets file
(``~/.config/mcpm/secrets.env`` by default). Clients pass very different
environments to MCPM (some only a handful of variables), so the secrets file is what
makes references resolve the same way from every client.

Resolved values only live in memory and are registered for redaction.
"""

import logging
import os
import re
from pathlib import Path
from typing import Dict, List, Optional, Protocol, Sequence

from mcpm.core.redaction import register_secret
from mcpm.core.schema import RemoteServerConfig, ServerConfig, STDIOServerConfig
from mcpm.utils.platform import get_config_directory

logger = logging.getLogger(__name__)

SECRETS_FILE_ENV_VAR = "MCPM_SECRETS_FILE"
DEFAULT_SECRETS_FILENAME = "secrets.env"

_NAME_PATTERN = r"[A-Za-z_][A-Za-z0-9_]*"
_NAME_RE = re.compile(rf"^{_NAME_PATTERN}$")
# "$${" is an escape for a literal "${"; otherwise "${NAME}" is a reference.
_REFERENCE_RE = re.compile(rf"\$\$\{{|\$\{{({_NAME_PATTERN})\}}")


class SecretSource(Protocol):
    description: str

    def lookup(self, name: str) -> Optional[str]:
        """Return the value for name, or None when it is absent or empty."""
        ...


class EnvironmentSource:
    description = "environment"

    def lookup(self, name: str) -> Optional[str]:
        return os.environ.get(name) or None


class SecretsFileSource:
    def __init__(self, path: Path):
        self.path = path
        self.description = f"secrets file {path}"
        self._values: Optional[Dict[str, str]] = None

    def lookup(self, name: str) -> Optional[str]:
        if self._values is None:
            self._values = parse_secrets_file(self.path)
        return self._values.get(name) or None


class MissingSecretError(Exception):
    """Raised when one or more references cannot be resolved from any source."""

    def __init__(self, names: List[str], sources: List[str]):
        self.names = names
        self.sources = sources
        super().__init__(f"unresolved secret references: {', '.join(names)} (searched: {', '.join(sources)})")


class SecretResolver:
    def __init__(self, sources: Sequence[SecretSource]):
        self.sources = list(sources)

    def _lookup(self, name: str) -> Optional[str]:
        for source in self.sources:
            value = source.lookup(name)
            if value is not None:
                return value
        return None

    def resolve(self, text: str) -> str:
        """Replace every ${NAME} in text; raise MissingSecretError listing all unresolved names."""
        values: Dict[str, str] = {}
        missing: List[str] = []
        for match in _REFERENCE_RE.finditer(text):
            name = match.group(1)
            if name is None or name in values or name in missing:
                continue
            value = self._lookup(name)
            if value is None:
                missing.append(name)
            else:
                values[name] = value
        if missing:
            raise MissingSecretError(missing, [source.description for source in self.sources])

        for value in values.values():
            register_secret(value)

        def substitute(match: re.Match) -> str:
            name = match.group(1)
            return "${" if name is None else values[name]

        return _REFERENCE_RE.sub(substitute, text)


def get_secrets_file_path() -> Path:
    override = os.environ.get(SECRETS_FILE_ENV_VAR)
    if override:
        return Path(override)
    return get_config_directory() / DEFAULT_SECRETS_FILENAME


def parse_secrets_file(path: Path) -> Dict[str, str]:
    """Parse a dotenv-style secrets file. A missing file is an empty source.

    Supported: NAME=value lines, an optional "export " prefix, "#" comments, blank
    lines, and values wrapped in one pair of matching quotes. Values are taken
    literally (no escapes, no expansion); a later duplicate key wins. Warnings name
    the line number only, never the line content.
    """
    try:
        if not path.is_file():
            return {}
        mode = path.stat().st_mode
        text = path.read_text(encoding="utf-8-sig")
    except (OSError, UnicodeDecodeError) as err:
        # Treat the file as an empty source so only the servers that need it are skipped.
        # Name the error type only: a decode error message quotes bytes from the file.
        logger.warning(f"Cannot read secrets file {path} ({type(err).__name__}); ignoring it")
        return {}

    if os.name != "nt" and mode & 0o077:
        logger.warning(f"Secrets file {path} is readable by other users; run: chmod 600 {path}")

    values: Dict[str, str] = {}
    for line_number, raw_line in enumerate(text.splitlines(), start=1):
        line = raw_line.strip()
        if not line or line.startswith("#"):
            continue
        if line.startswith("export "):
            line = line[len("export ") :].lstrip()
        key, separator, value = line.partition("=")
        key = key.strip()
        if not separator or not _NAME_RE.match(key):
            logger.warning(f"Ignoring invalid line {line_number} in secrets file {path}")
            continue
        value = value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in ("'", '"'):
            value = value[1:-1]
        values[key] = value
    return values


_default_resolver: Optional[SecretResolver] = None


def get_default_resolver() -> SecretResolver:
    global _default_resolver
    if _default_resolver is None:
        _default_resolver = SecretResolver([EnvironmentSource(), SecretsFileSource(get_secrets_file_path())])
    return _default_resolver


def reset_default_resolver() -> None:
    global _default_resolver
    _default_resolver = None


def resolve_server_references(server: ServerConfig, resolver: SecretResolver) -> ServerConfig:
    """Return a copy of server with ${NAME} references resolved in the fields that accept them.

    Only stdio env values and remote url and string header values are resolved; command,
    args and other server types are returned untouched. The input object is never
    modified. Missing names from every field are collected and raised together, so the
    error tells the user everything they need to add in one go.
    """
    missing: List[str] = []

    def resolve(text: str) -> str:
        try:
            return resolver.resolve(text)
        except MissingSecretError as err:
            missing.extend(name for name in err.names if name not in missing)
            return text

    if isinstance(server, STDIOServerConfig):
        update = {"env": {key: resolve(value) for key, value in server.env.items()}}
    elif isinstance(server, RemoteServerConfig):
        update = {
            "url": resolve(server.url),
            "headers": {
                key: resolve(value) if isinstance(value, str) else value for key, value in server.headers.items()
            },
        }
    else:
        return server

    if missing:
        raise MissingSecretError(missing, [source.description for source in resolver.sources])
    return server.model_copy(update=update)
