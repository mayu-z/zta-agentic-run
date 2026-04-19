"""
Plugin base class — extensible integration point.
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from typing import Any


class BasePlugin(ABC):
    """
    Abstract base for plugins (ticketing, notification providers, etc.).
    Plugins are registered in the plugin registry and invoked by services.
    """

    plugin_id: str = ""
    plugin_name: str = ""
    version: str = "1.0.0"

    @abstractmethod
    async def initialize(self, config: dict[str, Any]) -> None:
        """Initialize the plugin with the given configuration."""
        raise NotImplementedError

    @abstractmethod
    async def execute(self, action: str, payload: dict[str, Any]) -> dict[str, Any]:
        """Execute a plugin action with the given payload."""
        raise NotImplementedError

    @abstractmethod
    async def health_check(self) -> bool:
        """Check whether the plugin is healthy and reachable."""
        raise NotImplementedError

    async def teardown(self) -> None:
        """Clean up resources on shutdown."""
        pass
