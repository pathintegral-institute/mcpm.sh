"""
Configuration utilities for MCPM
"""

import json
import logging
import sys
from pathlib import Path
from typing import Any, Dict, Optional

from rich.markup import escape

from mcpm.utils.display import print_error
from mcpm.utils.platform import get_config_directory

logger = logging.getLogger(__name__)

# Default configuration paths using platform-specific directories
DEFAULT_CONFIG_DIR = get_config_directory()
DEFAULT_CONFIG_FILE = DEFAULT_CONFIG_DIR / "config.json"
DEFAULT_AUTH_FILE = DEFAULT_CONFIG_DIR / "auth.json"
# Default port for HTTP mode
DEFAULT_PORT = 6276  # 6276 represents MCPM on a T9 keypad (6=M, 2=C, 7=P, 6=M)
# Default share address
DEFAULT_SHARE_ADDRESS = f"share.mcpm.sh:{DEFAULT_PORT}"

NODE_EXECUTABLES = ["npx", "bunx", "pnpm dlx", "yarn dlx"]


def read_json(path: Path) -> Dict[str, Any]:
    """Read one of mcpm's JSON files, which all hold an object; a blank file counts as empty"""
    with open(path, "r", encoding="utf-8-sig") as f:
        text = f.read()
    data = json.loads(text) if text.strip() else {}
    if not isinstance(data, dict):
        raise ValueError("not a JSON object")
    return data


def unreadable_message(path: Path, error: Exception) -> str:
    return f"Cannot read {path}, leaving it unchanged: {error}"


def exit_if_unreadable(load_error: Optional[str]) -> None:
    """Stop the command rather than write over a file that could not be read"""
    if load_error:
        print_error(escape(load_error))
        sys.exit(1)


class ConfigManager:
    """Manages MCP basic configuration

    Note: This class only manages basic system configuration.
    Client-specific configurations are managed by ClientConfigManager.
    """

    # Why the last load could not read each file, or None
    load_error: Optional[str] = None
    auth_load_error: Optional[str] = None

    def __init__(self, config_path: Path | str = DEFAULT_CONFIG_FILE, auth_path: Path | str = DEFAULT_AUTH_FILE):
        # Normalize paths to Path objects for consistent handling
        self.config_path = Path(config_path)
        self.auth_path = Path(auth_path)
        self.config_dir = self.config_path.parent
        self._config = {}
        self._auth_config = {}
        self._ensure_dirs()
        self._load_config()
        self._load_auth_config()

    def _ensure_dirs(self) -> None:
        """Ensure all configuration directories exist"""
        self.config_dir.mkdir(parents=True, exist_ok=True)

    def _load_config(self) -> None:
        """Load configuration from file or create default"""
        if self.config_path.exists():
            try:
                self._config = read_json(self.config_path)
            except (OSError, ValueError) as e:
                self.load_error = unreadable_message(self.config_path, e)
                logger.error(self.load_error)
                self._config = self._default_config()
        else:
            self._config = self._default_config()
            self._save_config()

    def _load_auth_config(self) -> None:
        """Load auth configuration from file or create default"""
        if self.auth_path.exists():
            try:
                self._auth_config = read_json(self.auth_path)
            except (OSError, ValueError) as e:
                self.auth_load_error = unreadable_message(self.auth_path, e)
                logger.error(self.auth_load_error)
                self._auth_config = {}
        else:
            self._auth_config = {}
            self._save_auth_config()

    def _default_config(self) -> Dict[str, Any]:
        """Create default configuration"""
        # Return empty config - don't set any defaults
        return {}

    def _save_config(self) -> None:
        """Save current configuration to file"""
        exit_if_unreadable(self.load_error)
        try:
            with open(self.config_path, "w", encoding="utf-8") as f:
                json.dump(self._config, f, indent=2)
        except OSError as e:
            logger.error(f"Error saving config file: {self.config_path} - {e}")

    def _save_auth_config(self) -> None:
        """Save current auth configuration to file"""
        exit_if_unreadable(self.auth_load_error)
        try:
            with open(self.auth_path, "w", encoding="utf-8") as f:
                json.dump(self._auth_config, f, indent=2)
        except OSError as e:
            logger.error(f"Error saving auth file: {self.auth_path} - {e}")

    def get_config(self) -> Dict[str, Any]:
        """Get the complete configuration"""
        return self._config

    def exit_if_unreadable(self) -> None:
        """Stop a command before it looks a setting up in a file that could not be read"""
        exit_if_unreadable(self.load_error)

    def get_auth_config(self) -> Dict[str, Any]:
        """Get the auth configuration"""
        return self._auth_config

    def set_config(self, key: str, value: Any) -> bool:
        """Set a configuration value and persist to file

        Args:
            key: Configuration key to set
            value: Value to set for the key (must be JSON serializable)

        Returns:
            bool: Success or failure
        """
        try:
            if value is None and key in self._config:
                # Remove the key if value is None
                del self._config[key]
            else:
                # Set the key to the provided value
                self._config[key] = value

            # Save the updated configuration
            self._save_config()
            return True
        except Exception as e:
            logger.error(f"Error setting configuration {key}: {str(e)}")
            return False

    def save_auth_config(self, api_key: str) -> bool:
        """Save the auth configuration"""
        self._auth_config["api_key"] = api_key
        self._save_auth_config()
        return True
