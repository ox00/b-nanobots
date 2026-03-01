import asyncio
import json
import unittest

from nanobot.gateway.status_server import GatewayStatusServer


class _FakeWriter:
    def __init__(self) -> None:
        self.buffer = bytearray()
        self.closed = False

    def write(self, data: bytes) -> None:
        self.buffer.extend(data)

    async def drain(self) -> None:
        return None

    def close(self) -> None:
        self.closed = True

    async def wait_closed(self) -> None:
        return None


def _parse_http(raw: bytes) -> tuple[int, dict]:
    text = raw.decode("utf-8", errors="ignore")
    header, body = text.split("\r\n\r\n", 1)
    status_code = int(header.split(" ")[1])
    payload = json.loads(body)
    return status_code, payload


class StatusServerTests(unittest.IsolatedAsyncioTestCase):
    async def _request(self, server: GatewayStatusServer, raw_request: str) -> tuple[int, dict]:
        reader = asyncio.StreamReader()
        reader.feed_data(raw_request.encode("utf-8"))
        reader.feed_eof()
        writer = _FakeWriter()
        await server._handle_client(reader, writer)
        return _parse_http(bytes(writer.buffer))

    async def test_health_without_auth(self) -> None:
        server = GatewayStatusServer(
            host="127.0.0.1",
            port=28790,
            get_status=lambda: {"ok": True, "source": "test"},
            auth_token="",
        )
        code, payload = await self._request(server, "GET /health HTTP/1.1\r\nHost: local\r\n\r\n")
        self.assertEqual(code, 200)
        self.assertTrue(payload["ok"])

    async def test_status_requires_token(self) -> None:
        server = GatewayStatusServer(
            host="127.0.0.1",
            port=28790,
            get_status=lambda: {"ok": True, "source": "test"},
            auth_token="secret-token",
        )
        code, payload = await self._request(server, "GET /status HTTP/1.1\r\nHost: local\r\n\r\n")
        self.assertEqual(code, 401)
        self.assertEqual(payload["error"], "unauthorized")

        auth_request = (
            "GET /status HTTP/1.1\r\nHost: local\r\nX-Status-Token: secret-token\r\n\r\n"
        )
        code2, payload2 = await self._request(server, auth_request)
        self.assertEqual(code2, 200)
        self.assertTrue(payload2["ok"])

    async def test_method_not_allowed(self) -> None:
        server = GatewayStatusServer(
            host="127.0.0.1",
            port=28790,
            get_status=lambda: {"ok": True},
            auth_token="",
        )
        code, payload = await self._request(server, "POST /status HTTP/1.1\r\nHost: local\r\n\r\n")
        self.assertEqual(code, 405)
        self.assertEqual(payload["error"], "method_not_allowed")

