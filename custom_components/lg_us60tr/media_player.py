from __future__ import annotations

from typing import Any, ClassVar, override

from homeassistant.components.media_player import (
    MediaPlayerDeviceClass,
    MediaPlayerEntity,
    MediaPlayerEntityFeature,
    MediaPlayerState,
)
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.exceptions import HomeAssistantError

from . import LGUS60TRConfigEntry
from .core import InputSource
from .entity import LGUS60TREntity


async def async_setup_entry(
    hass: HomeAssistant,
    entry: LGUS60TRConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Set up the soundbar media player entity."""
    async_add_entities([LGUS60TRMediaPlayer(entry)])


class LGUS60TRMediaPlayer(LGUS60TREntity, MediaPlayerEntity):
    """Represent the soundbar's primary controls."""

    _attr_device_class = MediaPlayerDeviceClass.SPEAKER
    _attr_name = None
    _attr_supported_features = (
        MediaPlayerEntityFeature.TURN_ON
        | MediaPlayerEntityFeature.TURN_OFF
        | MediaPlayerEntityFeature.VOLUME_SET
        | MediaPlayerEntityFeature.VOLUME_MUTE
        | MediaPlayerEntityFeature.SELECT_SOURCE
        | MediaPlayerEntityFeature.SELECT_SOUND_MODE
    )
    _attr_source_list: ClassVar[list[str]] = [source.label for source in InputSource]
    _attr_volume_step = 0.01

    def __init__(self, entry: LGUS60TRConfigEntry) -> None:
        super().__init__(entry, "media_player")

    @property
    @override
    def state(self) -> MediaPlayerState | None:
        """Return the persisted power state without probing the soundbar."""
        if self.coordinator.powered is None:
            return None
        return MediaPlayerState.ON if self.coordinator.powered else MediaPlayerState.OFF

    @property
    @override
    def volume_level(self) -> float | None:
        volume = self.coordinator.data.volume
        max_vol = self.coordinator.data.max_volume
        if volume is None or max_vol <= 0:
            return None
        return max(0.0, min(1.0, volume / max_vol))

    @property
    @override
    def is_volume_muted(self) -> bool | None:
        return self.coordinator.data.is_muted

    @property
    @override
    def source(self) -> str | None:
        source = self.coordinator.data.input_source
        return source.label if source is not None else None
    @property
    @override
    def extra_state_attributes(self) -> dict[str, Any] | None:
        attrs: dict[str, Any] = {}
        if self.coordinator.data:
            if self.coordinator.data.audio_format:
                attrs["audio_format"] = self.coordinator.data.audio_format
            if self.coordinator.data.max_volume:
                attrs["max_volume"] = self.coordinator.data.max_volume
            attrs["tv_sound_mode_share"] = self.coordinator.data.tv_mode_control
        return attrs or None

    @property
    @override
    def sound_mode(self) -> str | None:
        if self.coordinator.data and self.coordinator.data.tv_mode_control:
            return "TV Sound Mode Share"
        mode = self.coordinator.data.sound_mode
        return mode.label if mode is not None else None

    @property
    @override
    def sound_mode_list(self) -> list[str]:
        # Keep this list stable: toggling it with tv_mode_control made Home
        # Assistant log "updating its capabilities too often" every wake-up.
        return ["TV Sound Mode Share"] + [
            mode.label for mode in self.coordinator.data.available_modes
        ]
    @override
    async def async_turn_on(self) -> None:
        await self.coordinator.async_turn_on()

    @override
    async def async_turn_off(self) -> None:
        await self.coordinator.async_power_off()

    @override
    async def async_set_volume_level(self, volume: float) -> None:
        max_vol = self.coordinator.data.max_volume
        level = round(max(0.0, min(1.0, volume)) * max_vol)
        await self.coordinator.async_set_volume(level)

    @override
    async def async_mute_volume(self, mute: bool) -> None:
        await self.coordinator.async_set_mute(mute)

    @override
    async def async_select_source(self, source: str) -> None:
        await self.coordinator.async_set_input_source(source)

    @override
    async def async_select_sound_mode(self, sound_mode: str) -> None:
        if self.coordinator.data and self.coordinator.data.tv_mode_control:
            raise HomeAssistantError(
                "Cannot change sound mode: Soundbar is in TV Sound Mode Share / Mode Control "
                "(sound mode is controlled by the TV). Switch sound mode on your TV, or disable "
                "'TV Sound Mode Share' in your TV audio settings to allow soundbar mode control."
            )
        await self.coordinator.async_set_sound_mode(sound_mode)