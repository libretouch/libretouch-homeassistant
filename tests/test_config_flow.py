"""Adding a speaker."""

from ipaddress import ip_address

from homeassistant.config_entries import (
    SOURCE_IGNORE,
    SOURCE_USER,
    SOURCE_ZEROCONF,
    ConfigEntryState,
)
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.helpers.service_info.zeroconf import ZeroconfServiceInfo
import pytest

from custom_components.libretouch.api import parse_address
from custom_components.libretouch.const import DOMAIN

from .speaker import FakeSpeaker


async def _to_confirm(hass: HomeAssistant, speaker: FakeSpeaker):
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": SOURCE_USER}
    )
    assert result["type"] is FlowResultType.FORM
    return await hass.config_entries.flow.async_configure(
        result["flow_id"], {"host": f"127.0.0.1:{speaker.port}"}
    )


async def _answer(hass, speaker, until, flow_id, answer):
    """Press a key at the speaker, and see what the dialog shows next."""
    speaker.answer = answer

    def step():
        flows = hass.config_entries.flow.async_progress()
        return next((f["step_id"] for f in flows if f["flow_id"] == flow_id), None)

    await until(lambda: step() != "enroll")
    # The frontend asks for the next step by itself.
    return await hass.config_entries.flow.async_configure(flow_id)


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("libretouch.local", ("libretouch.local", 443)),
        (" 10.0.0.2 ", ("10.0.0.2", 443)),
        ("10.0.0.2:8443", ("10.0.0.2", 8443)),
        ("https://speaker/playing", ("speaker", 443)),
        ("fe80::1", ("fe80::1", 443)),
        ("[fe80::1]:8443", ("fe80::1", 8443)),
    ],
)
def test_addresses(text: str, expected: tuple[str, int]) -> None:
    """Whatever a user may enter."""
    assert parse_address(text) == expected


@pytest.mark.parametrize("text", ["", "http://speaker", "speaker:port", "https://"])
def test_no_addresses(text: str) -> None:
    """What cannot be used."""
    with pytest.raises(ValueError):
        parse_address(text)


async def test_add(hass: HomeAssistant, speaker: FakeSpeaker, until) -> None:
    """The usual way."""
    result = await _to_confirm(hass, speaker)
    assert result["step_id"] == "confirm"
    assert result["description_placeholders"] == {"name": "Kitchen"}
    # Nothing is asked at the speaker until the user is ready.
    assert speaker.calls == []

    result = await hass.config_entries.flow.async_configure(result["flow_id"], {})
    assert result["type"] is FlowResultType.SHOW_PROGRESS
    assert result["description_placeholders"]["code"] == "012345"
    assert speaker.calls == [
        ("POST", "/enrollments", {"name": "Home Assistant", "kind": "app"})
    ]

    await _answer(hass, speaker, until, result["flow_id"], "confirmed")
    (entry,) = hass.config_entries.async_entries(DOMAIN)
    assert entry.title == "Kitchen"
    assert entry.unique_id == speaker.fingerprint
    assert entry.data == {
        "host": "127.0.0.1",
        "port": speaker.port,
        "fingerprint": speaker.fingerprint,
        "token": "token-1",
        "client_id": "c1",
    }
    # Closing the finished dialog withdraws nothing.
    assert not [call for call in speaker.calls if call[0] == "DELETE"]


@pytest.mark.parametrize("answer", ["rejected", "expired"])
async def test_no_permission(hass, speaker, until, answer) -> None:
    """The person refuses or is too slow, and can try again."""
    result = await _to_confirm(hass, speaker)
    flow_id = result["flow_id"]
    await hass.config_entries.flow.async_configure(flow_id, {})
    result = await _answer(hass, speaker, until, flow_id, answer)
    assert result["step_id"] == "confirm"
    assert result["errors"] == {"base": answer}

    result = await hass.config_entries.flow.async_configure(flow_id, {})
    assert result["type"] is FlowResultType.SHOW_PROGRESS
    await _answer(hass, speaker, until, flow_id, "confirmed")
    assert hass.config_entries.async_entries(DOMAIN)


async def test_closed_dialog(hass, speaker, until) -> None:
    """Closing the dialog takes the question off the display."""
    result = await _to_confirm(hass, speaker)
    await hass.config_entries.flow.async_configure(result["flow_id"], {})
    hass.config_entries.flow.async_abort(result["flow_id"])
    await until(lambda: ("DELETE", "/enrollments/e1", None) in speaker.calls)


@pytest.mark.parametrize(
    ("problem", "error"),
    [((409, "busy"), "busy"), ((429, "too_many_requests"), "refused")],
)
async def test_cannot_ask(hass, speaker, problem, error) -> None:
    """The speaker does not take the request."""
    result = await _to_confirm(hass, speaker)
    speaker.enroll_problem = problem
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {})
    assert result["errors"] == {"base": error}


async def test_no_speaker(hass, speaker) -> None:
    """Nobody, or something else, is at the address."""
    result = await _to_confirm(hass, speaker)
    hass.config_entries.flow.async_abort(result["flow_id"])
    speaker.resources["device"] = {"hello": "world"}
    result = await _to_confirm(hass, speaker)
    assert result["errors"] == {"base": "cannot_connect"}
    await speaker.stop()
    result = await _to_confirm(hass, speaker)
    assert result["errors"] == {"base": "cannot_connect"}
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {"host": "http://x"}
    )
    assert result["errors"] == {"host": "invalid_host"}


async def test_known_speaker_moved(hass, speaker, entry) -> None:
    """Adding a speaker again only updates its address."""
    hass.config_entries.async_update_entry(entry, data={**entry.data, "port": 1})
    result = await _to_confirm(hass, speaker)
    assert result["reason"] == "already_configured"
    assert entry.data["port"] == speaker.port
    await hass.async_block_till_done()


async def test_reconfigure(hass, speaker, entry, tmp_path_factory) -> None:
    """A new address is taken only if the same speaker is there."""
    other = FakeSpeaker(tmp_path_factory.mktemp("other"))
    await other.start()
    try:
        for target, reason in (
            (other, "wrong_speaker"),
            (speaker, "reconfigure_successful"),
        ):
            result = await entry.start_reconfigure_flow(hass)
            result = await hass.config_entries.flow.async_configure(
                result["flow_id"], {"host": f"127.0.0.1:{target.port}"}
            )
            assert result["reason"] == reason
            assert entry.data["port"] == speaker.port
        await hass.async_block_till_done()
    finally:
        await other.stop()


async def test_reauth(hass, speaker, connected, until) -> None:
    """The access was revoked at the speaker while connected."""
    speaker.tokens.clear()
    speaker.streams[0].put_nowait(None)
    await until(lambda: bool(hass.config_entries.flow.async_progress()))
    (flow,) = hass.config_entries.flow.async_progress()
    assert flow["step_id"] == "confirm"
    await hass.config_entries.flow.async_configure(flow["flow_id"], {})
    await _answer(hass, speaker, until, flow["flow_id"], "confirmed")
    await until(lambda: connected.data["token"] == "token-1")
    await until(lambda: hass.states.get("media_player.kitchen").state == "playing")


async def _announce(hass: HomeAssistant, speaker: FakeSpeaker):
    """Let Home Assistant hear a speaker's announcement."""
    address = ip_address("127.0.0.1")
    return await hass.config_entries.flow.async_init(
        DOMAIN,
        context={"source": SOURCE_ZEROCONF},
        data=ZeroconfServiceInfo(
            ip_address=address,
            ip_addresses=[address],
            port=speaker.port,
            hostname="libretouch-net.local.",
            type="_libretouch._tcp.local.",
            name="libretouch-net._libretouch._tcp.local.",
            properties={},
        ),
    )


async def test_discover_several(hass, speaker, until, tmp_path_factory) -> None:
    """Speakers are offered by name, and each is added on its own."""
    other = FakeSpeaker(tmp_path_factory.mktemp("other"))
    other.resources["device"]["name"] = "Bedroom"
    await other.start()
    try:
        flows = [(await _announce(hass, s), s) for s in (speaker, other)]
        assert [
            f["context"]["title_placeholders"]["name"]
            for f in hass.config_entries.flow.async_progress()
        ] == ["Kitchen", "Bedroom"]
        # Announced again while it is being offered.
        again = await _announce(hass, speaker)
        assert again["reason"] == "already_in_progress"
        # Being found does not bother anybody at the speaker.
        assert speaker.calls == []

        for result, target in flows:
            assert result["step_id"] == "confirm"
            await hass.config_entries.flow.async_configure(result["flow_id"], {})
            await _answer(hass, target, until, result["flow_id"], "confirmed")
        await hass.async_block_till_done()
        entries = hass.config_entries.async_entries(DOMAIN)
        assert {entry.title for entry in entries} == {"Kitchen", "Bedroom"}
        assert hass.states.get("media_player.kitchen").state == "playing"
        assert hass.states.get("media_player.bedroom").state == "playing"
        for entry in entries:
            await hass.config_entries.async_unload(entry.entry_id)
    finally:
        await other.stop()


async def test_discover_connected(hass, speaker, connected) -> None:
    """Announcements of a speaker in use change nothing."""
    # At the address in use, and at another one of the same speaker.
    for host in ("127.0.0.1", "localhost"):
        data = {**connected.data, "host": host}
        hass.config_entries.async_update_entry(connected, data=data)
        assert (await _announce(hass, speaker))["reason"] == "already_configured"
        assert connected.data == data


async def test_discover_moved(hass, speaker, entry, until) -> None:
    """A speaker that got a new address is found again by itself."""
    hass.config_entries.async_update_entry(entry, data={**entry.data, "port": 1})
    await hass.config_entries.async_setup(entry.entry_id)
    assert entry.state is ConfigEntryState.SETUP_RETRY
    assert (await _announce(hass, speaker))["reason"] == "already_configured"
    assert entry.data["port"] == speaker.port
    await until(lambda: entry.state is ConfigEntryState.LOADED)


async def test_discover_ignored(hass, speaker) -> None:
    """A speaker the user does not want to see is not offered again."""
    result = await _announce(hass, speaker)
    await hass.config_entries.flow.async_init(
        DOMAIN,
        context={"source": SOURCE_IGNORE},
        data={"unique_id": speaker.fingerprint, "title": "Kitchen"},
    )
    assert result["step_id"] == "confirm"
    assert (await _announce(hass, speaker))["reason"] == "already_configured"


async def test_discover_gone(hass, speaker) -> None:
    """The announcement was the last that was heard of it."""
    await speaker.stop()
    assert (await _announce(hass, speaker))["reason"] == "cannot_connect"


async def test_nameless(hass, speaker) -> None:
    """A speaker that was not given a name is called what it is."""
    speaker.resources["device"]["name"] = ""
    result = await _announce(hass, speaker)
    assert result["description_placeholders"] == {"name": "SoundTouch 20"}
