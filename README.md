# libretouch for Home Assistant

A Home Assistant integration for speakers that run
[libretouch](https://github.com/libretouch/libretouch).

It talks to the speaker directly over the local network and is told about
every change at once. It uses the same API as the speaker's browser app; no
cloud and no MQTT broker are involved, and nothing extra runs on the speaker.

## What you get

| Entity | What it does |
|---|---|
| Media player | Power (standby), playback, volume, sources, artwork; browsing and searching what the sources offer |
| Preset 1–6 | Buttons that play a preset, named after what is stored there; they wake the speaker |
| Bass, Standby after | Sound and power settings |
| Night mode, Night start, end, fade, brightness, volume | Night mode |
| Bluetooth pairing | Opens the pairing window for a minute |

## Installation

Needs Home Assistant 2026.10 or later.

1. In Home Assistant's Marketplace, add
   `https://github.com/libretouch/libretouch-homeassistant` as a custom
   repository and install it. The Marketplace needs a connected GitHub account
   for that. Without the Marketplace, copy `custom_components/libretouch` into
   the `custom_components` directory of your Home Assistant configuration.
2. Restart Home Assistant if it asks for it, or if you copied the files.
3. Go to *Settings → Devices & services*. Speakers on your network appear
   there by themselves, one entry each; choose *Add* for every speaker you
   want. A speaker that does not appear, because it is in another network or
   runs an older libretouch, can be added with *Add integration* and its
   address.
4. Home Assistant shows a code. Compare it with the one on the speaker's
   display and press the Aux/Bluetooth key to allow access.

A speaker that gets a new address is found again.

## In automations

Play a preset, whatever the speaker is doing:

```yaml
action: button.press
target:
  entity_id: button.kitchen_preset_1
```

The same with the media player:

```yaml
action: media_player.play_media
target:
  entity_id: media_player.kitchen
data:
  media_content_type: preset
  media_content_id: "1"
```

To play something else, choose it in the automation editor's media browser.
The speaker cannot play arbitrary addresses yet, and so no text-to-speech
announcements either.

## Security

The speaker's certificate is self-signed. Home Assistant remembers its
fingerprint when the speaker is added, and from then on sends nothing to
anything that does not have it. The access can be revoked in the speaker's
browser app at any time; removing the integration revokes it too.

## Development

```sh
tools/setup-venv
.venv/bin/python -m pytest
.venv/bin/ruff check . && .venv/bin/ruff format --check .
.venv/bin/mypy custom_components/libretouch
```

The tests run against a small speaker of their own, `tests/speaker.py`, which
follows `docs/openapi.yaml` of
[libretouch-ctrl](https://github.com/libretouch/libretouch-ctrl).
`custom_components/libretouch/api.py` is the client of that API and does not
depend on Home Assistant.

Licensed under the GPL, version 3 or later.
