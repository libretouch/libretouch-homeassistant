"""A speaker that has been added."""

import json
from pathlib import Path

from homeassistant.components.media_player import (
    MediaPlayerEntityFeature as Feature,
    SearchMediaQuery,
)
from homeassistant.config_entries import ConfigEntryState
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import device_registry as dr, entity_registry as er
import pytest

from custom_components.libretouch.const import DOMAIN
from custom_components.libretouch.diagnostics import async_get_config_entry_diagnostics

PLAYER = "media_player.kitchen"


@pytest.fixture
def call(hass, speaker, connected):
    """Call an action and return what the speaker was asked to do."""

    async def call(service: str, entity: str = PLAYER, **data):
        speaker.calls.clear()
        domain, _, name = service.partition(".")
        await hass.services.async_call(
            domain, name, {"entity_id": entity, **data}, blocking=True
        )
        return speaker.calls

    return call


@pytest.fixture
def player(hass, connected):
    """Return the media player itself, for what has no action."""
    return hass.data["entity_components"]["media_player"].get_entity(PLAYER)


async def test_state(hass, speaker, connected, until) -> None:
    """The media player shows what the speaker tells."""
    state = hass.states.get(PLAYER)
    assert state.state == "playing"
    assert state.attributes["volume_level"] == 0.32
    assert state.attributes["media_title"] == "Station"
    assert state.attributes["source"] == "Radio"
    # Two devices of the same name can be told apart.
    assert state.attributes["source_list"] == ["Radio", "Phone", "Phone (2)"]
    assert "media_position" not in state.attributes
    assert not state.attributes["supported_features"] & 2  # no seeking

    speaker.push(
        "playback",
        {
            "status": "paused",
            "source": "bluetooth/c",
            "track": {
                "title": "Song",
                "artist": "Band",
                "album": "Record",
                "station": "Station",
                "artwork_url": "/api/v1/artwork/amF6eg",
                "duration_ms": 200_000,
                "live": False,
            },
            "position_ms": 61_500,
        },
    )
    await until(lambda: hass.states.get(PLAYER).state == "paused")
    attributes = hass.states.get(PLAYER).attributes
    assert attributes["media_artist"] == "Band"
    assert attributes["media_channel"] == "Station"
    assert attributes["media_position"] == 61
    assert attributes["media_duration"] == 200
    assert attributes["source"] == "Phone (2)"
    assert attributes["entity_picture"]
    assert attributes["supported_features"] & 2
    position_at = attributes["media_position_updated_at"]

    # Other news do not make the position look newer than it is.
    speaker.push("volume", {"level": 5, "muted": True})
    await until(lambda: hass.states.get(PLAYER).attributes["is_volume_muted"])
    attributes = hass.states.get(PLAYER).attributes
    assert attributes["media_position_updated_at"] == position_at

    speaker.push("power", {"mode": "standby", "standby_after_s": 900})
    await until(lambda: hass.states.get(PLAYER).state == "off")


@pytest.mark.parametrize(
    ("service", "data", "request_"),
    [
        ("turn_on", {}, ("PUT", "/power", {"mode": "active"})),
        ("turn_off", {}, ("PUT", "/power", {"mode": "standby"})),
        ("volume_set", {"volume_level": 0.29}, ("PATCH", "/volume", {"level": 29})),
        ("volume_up", {}, ("PATCH", "/volume", {"level": 35})),
        ("volume_down", {}, ("PATCH", "/volume", {"level": 30})),
        (
            "volume_mute",
            {"is_volume_muted": True},
            ("PATCH", "/volume", {"muted": True}),
        ),
        ("media_play", {}, ("POST", "/playback/play", None)),
        ("media_pause", {}, ("POST", "/playback/pause", None)),
        ("media_stop", {}, ("POST", "/playback/stop", None)),
        (
            "select_source",
            {"source": "Phone"},
            ("POST", "/sources/bluetooth%2Fa%20b/activate", None),
        ),
        (
            "play_media",
            {"media_content_type": "preset", "media_content_id": "1"},
            ("POST", "/presets/1/activate", None),
        ),
    ],
)
async def test_actions(call, service, data, request_) -> None:
    """Every action reaches the speaker."""
    assert await call(f"media_player.{service}", **data) == [request_]


async def test_waking(hass, speaker, connected, until) -> None:
    """The buttons stay while a station connects: that counts as playing."""
    seen = []
    hass.bus.async_listen(
        "state_changed", lambda event: seen.append(event.data["new_state"].state)
    )
    playback = speaker.resources["playback"]
    speaker.push("power", {"mode": "standby", "standby_after_s": 900})
    speaker.push("playback", {**playback, "status": "stopped"})
    speaker.push("power", {"mode": "active", "standby_after_s": 900})
    speaker.push("playback", {**playback, "status": "buffering"})
    await until(lambda: hass.states.get(PLAYER).state == "playing" and "idle" in seen)
    speaker.push("playback", {**playback, "status": "playing"})
    await hass.async_block_till_done()
    assert "buffering" not in seen


async def test_skipping(hass, speaker, connected, call, until) -> None:
    """Next and previous are offered only if the source has them."""

    def offered() -> tuple[bool, bool]:
        features = hass.states.get(PLAYER).attributes["supported_features"]
        return bool(features & Feature.NEXT_TRACK), bool(
            features & Feature.PREVIOUS_TRACK
        )

    playback = speaker.resources["playback"]
    assert offered() == (False, False)  # radio

    speaker.push("playback", {**playback, "source": "bluetooth/c"})
    await until(lambda: offered() == (True, True))
    for action in ("next", "previous"):
        assert await call(f"media_player.media_{action}_track") == [
            ("POST", f"/playback/{action}", None)
        ]

    # The last track of a list.
    phone = speaker.resources["sources"][2]
    speaker.push("sources", [{**phone, "can_next": False}])
    await until(lambda: offered() == (False, True))

    # A song that nothing can be moved in.
    seek = {
        **playback,
        "source": "bluetooth/c",
        "track": {**playback["track"], "duration_ms": 200_000, "live": False},
    }
    speaker.push("playback", seek)
    speaker.push("sources", [{**phone, "can_seek": False}])
    await until(lambda: offered() == (True, True))
    assert not hass.states.get(PLAYER).attributes["supported_features"] & Feature.SEEK
    speaker.push("sources", [{**phone, "can_seek": True}])
    await until(
        lambda: hass.states.get(PLAYER).attributes["supported_features"] & Feature.SEEK
    )

    # A speaker that does not tell yet.
    old = {k: v for k, v in phone.items() if not k.startswith("can_")}
    speaker.push("sources", [old])
    await until(lambda: offered() == (True, True))

    speaker.push("playback", {**playback, "source": None})
    await until(lambda: offered() == (False, False))


@pytest.mark.parametrize(
    ("level", "up", "down"), [(30, 35, 25), (0, 5, 0), (100, 100, 95), (3, 5, 0)]
)
async def test_volume_steps(hass, speaker, call, until, level, up, down) -> None:
    """The volume goes to multiples of five and stays in its range."""
    for service, expected in (("volume_up", up), ("volume_down", down)):
        speaker.push("volume", {"level": level, "muted": False})
        await until(
            lambda: hass.states.get(PLAYER).attributes["volume_level"] == level / 100
        )
        (request_,) = await call(f"media_player.{service}")
        assert request_[2] == {"level": expected}


async def test_seek(hass, speaker, call, until) -> None:
    """Seconds become milliseconds."""
    playback = speaker.resources["playback"]
    track = {**playback["track"], "duration_ms": 9000, "live": False}
    speaker.push("playback", {**playback, "track": track, "position_ms": 0})
    await until(lambda: "media_duration" in hass.states.get(PLAYER).attributes)
    assert await call("media_player.media_seek", seek_position=1.5) == [
        ("POST", "/playback/seek", {"position_ms": 1500})
    ]


async def test_pictures(
    hass, speaker, player, until, hass_client_no_auth, monkeypatch
) -> None:
    """Covers and logos come from the speaker, through Home Assistant."""
    client = await hass_client_no_auth()
    top = await player.async_browse_media()
    listing = await player.async_browse_media(
        top.children[1].media_content_type, top.children[1].media_content_id
    )
    folder, station = listing.children
    assert folder.thumbnail is None
    response = await client.get(station.thumbnail)
    assert (response.status, await response.read()) == (200, b"jazz")
    assert response.content_type == "image/png"

    track = speaker.resources["playback"]["track"]
    for url, status in (
        ("/api/v1/artwork/amF6eg", 200),
        # The speaker could not get it.
        ("/api/v1/artwork/none", 404),
        # Our token must not open anything else.
        ("/api/v1/clients", 404),
        ("/api/v1/artwork/../clients", 404),
    ):
        speaker.push(
            "playback",
            {**speaker.resources["playback"], "track": {**track, "artwork_url": url}},
        )
        await until(lambda url=url: player.media_image_url == url)
        picture = hass.states.get(PLAYER).attributes["entity_picture"]
        assert (await client.get(picture)).status == status, url
    assert await player.async_get_browse_image("item", "x", None) == (None, None)

    # Older software names the original address, which Home Assistant loads.
    async def fetch(url: str) -> tuple[bytes, str]:
        return url.encode(), "image/png"

    monkeypatch.setattr(player, "_async_fetch_image_from_cache", fetch)
    speaker.push(
        "playback",
        {
            **speaker.resources["playback"],
            "track": {**track, "artwork_url": "http://example.org/a.png"},
        },
    )
    await until(lambda: player.media_image_url == "http://example.org/a.png")
    assert (await player.async_get_media_image())[0] == b"http://example.org/a.png"


async def test_pictures_at_the_top(player, hass_client_no_auth) -> None:
    """Presets and sources show what the speaker has for them."""
    client = await hass_client_no_auth()
    preset, radio, phone, _ = (await player.async_browse_media()).children
    for child, picture in (
        (preset, ("image/png", b"jazz")),
        (radio, ("image/svg+xml", b"<svg/>")),
    ):
        response = await client.get(child.thumbnail)
        assert (response.content_type, await response.read()) == picture
    # Older software does not name one.
    assert phone.thumbnail is None


async def test_browse(speaker, player, call) -> None:
    """From the top to an item, which then plays."""
    top = await player.async_browse_media()
    assert [child.title for child in top.children] == [
        "1: Station",
        "Radio",
        "Phone",
        "Phone",
    ]
    preset, radio, phone, _ = top.children
    assert preset.can_play and not preset.can_expand
    assert radio.can_expand and radio.can_search
    assert phone.can_play and not phone.can_expand

    listing = await player.async_browse_media(
        radio.media_content_type, radio.media_content_id
    )
    folder, station = listing.children
    assert folder.can_expand and not folder.can_play
    assert station.can_play and not station.can_expand
    assert station.title == "Jazz – MP3"

    speaker.calls.clear()
    await player.async_browse_media(folder.media_content_type, folder.media_content_id)
    assert speaker.calls == [("GET", "/sources/radio/items?path=%2Fmy", None)]

    # What a source calls its items is up to the source.
    for media, request_ in (
        (station, ("POST", "/sources/radio/items/play", {"item_id": "rb:2&x=1"})),
        (phone, ("POST", "/sources/bluetooth%2Fa%20b/activate", None)),
        (preset, ("POST", "/presets/1/activate", None)),
    ):
        assert await call(
            "media_player.play_media",
            media_content_type=media.media_content_type,
            media_content_id=media.media_content_id,
        ) == [request_]
    # A folder cannot be played.
    with pytest.raises(HomeAssistantError):
        await player.async_play_media(
            folder.media_content_type, folder.media_content_id
        )


@pytest.mark.parametrize(
    ("media_type", "media_id"),
    [("preset", "7"), ("preset", "x"), ("music", "https://x/y.mp3"), ("item", "x")],
)
async def test_foreign_media(player, media_type, media_id) -> None:
    """What is not from this speaker is refused with an explanation."""
    with pytest.raises(HomeAssistantError) as error:
        await player.async_play_media(media_type, media_id)
    assert error.value.translation_key == "unknown_media"


async def test_search(speaker, player) -> None:
    """Only sources that can search are asked."""
    found = await player.async_search_media(SearchMediaQuery(search_query="a&b"))
    assert [item.title for item in found.result] == ["My stations", "Jazz – MP3"]
    assert speaker.calls == [("GET", "/sources/radio/search?q=a%26b&limit=50", None)]


async def test_failing_command(speaker, call) -> None:
    """The user gets to see the speaker's reason."""
    speaker.fail["/playback/play"] = (503, "unavailable")
    with pytest.raises(HomeAssistantError) as error:
        await call("media_player.media_play")
    assert error.value.translation_placeholders == {"error": "because unavailable"}


async def test_presets(hass, speaker, call, until) -> None:
    """A button per preset, usable while something is assigned."""
    assert hass.states.get("button.kitchen_preset_1").attributes["title"] == "Station"
    assert hass.states.get("button.kitchen_preset_2").state == "unavailable"
    assert await call("button.press", "button.kitchen_preset_1") == [
        ("POST", "/presets/1/activate", None)
    ]
    presets = [dict(preset) for preset in speaker.resources["presets"]]
    presets[1] = {**presets[0], "slot": 2}
    speaker.push("presets", presets)
    await until(
        lambda: hass.states.get("button.kitchen_preset_2").state != "unavailable"
    )


async def test_preset_names(hass, speaker, connected, until) -> None:
    """The name tells what is assigned; the entity id does not depend on it."""

    def name(slot: int) -> str:
        return hass.states.get(f"button.kitchen_preset_{slot}").name

    assert name(1) == "Kitchen Preset 1: Station"
    assert name(2) == "Kitchen Preset 2"
    presets = [dict(preset) for preset in speaker.resources["presets"]]
    presets[1] = {**presets[0], "slot": 2, "title": "Other"}
    presets[0] = {**presets[2], "slot": 1}
    speaker.push("presets", presets)
    await until(lambda: name(2) == "Kitchen Preset 2: Other")
    assert name(1) == "Kitchen Preset 1"
    entry = er.async_get(hass).async_get("button.kitchen_preset_2")
    assert entry.original_name == "Preset 2: Other"


@pytest.mark.parametrize(
    ("service", "entity", "data", "request_"),
    [
        (
            "number.set_value",
            "number.kitchen_bass",
            {"value": -5},
            ("sound", {"bass": -5}),
        ),
        (
            "number.set_value",
            "number.kitchen_standby_after",
            {"value": 20},
            ("power", {"standby_after_s": 1200}),
        ),
        (
            "number.set_value",
            "number.kitchen_night_brightness",
            {"value": 40},
            ("night", {"brightness": 40}),
        ),
        (
            "number.set_value",
            "number.kitchen_night_volume",
            {"value": 60},
            ("night", {"volume": 60}),
        ),
        (
            "number.set_value",
            "number.kitchen_night_fade",
            {"value": 5},
            ("night", {"fade_min": 5}),
        ),
        (
            "switch.turn_on",
            "switch.kitchen_night_mode",
            {},
            ("night", {"enabled": True, "time_zone": "US/Pacific"}),
        ),
        (
            "switch.turn_off",
            "switch.kitchen_night_mode",
            {},
            ("night", {"enabled": False}),
        ),
        (
            "time.set_value",
            "time.kitchen_night_start",
            {"time": "21:30:00"},
            ("night", {"start": "21:30", "time_zone": "US/Pacific"}),
        ),
    ],
)
async def test_settings(call, service, entity, data, request_) -> None:
    """Every setting is sent in the API's terms."""
    resource, values = request_
    assert await call(service, entity, **data) == [("PATCH", f"/{resource}", values)]


async def test_setting_states(hass, connected) -> None:
    """Settings are shown in the user's terms."""
    states = {
        "number.kitchen_bass": "-3",
        "number.kitchen_standby_after": "15.0",
        "switch.kitchen_night_mode": "off",
        "time.kitchen_night_end": "07:00:00",
    }
    for entity, expected in states.items():
        assert hass.states.get(entity).state in (expected, f"{expected}.0")


async def test_connection_lost(hass, speaker, connected, until) -> None:
    """Unavailable while the speaker is gone, and current once it is back."""
    await speaker.stop()
    await until(lambda: hass.states.get(PLAYER).state == "unavailable")
    speaker.resources["volume"] = {"level": 77, "muted": False}
    await speaker.start()
    await until(lambda: hass.states.get(PLAYER).state == "playing")
    await until(lambda: hass.states.get(PLAYER).attributes["volume_level"] == 0.77)


async def test_silent_connection(hass, speaker, entry, until) -> None:
    """A stream without even a ping is dead, and is opened again."""
    from unittest.mock import patch

    with patch("custom_components.libretouch.api.STREAM_SILENCE", 0.2):
        assert await hass.config_entries.async_setup(entry.entry_id)
        first = speaker.streams[0]
        await until(lambda: bool(speaker.streams) and speaker.streams[-1] is not first)
    assert await hass.config_entries.async_unload(entry.entry_id)


async def test_another_speaker_at_the_address(
    hass, speaker, entry, tmp_path_factory
) -> None:
    """The token is not given to anything but the speaker it is from."""
    from .speaker import FakeSpeaker

    port = speaker.port
    await speaker.stop()
    other = FakeSpeaker(tmp_path_factory.mktemp("other"))
    other.port = port
    seen = []
    handle = other._handle

    async def spy(request):
        seen.append(request.path)
        return await handle(request)

    other._handle = spy
    await other.start()
    try:
        await hass.config_entries.async_setup(entry.entry_id)
        assert entry.state is ConfigEntryState.SETUP_RETRY
        assert seen == []
    finally:
        await other.stop()


async def test_program_behind_it_not_running(hass, speaker, entry) -> None:
    """Without playback there is nothing to show, but it is tried again."""
    from unittest.mock import patch

    del speaker.resources["playback"]
    with patch("custom_components.libretouch.coordinator.SETUP_TIMEOUT", 0.2):
        await hass.config_entries.async_setup(entry.entry_id)
    assert entry.state is ConfigEntryState.SETUP_RETRY
    assert "playback" in entry.reason


async def test_unload_and_remove(hass, speaker, connected, until) -> None:
    """Unloading ends the stream; removing gives up the access."""
    assert await hass.config_entries.async_unload(connected.entry_id)
    await until(lambda: not speaker.streams)
    assert not [c for c in speaker.calls if c[0] == "DELETE"]
    await hass.config_entries.async_remove(connected.entry_id)
    assert ("DELETE", "/clients/c0", None) in speaker.calls


async def test_device(hass, speaker, connected) -> None:
    """All entities belong to one device, known by its certificate."""
    device = dr.async_get(hass).async_get_device_by_identifier(
        (DOMAIN, speaker.fingerprint), connected.entry_id
    )
    assert device.name == "Kitchen"
    assert device.model == "SoundTouch 20"
    assert device.configuration_url == f"https://127.0.0.1:{speaker.port}"
    entities = er.async_entries_for_device(er.async_get(hass), device.id)
    assert len(entities) == 16


async def test_diagnostics(hass, speaker, connected) -> None:
    """Nothing private is in what users attach to reports."""
    text = json.dumps(await async_get_config_entry_diagnostics(hass, connected))
    for private in ("Kitchen", "Station", "Phone", "token-0", "127.0.0.1", "bluetooth"):
        assert private not in text.replace('"bluetooth"', "")


def test_translations() -> None:
    """Every name and message the code refers to exists."""
    root = Path(__file__).parent.parent / "custom_components/libretouch"
    texts = json.loads((root / "translations/en.json").read_text())
    icons = json.loads((root / "icons.json").read_text())
    for platform, entities in icons["entity"].items():
        assert entities.keys() == texts["entity"][platform].keys()
