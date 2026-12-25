"""What a user can attach to a bug report."""

from __future__ import annotations

from typing import Any

from homeassistant.core import HomeAssistant

from .coordinator import LibretouchConfigEntry


async def async_get_config_entry_diagnostics(
    hass: HomeAssistant, entry: LibretouchConfigEntry
) -> dict[str, Any]:
    """Tell the state without names, addresses, or what is being played."""
    data = entry.runtime_data.data
    device = data.get("device", {})
    playback = data.get("playback", {})
    return {
        "connected": entry.runtime_data.last_update_success,
        "device": {
            key: device.get(key)
            for key in ("product", "variant", "version", "has_display", "api_version")
        },
        "resources": sorted(data),
        "power": data.get("power"),
        "playback": {
            "status": playback.get("status"),
            "has_position": playback.get("position_ms") is not None,
        },
        "volume": data.get("volume"),
        "sound": data.get("sound"),
        "sources": len(data.get("sources", [])),
        "presets": [p["availability"] for p in data.get("presets", [])],
    }
