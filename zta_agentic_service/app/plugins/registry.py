"""
Plugin registry — manages plugin registration and lookup.
"""

from __future__ import annotations

from typing import Type

from app.core.logging import get_logger
from app.plugins.base import BasePlugin

logger = get_logger(__name__)

_PLUGIN_REGISTRY: dict[str, BasePlugin] = {}


def register_plugin(plugin: BasePlugin) -> None:
    """Register a plugin instance by its plugin_id."""
    _PLUGIN_REGISTRY[plugin.plugin_id] = plugin
    logger.info(
        "plugin_registered",
        extra={"detail": {"plugin_id": plugin.plugin_id, "plugin_name": plugin.plugin_name}},
    )


def get_plugin(plugin_id: str) -> BasePlugin | None:
    """Retrieve a registered plugin by ID."""
    return _PLUGIN_REGISTRY.get(plugin_id)


def list_plugins() -> list[dict[str, str]]:
    """Return a summary of all registered plugins."""
    return [
        {
            "plugin_id": p.plugin_id,
            "plugin_name": p.plugin_name,
            "version": p.version,
        }
        for p in _PLUGIN_REGISTRY.values()
    ]


async def teardown_all_plugins() -> None:
    """Tear down all registered plugins on shutdown."""
    for plugin in _PLUGIN_REGISTRY.values():
        try:
            await plugin.teardown()
        except Exception as exc:
            logger.error(
                "plugin_teardown_error",
                extra={"detail": {"plugin_id": plugin.plugin_id, "error": str(exc)}},
            )
    _PLUGIN_REGISTRY.clear()
    logger.info("all_plugins_torn_down")
