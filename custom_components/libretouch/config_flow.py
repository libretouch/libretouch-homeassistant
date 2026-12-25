"""Adds a speaker: its address, then a confirmation at the speaker."""

from __future__ import annotations

import asyncio
from collections.abc import Mapping
from contextlib import suppress
from typing import Any

from homeassistant.config_entries import (
    SOURCE_REAUTH,
    ConfigEntryState,
    ConfigFlow,
    ConfigFlowResult,
)
from homeassistant.const import CONF_HOST, CONF_PORT, CONF_TOKEN
from homeassistant.core import callback
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.service_info.zeroconf import ZeroconfServiceInfo
from homeassistant.util.ssl import client_context_no_verify
import probatio

from .api import (
    DEFAULT_PORT,
    ConnectionFailed,
    Speaker,
    SpeakerError,
    fetch_fingerprint,
    parse_address,
)
from .const import CLIENT_NAME, CONF_CLIENT_ID, CONF_FINGERPRINT, DOMAIN, LOGGER

POLL_INTERVAL = 1
# Longer than the speaker waits, in case it stops answering.
ENROLLMENT_TIMEOUT = 90


class LibretouchConfigFlow(ConfigFlow, domain=DOMAIN):
    """Adds a speaker, or renews the access to one."""

    VERSION = 1

    def __init__(self) -> None:
        """Start without a speaker."""
        self._address: dict[str, Any] = {}
        self._speaker: Speaker | None = None
        self._name = ""
        self._enrollment: dict[str, Any] | None = None
        self._waiting: asyncio.Task[dict[str, Any]] | None = None

    async def _find(self, host: str, port: int) -> Speaker:
        """Meet the speaker at an address for the first time."""
        fingerprint = await fetch_fingerprint(host, port, client_context_no_verify())
        speaker = Speaker(async_get_clientsession(self.hass), host, port, fingerprint)
        self._name = speaker.display_name(await speaker.device())
        self._address = {
            CONF_HOST: host,
            CONF_PORT: port,
            CONF_FINGERPRINT: fingerprint,
        }
        return speaker

    async def _address_step(
        self, user_input: dict[str, Any] | None
    ) -> tuple[Speaker | None, dict[str, str]]:
        if user_input is None:
            return None, {}
        try:
            host, port = parse_address(user_input[CONF_HOST])
        except ValueError:
            return None, {CONF_HOST: "invalid_host"}
        try:
            return await self._find(host, port), {}
        except (ConnectionFailed, SpeakerError) as error:
            LOGGER.debug("No speaker at the address: %s", error)
            return None, {"base": "cannot_connect"}

    def _address_form(
        self, step_id: str, host: str, errors: dict[str, str]
    ) -> ConfigFlowResult:
        return self.async_show_form(
            step_id=step_id,
            data_schema=probatio.Schema(
                {probatio.Required(CONF_HOST, default=host): str}
            ),
            errors=errors,
        )

    async def async_step_user(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Ask for the address."""
        self._speaker, errors = await self._address_step(user_input)
        if self._speaker is None:
            host = user_input[CONF_HOST] if user_input else ""
            return self._address_form("user", host, errors)
        await self.async_set_unique_id(self._speaker.fingerprint)
        self._abort_if_unique_id_configured(updates=self._address)
        return await self.async_step_confirm()

    async def async_step_zeroconf(
        self, discovery_info: ZeroconfServiceInfo
    ) -> ConfigFlowResult:
        """Meet a speaker that has announced itself."""
        host, port = discovery_info.host, discovery_info.port or DEFAULT_PORT
        for entry in self._async_current_entries():
            # Speakers repeat their announcements. Do not even connect to one
            # that is where we know it to be.
            if (
                entry.data.get(CONF_HOST) == host
                and entry.data.get(CONF_PORT) == port
                and entry.state is ConfigEntryState.LOADED
            ):
                return self.async_abort(reason="already_configured")
        try:
            self._speaker = await self._find(host, port)
        except (ConnectionFailed, SpeakerError) as error:
            LOGGER.debug("The announced speaker does not answer: %s", error)
            return self.async_abort(reason="cannot_connect")
        known = await self.async_set_unique_id(self._speaker.fingerprint)
        if (
            known is not None
            and known.state is ConfigEntryState.LOADED
            and known.runtime_data.last_update_success
        ):
            # It has several addresses, and the one in use works.
            return self.async_abort(reason="already_configured")
        self._abort_if_unique_id_configured(updates=self._address)
        self.context["title_placeholders"] = {"name": self._name}
        return await self.async_step_confirm()

    async def async_step_reconfigure(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Ask for the new address of a speaker that has moved."""
        entry = self._get_reconfigure_entry()
        speaker, errors = await self._address_step(user_input)
        if speaker is None:
            host = user_input[CONF_HOST] if user_input else entry.data[CONF_HOST]
            return self._address_form("reconfigure", host, errors)
        await self.async_set_unique_id(speaker.fingerprint)
        self._abort_if_unique_id_mismatch(reason="wrong_speaker")
        return self.async_update_reload_and_abort(entry, data_updates=self._address)

    async def async_step_reauth(
        self, entry_data: Mapping[str, Any]
    ) -> ConfigFlowResult:
        """Renew the access, which the speaker does not accept any more."""
        self._speaker = Speaker(
            async_get_clientsession(self.hass),
            entry_data[CONF_HOST],
            entry_data[CONF_PORT],
            entry_data[CONF_FINGERPRINT],
        )
        self._name = self._get_reauth_entry().title
        return await self.async_step_confirm()

    async def async_step_confirm(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Explain what comes next: there is only a minute to do it."""
        errors: dict[str, str] = {}
        if user_input is not None:
            assert self._speaker is not None
            try:
                self._enrollment = await self._speaker.enroll(CLIENT_NAME)
            except SpeakerError as error:
                LOGGER.debug("Cannot enroll: %s", error)
                errors["base"] = "busy" if error.code == "busy" else "refused"
            except ConnectionFailed as error:
                LOGGER.debug("Cannot enroll: %s", error)
                errors["base"] = "cannot_connect"
            else:
                return await self.async_step_enroll()
        return self._confirm_form(errors)

    def _confirm_form(self, errors: dict[str, str]) -> ConfigFlowResult:
        return self.async_show_form(
            step_id="confirm",
            data_schema=probatio.Schema({}),
            errors=errors,
            description_placeholders={"name": self._name},
        )

    async def _wait(self, speaker: Speaker, enrollment_id: str) -> dict[str, Any]:
        """Wait for the answer of the person at the speaker."""
        async with asyncio.timeout(ENROLLMENT_TIMEOUT):
            while True:
                await asyncio.sleep(POLL_INTERVAL)
                try:
                    answer = await speaker.enrollment(enrollment_id)
                except ConnectionFailed:
                    continue
                if answer["state"] != "pending":
                    return answer

    async def async_step_enroll(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Show the code until the person at the speaker has answered."""
        assert self._speaker is not None
        assert self._enrollment is not None
        if self._waiting is None:
            self._waiting = self.hass.async_create_task(
                self._wait(self._speaker, self._enrollment["id"])
            )
        if not self._waiting.done():
            return self.async_show_progress(
                step_id="enroll",
                progress_action="enroll",
                description_placeholders={
                    "name": self._name,
                    "code": self._enrollment["code"],
                },
                progress_task=self._waiting,
            )
        return self.async_show_progress_done(next_step_id="answered")

    async def async_step_answered(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Keep the token, or offer another try."""
        assert self._waiting is not None
        waiting, self._waiting, self._enrollment = self._waiting, None, None
        try:
            answer = waiting.result()
        except TimeoutError, SpeakerError:
            answer = {"state": "expired"}
        if answer["state"] != "confirmed" or "token" not in answer:
            rejected = answer["state"] == "rejected"
            return self._confirm_form({"base": "rejected" if rejected else "expired"})
        access = {
            CONF_TOKEN: answer["token"],
            CONF_CLIENT_ID: answer["client_id"],
        }
        if self.source == SOURCE_REAUTH:
            return self.async_update_reload_and_abort(
                self._get_reauth_entry(), data_updates=access
            )
        return self.async_create_entry(
            title=self._name, data={**self._address, **access}
        )

    @callback
    def async_remove(self) -> None:
        """Withdraw the question if the dialog was closed before an answer."""
        if self._waiting is None or self._speaker is None or self._enrollment is None:
            return
        self._waiting.cancel()
        speaker, enrollment_id = self._speaker, self._enrollment["id"]

        async def cancel() -> None:
            with suppress(ConnectionFailed, SpeakerError):
                await speaker.cancel_enrollment(enrollment_id)

        self.hass.async_create_task(cancel())
