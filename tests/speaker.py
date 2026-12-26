"""A speaker that answers as docs/openapi.yaml in libretouch-ctrl says."""

from __future__ import annotations

import asyncio
import copy
import datetime
import hashlib
import json
import ssl
from typing import Any

from aiohttp import web
from aiohttp.test_utils import TestServer
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509.oid import NameOID

RESOURCES: dict[str, Any] = {
    "device": {
        "name": "Kitchen",
        "product": "SoundTouch 20",
        "variant": "spotty",
        "version": "1.0",
        "has_display": True,
        "api_version": 1,
    },
    "power": {"mode": "active", "standby_after_s": 900},
    "night": {
        "enabled": False,
        "start": "22:00",
        "end": "07:00",
        "fade_min": 10,
        "brightness": 50,
        "volume": 70,
        "time_zone": None,
    },
    "playback": {
        "status": "playing",
        "source": "radio",
        "track": {
            "id": "rb:1",
            "title": "Station",
            "artist": None,
            "album": None,
            "artwork_url": None,
            "duration_ms": None,
            "live": True,
        },
        "position_ms": None,
    },
    "volume": {"level": 32, "muted": False},
    "sound": {"bass": -3},
    "sources": [
        {
            "id": "radio",
            "name": "Radio",
            "artwork_url": "/api/v1/artwork/source-radio",
            "active": True,
            "connected": True,
            "browsable": True,
            "searchable": True,
            "editable": True,
            "can_next": False,
            "can_previous": False,
        },
        {
            "id": "bluetooth/a b",
            "name": "Phone",
            "active": False,
            "connected": False,
            "browsable": False,
            "searchable": False,
            "editable": False,
            "can_next": True,
            "can_previous": True,
        },
        {
            "id": "bluetooth/c",
            "name": "Phone",
            "active": False,
            "connected": False,
            "browsable": False,
            "searchable": False,
            "editable": False,
            "can_next": True,
            "can_previous": True,
        },
    ],
    "presets": [
        {
            "slot": 1,
            "source_id": "radio",
            "item_id": "rb:1",
            "title": "Station",
            "subtitle": None,
            "artwork_url": "/api/v1/artwork/amF6eg",
            "availability": "available",
        },
        *(
            {
                "slot": slot,
                "source_id": None,
                "item_id": None,
                "title": None,
                "subtitle": None,
                "availability": "empty",
            }
            for slot in range(2, 7)
        ),
    ],
    "bluetooth": {"pairing": False},
    "wifi": {"state": "disconnected", "ssid": None, "address": None, "country": None},
}

ITEMS = [
    {
        "id": None,
        "title": "My stations",
        "subtitle": None,
        "artwork_url": None,
        "container_path": "/my",
        "url": None,
        "writable": True,
    },
    {
        "id": "rb:2&x=1",
        "title": "Jazz",
        "subtitle": "MP3",
        "artwork_url": "/api/v1/artwork/amF6eg",
        "container_path": None,
        "url": None,
        "writable": False,
    },
]


def _identity() -> tuple[bytes, bytes, str]:
    key = ec.generate_private_key(ec.SECP256R1())
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "speaker")])
    now = datetime.datetime.now(datetime.UTC)
    certificate = (
        x509.CertificateBuilder()
        .subject_name(name)
        .issuer_name(name)
        .public_key(key.public_key())
        .serial_number(1)
        .not_valid_before(now - datetime.timedelta(days=1))
        .not_valid_after(now + datetime.timedelta(days=1))
        .sign(key, hashes.SHA256())
    )
    der = certificate.public_bytes(serialization.Encoding.DER)
    return (
        certificate.public_bytes(serialization.Encoding.PEM),
        key.private_bytes(
            serialization.Encoding.PEM,
            serialization.PrivateFormat.PKCS8,
            serialization.NoEncryption(),
        ),
        hashlib.sha256(der).hexdigest(),
    )


class FakeSpeaker:
    """The server, and what the tests want to know about it."""

    def __init__(self, directory: Any) -> None:
        """Create an identity, as a speaker does on its first start."""
        certificate, key, self.fingerprint = _identity()
        (directory / "cert.pem").write_bytes(certificate)
        (directory / "key.pem").write_bytes(key)
        self._context = ssl.create_default_context(ssl.Purpose.CLIENT_AUTH)
        self._context.load_cert_chain(directory / "cert.pem", directory / "key.pem")
        self.resources = copy.deepcopy(RESOURCES)
        self.tokens = {"token-0"}
        self.answer = "pending"
        self.enroll_problem: tuple[int, str] | None = None
        self.fail: dict[str, tuple[int, str]] = {}
        # Every request that changes something.
        self.calls: list[tuple[str, str, Any]] = []
        self.streams: list[asyncio.Queue[tuple[str, Any] | None]] = []
        self._server: TestServer | None = None
        self.port = 0

    async def start(self) -> None:
        """Listen, on the same port as before if there was one."""
        app = web.Application()
        app.router.add_route("*", "/{path:.*}", self._handle)
        self._server = TestServer(app, port=self.port or None, scheme="https")
        await self._server.start_server(ssl=self._context)
        self.port = self._server.port

    async def stop(self) -> None:
        """Go away."""
        if self._server is not None:
            for stream in self.streams:
                stream.put_nowait(None)
            await self._server.close()
            self._server = None

    def push(self, name: str, value: Any = None) -> None:
        """Change a resource and tell the clients; or just send a ping."""
        if name != "ping":
            self.resources[name] = value
        for stream in self.streams:
            stream.put_nowait((name, value if name != "ping" else {}))

    async def _handle(self, request: web.Request) -> web.StreamResponse:
        path = request.raw_path.removeprefix("/api/v1")
        authorized = request.headers.get("Authorization", "")[7:] in self.tokens
        is_open = path.startswith("/enrollments") or (path, request.method) == (
            "/device",
            "GET",
        )
        if not authorized and not is_open:
            return _problem(401, "authentication_required")
        if path == "/events":
            return await self._events(request)
        body = await request.json() if request.can_read_body else None
        if path.startswith("/enrollments"):
            return self._enrollments(request.method, path, body)
        if request.method != "GET":
            self.calls.append((request.method, path, body))
        if path in self.fail:
            return _problem(*self.fail[path])
        if path == "/artwork/amF6eg":
            return web.Response(body=b"jazz", content_type="image/png")
        if path == "/artwork/source-radio":
            return web.Response(body=b"<svg/>", content_type="image/svg+xml")
        if path.startswith("/artwork/"):
            return _problem(502, "upstream_failed")
        name = path.strip("/").partition("?")[0]
        if request.method == "GET":
            if "/items" in name or "/search" in name:
                self.calls.append(("GET", path, None))
                return web.json_response(ITEMS)
            return web.json_response(self.resources[name])
        if request.method in ("PATCH", "PUT"):
            self.push(name, {**self.resources[name], **body})
            return web.json_response(self.resources[name])
        return web.Response(status=202 if name == "bluetooth/pairing" else 204)

    def _enrollments(self, method: str, path: str, body: Any) -> web.Response:
        if method == "POST":
            self.calls.append((method, path, body))
            if self.enroll_problem:
                return _problem(*self.enroll_problem)
            self.answer = "pending"
            return web.json_response(
                {"id": "e1", "code": "012345", "expires_in_s": 60}, status=202
            )
        if method == "DELETE":
            self.calls.append((method, path, body))
            return web.Response(status=204)
        if self.answer == "confirmed":
            self.tokens.add("token-1")
            return web.json_response(
                {
                    "state": "confirmed",
                    "client_id": "c1",
                    "token": "token-1",
                    "certificate_fingerprint": self.fingerprint.upper(),
                }
            )
        return web.json_response({"state": self.answer})

    async def _events(self, request: web.Request) -> web.StreamResponse:
        response = web.StreamResponse(headers={"Content-Type": "text/event-stream"})
        await response.prepare(request)
        queue: asyncio.Queue[tuple[str, Any] | None] = asyncio.Queue()
        for item in self.resources.items():
            queue.put_nowait(item)
        self.streams.append(queue)
        try:
            while (event := await queue.get()) is not None:
                name, value = event
                text = f"event: {name}\ndata: {json.dumps(value)}\n\n".encode()
                # Split anywhere, as a network may.
                await response.write(text[:9])
                await response.write(text[9:])
        except ConnectionResetError:
            pass
        finally:
            self.streams.remove(queue)
        return response


def _problem(status: int, code: str) -> web.Response:
    return web.json_response(
        {"type": code, "title": code, "status": status, "detail": f"because {code}"},
        status=status,
        content_type="application/problem+json",
    )
