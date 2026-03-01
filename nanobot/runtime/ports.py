"""Port isolation rules for local runtimes."""

from __future__ import annotations

from pathlib import Path

DEFAULT_GATEWAY_STATUS_PORT = 18790
ISOLATED_GATEWAY_STATUS_PORT = 28790

DEFAULT_WHATSAPP_BRIDGE_URL = "ws://localhost:3001"
ISOLATED_WHATSAPP_BRIDGE_URL = "ws://localhost:13001"


def _is_b_nanobot_core_repo(repo_root: Path) -> bool:
    return repo_root.name == "b-nanobot"


def resolve_gateway_status_port(
    *,
    repo_root: Path,
    cli_port: int | None,
    config_port: int,
) -> tuple[int, bool]:
    """
    Resolve status server port with optional b-nanobot isolation.

    Returns:
        (port, isolated)
    """
    if cli_port is not None:
        return cli_port, False

    if _is_b_nanobot_core_repo(repo_root) and config_port == DEFAULT_GATEWAY_STATUS_PORT:
        return ISOLATED_GATEWAY_STATUS_PORT, True

    return config_port, False


def resolve_whatsapp_bridge_url(*, repo_root: Path, configured_url: str) -> tuple[str, bool]:
    """
    Resolve WhatsApp bridge URL with optional b-nanobot isolation.

    Returns:
        (bridge_url, isolated)
    """
    if _is_b_nanobot_core_repo(repo_root) and configured_url.strip() == DEFAULT_WHATSAPP_BRIDGE_URL:
        return ISOLATED_WHATSAPP_BRIDGE_URL, True

    return configured_url, False
