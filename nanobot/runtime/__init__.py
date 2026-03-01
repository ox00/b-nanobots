"""Runtime helpers for environment-aware behavior."""

from nanobot.runtime.ports import (
    DEFAULT_GATEWAY_STATUS_PORT,
    DEFAULT_WHATSAPP_BRIDGE_URL,
    ISOLATED_GATEWAY_STATUS_PORT,
    ISOLATED_WHATSAPP_BRIDGE_URL,
    resolve_gateway_status_port,
    resolve_whatsapp_bridge_url,
)

__all__ = [
    "DEFAULT_GATEWAY_STATUS_PORT",
    "DEFAULT_WHATSAPP_BRIDGE_URL",
    "ISOLATED_GATEWAY_STATUS_PORT",
    "ISOLATED_WHATSAPP_BRIDGE_URL",
    "resolve_gateway_status_port",
    "resolve_whatsapp_bridge_url",
]
