"""Minimal HTTP status server for gateway runtime."""

from __future__ import annotations

import asyncio
import json
from typing import Any, Callable

from loguru import logger


class GatewayStatusServer:
    """Expose lightweight /health and /status endpoints."""

    def __init__(
        self,
        host: str,
        port: int,
        get_status: Callable[[], dict[str, Any]],
        auth_token: str = "",
    ):
        self.host = host
        self.port = port
        self.get_status = get_status
        self.auth_token = auth_token.strip()
        self._server: asyncio.base_events.Server | None = None

    async def start(self) -> bool:
        """Start listening. Returns False if bind fails."""
        try:
            self._server = await asyncio.start_server(
                self._handle_client,
                host=self.host,
                port=self.port,
            )
            return True
        except OSError as exc:
            logger.warning(f"Status server bind failed on {self.host}:{self.port}: {exc}")
            self._server = None
            return False

    async def stop(self) -> None:
        """Stop the listener."""
        if self._server is None:
            return
        self._server.close()
        await self._server.wait_closed()
        self._server = None

    async def _handle_client(
        self,
        reader: asyncio.StreamReader,
        writer: asyncio.StreamWriter,
    ) -> None:
        """Very small HTTP parser for health/status."""
        try:
            raw = await asyncio.wait_for(reader.read(2048), timeout=2)
        except asyncio.TimeoutError:
            writer.close()
            await writer.wait_closed()
            return

        request_text = raw.decode("utf-8", errors="ignore")
        lines = request_text.split("\r\n")
        request_line = lines[0] if lines else ""
        parts = request_line.split(" ")
        method = parts[0] if len(parts) > 0 else ""
        path = parts[1] if len(parts) > 1 else ""
        headers: dict[str, str] = {}
        for line in lines[1:]:
            if not line:
                break
            if ":" not in line:
                continue
            key, value = line.split(":", 1)
            headers[key.strip().lower()] = value.strip()

        if method != "GET":
            await self._write_json(writer, 405, {"error": "method_not_allowed"})
            return

        if self.auth_token:
            provided = headers.get("x-status-token", "")
            if provided != self.auth_token:
                await self._write_json(writer, 401, {"error": "unauthorized"})
                return

        if path == "/health":
            await self._write_json(writer, 200, {"ok": True, "service": "nanobot-gateway"})
            return

        if path == "/status":
            await self._write_json(writer, 200, self.get_status())
            return

        await self._write_json(writer, 404, {"error": "not_found"})

    async def _write_json(
        self,
        writer: asyncio.StreamWriter,
        status: int,
        payload: dict[str, Any],
    ) -> None:
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        reason = {
            200: "OK",
            401: "Unauthorized",
            404: "Not Found",
            405: "Method Not Allowed",
        }.get(status, "OK")
        headers = [
            f"HTTP/1.1 {status} {reason}",
            "Content-Type: application/json; charset=utf-8",
            f"Content-Length: {len(body)}",
            "Connection: close",
            "",
            "",
        ]
        writer.write("\r\n".join(headers).encode("utf-8") + body)
        await writer.drain()
        writer.close()
        await writer.wait_closed()
