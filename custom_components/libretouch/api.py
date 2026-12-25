"""Client of the REST API that a libretouch speaker serves.

The contract is docs/openapi.yaml in the libretouch-ctrl repository. Nothing in
here depends on Home Assistant.

A speaker has a certificate it signed itself. It is recognised by the SHA-256
fingerprint of that certificate, which is read once when the speaker is added
and required of every connection from then on.
"""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
import hashlib
import json
import re
import ssl
from typing import Any
from urllib.parse import quote

import aiohttp
from yarl import URL

DEFAULT_PORT = 443
# The speaker sends something at least every 15 seconds.
STREAM_SILENCE = 40
REQUEST_TIMEOUT = 10
# Activating a remembered Bluetooth device connects to it first.
ACTIVATE_TIMEOUT = 45
# The speaker loads it from elsewhere first, a few at a time.
PICTURE_TIMEOUT = 30
# An event is a few kB; this only bounds what a broken server can make us keep.
MAX_EVENT_BYTES = 1024 * 1024
MAX_PICTURE_BYTES = 8 * 1024 * 1024
# Where the speaker serves covers and logos.
PICTURE = re.compile(r"/api/v1(/artwork/[\w-]+)", re.ASCII)


class SpeakerError(Exception):
    """The speaker refused a request."""

    def __init__(self, status: int, code: str, detail: str | None = None) -> None:
        """Keep the parts of the problem the speaker reported."""
        super().__init__(detail or code)
        self.status = status
        self.code = code


class AuthenticationError(SpeakerError):
    """The speaker does not know our token (any more)."""


class ConnectionFailed(Exception):
    """The speaker cannot be reached, or does not answer sensibly."""


class WrongSpeaker(ConnectionFailed):
    """Something else than the speaker we know answers at its address."""


def parse_address(text: str) -> tuple[str, int]:
    """Split what a user entered: a name or address, a port, or a whole URL."""
    text = text.strip()
    if "://" not in text:
        # An IPv6 address without brackets.
        if text.count(":") > 1 and not text.startswith("["):
            text = f"[{text}]"
        text = f"https://{text}"
    url = URL(text)
    if url.scheme != "https" or not url.host:
        raise ValueError("not an address")
    return url.host, url.port or DEFAULT_PORT


async def fetch_fingerprint(host: str, port: int, context: ssl.SSLContext) -> str:
    """Read the fingerprint of the certificate used at an address."""
    writer = None
    try:
        async with asyncio.timeout(REQUEST_TIMEOUT):
            _, writer = await asyncio.open_connection(host, port, ssl=context)
        certificate = writer.get_extra_info("ssl_object").getpeercert(binary_form=True)
    except (OSError, TimeoutError, ValueError) as error:
        raise ConnectionFailed(str(error) or type(error).__name__) from error
    finally:
        if writer is not None:
            writer.close()
    return hashlib.sha256(certificate).hexdigest()


class Speaker:
    """A libretouch speaker."""

    def __init__(
        self,
        session: aiohttp.ClientSession,
        host: str,
        port: int,
        fingerprint: str,
        token: str | None = None,
    ) -> None:
        """Prepare for requests; nothing is sent yet."""
        self._session = session
        self._ssl = aiohttp.Fingerprint(bytes.fromhex(fingerprint))
        self._token = token
        self.fingerprint = fingerprint
        self.url = URL.build(
            scheme="https", host=host, port=None if port == DEFAULT_PORT else port
        )

    def _request(
        self, method: str, path: str, **kwargs: Any
    ) -> aiohttp.client._RequestContextManager:
        headers = {"Accept": "application/json"}
        if self._token is not None:
            headers["Authorization"] = f"Bearer {self._token}"
        return self._session.request(
            method,
            # The ids in a path are quoted already.
            URL(f"{self.url.origin()}/api/v1{path}", encoded=True),
            headers=headers,
            ssl=self._ssl,
            allow_redirects=False,
            **kwargs,
        )

    async def request(
        self, method: str, path: str, body: Any = None, timeout: int = REQUEST_TIMEOUT
    ) -> Any:
        """Send a request and return the decoded answer, if it has one."""
        try:
            async with self._request(
                method,
                path,
                json=body,
                timeout=aiohttp.ClientTimeout(total=timeout),
            ) as response:
                await _raise_for_problem(response)
                text = await response.text()
                return json.loads(text) if text else None
        except aiohttp.ServerFingerprintMismatch as error:
            raise WrongSpeaker("another certificate than expected") from error
        except (aiohttp.ClientError, TimeoutError, ValueError) as error:
            raise ConnectionFailed(str(error) or type(error).__name__) from error

    async def picture(self, path: str) -> tuple[bytes, str]:
        """Load a cover or logo by its `artwork_url`, and tell its type."""
        if (match := PICTURE.fullmatch(path)) is None:
            raise ValueError("not a picture of the speaker")
        try:
            async with self._request(
                "GET", match[1], timeout=aiohttp.ClientTimeout(total=PICTURE_TIMEOUT)
            ) as response:
                await _raise_for_problem(response)
                data = bytearray()
                async for chunk in response.content.iter_any():
                    data += chunk
                    if len(data) > MAX_PICTURE_BYTES:
                        raise ConnectionFailed("picture too large")
                return bytes(data), response.content_type
        except aiohttp.ServerFingerprintMismatch as error:
            raise WrongSpeaker("another certificate than expected") from error
        except (aiohttp.ClientError, TimeoutError) as error:
            raise ConnectionFailed(str(error) or type(error).__name__) from error

    async def events(self) -> AsyncIterator[tuple[str, Any]]:
        """Follow the speaker: every resource once, then each one that changes.

        Ends when the speaker closes the stream, and fails when it is silent
        for longer than it ever should be.
        """
        try:
            async with self._request(
                "GET",
                "/events",
                timeout=aiohttp.ClientTimeout(
                    total=None, connect=REQUEST_TIMEOUT, sock_read=STREAM_SILENCE
                ),
            ) as response:
                await _raise_for_problem(response)
                buffer = b""
                async for chunk in response.content.iter_any():
                    buffer += chunk
                    *complete, buffer = buffer.split(b"\n\n")
                    if len(buffer) > MAX_EVENT_BYTES:
                        raise ConnectionFailed("event too large")
                    for block in complete:
                        if (event := _parse_event(block.decode())) is not None:
                            yield event
        except aiohttp.ServerFingerprintMismatch as error:
            raise WrongSpeaker("another certificate than expected") from error
        except (aiohttp.ClientError, TimeoutError, ValueError) as error:
            raise ConnectionFailed(str(error) or type(error).__name__) from error

    async def device(self) -> dict[str, Any]:
        """Describe the speaker; works without a token."""
        device = await self.request("GET", "/device")
        if not isinstance(device, dict) or not {"name", "api_version"} <= device.keys():
            raise ConnectionFailed("not a libretouch speaker")
        return device

    @staticmethod
    def display_name(device: dict[str, Any]) -> str:
        """Name a speaker, which has no name of its own until it is given one."""
        return device["name"] or device.get("product") or "libretouch"

    async def enroll(self, name: str) -> dict[str, Any]:
        """Ask for a token; a person confirms at the speaker."""
        return await self.request("POST", "/enrollments", {"name": name, "kind": "app"})

    async def enrollment(self, enrollment_id: str) -> dict[str, Any]:
        """Look whether the person has answered. Gives the token only once."""
        return await self.request("GET", f"/enrollments/{_quote(enrollment_id)}")

    async def cancel_enrollment(self, enrollment_id: str) -> None:
        """Take the question off the speaker's display."""
        await self.request("DELETE", f"/enrollments/{_quote(enrollment_id)}")

    async def revoke(self, client_id: str) -> None:
        """Remove a client from the speaker."""
        await self.request("DELETE", f"/clients/{_quote(client_id)}")

    async def set_power(self, active: bool) -> None:
        """Wake the speaker, or put it into standby."""
        await self.request("PUT", "/power", {"mode": "active" if active else "standby"})

    async def change(self, resource: str, **values: Any) -> None:
        """Change some values of a resource."""
        await self.request("PATCH", f"/{resource}", values)

    async def transport(self, action: str) -> None:
        """Play, pause, stop, next or previous."""
        await self.request("POST", f"/playback/{action}")

    async def seek(self, position_ms: int) -> None:
        """Go to a position in the track."""
        await self.request("POST", "/playback/seek", {"position_ms": position_ms})

    async def activate_source(self, source_id: str) -> None:
        """Switch to a source."""
        await self.request(
            "POST", f"/sources/{_quote(source_id)}/activate", timeout=ACTIVATE_TIMEOUT
        )

    async def browse(self, source_id: str, path: str) -> list[dict[str, Any]]:
        """List a container of a source; the top level for an empty path."""
        return await self.request(
            "GET",
            f"/sources/{_quote(source_id)}/items?path={_quote(path)}",
            timeout=ACTIVATE_TIMEOUT,
        )

    async def search(
        self, source_id: str, query: str, limit: int = 50
    ) -> list[dict[str, Any]]:
        """Search a source."""
        return await self.request(
            "GET",
            f"/sources/{_quote(source_id)}/search?q={_quote(query)}&limit={limit}",
            timeout=ACTIVATE_TIMEOUT,
        )

    async def play_item(self, source_id: str, item_id: str) -> None:
        """Play an item of a source."""
        await self.request(
            "POST",
            f"/sources/{_quote(source_id)}/items/play",
            {"item_id": item_id},
            timeout=ACTIVATE_TIMEOUT,
        )

    async def activate_preset(self, slot: int) -> None:
        """Play a preset."""
        await self.request(
            "POST", f"/presets/{slot}/activate", timeout=ACTIVATE_TIMEOUT
        )

    async def open_pairing(self) -> None:
        """Let new Bluetooth devices pair for a minute."""
        await self.request("POST", "/bluetooth/pairing")


def _quote(text: str) -> str:
    return quote(text, safe="")


async def _raise_for_problem(response: aiohttp.ClientResponse) -> None:
    """Turn an RFC 9457 problem into an exception."""
    if response.status < 300:
        return
    code, detail = "error", response.reason
    try:
        problem = await response.json(content_type=None)
        code = problem.get("type", code)
        detail = problem.get("detail") or problem.get("title") or detail
    except ValueError, AttributeError:
        pass
    kind = AuthenticationError if response.status == 401 else SpeakerError
    raise kind(response.status, code, detail)


def _parse_event(block: str) -> tuple[str, Any] | None:
    name, data = "", []
    for line in block.splitlines():
        field, _, value = line.partition(":")
        value = value.removeprefix(" ")
        if field == "event":
            name = value
        elif field == "data":
            data.append(value)
    return (name, json.loads("\n".join(data))) if name and data else None
