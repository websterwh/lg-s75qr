from __future__ import annotations

from datetime import timedelta
from functools import partial
import logging
import threading
from typing import Any

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import CONF_ADDRESS
from homeassistant.core import HomeAssistant, callback
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed

from .const import (
    COMMAND_TIMEOUT,
    CONF_CHANNELS,
    CONF_CONNECT_TIMEOUT,
    CONF_FORCED_INPUT_SOURCE,
    CONF_LAST_INPUT_SOURCE,
    CONF_PER_CHANNEL_TIMEOUT,
    CONF_PERSISTENT_CONNECTION,
    CONF_POLL_INTERVAL,
    CONF_POWERED,
    CONNECT_TIMEOUT,
    DEFAULT_CHANNELS,
    DEFAULT_FORCED_INPUT_SOURCE,
    DEFAULT_PERSISTENT_CONNECTION,
    DEFAULT_POLL_INTERVAL,
    DOMAIN,
    PER_CHANNEL_TIMEOUT,
)
from .core import InputSource, SoundbarClient, SoundbarState, SoundMode
from .core.linux import LinuxRFCOMMTransport

_LOGGER = logging.getLogger(__name__)


class LGUS60TRCoordinator(DataUpdateCoordinator[SoundbarState]):
    """Run explicit soundbar operations in short, phone-safe SPP sessions."""

    def __init__(self, hass: HomeAssistant, entry: ConfigEntry) -> None:
        self._persistent_connection = bool(
            entry.options.get(
                CONF_PERSISTENT_CONNECTION, DEFAULT_PERSISTENT_CONNECTION
            )
        )
        poll_interval = int(
            entry.options.get(CONF_POLL_INTERVAL, DEFAULT_POLL_INTERVAL)
        )
        update_interval = (
            timedelta(seconds=poll_interval) if poll_interval > 0 else None
        )
        super().__init__(
            hass,
            _LOGGER,
            config_entry=entry,
            name=DOMAIN,
            update_interval=update_interval,
            always_update=False,
        )
        self._entry = entry
        self.address: str = entry.data[CONF_ADDRESS]
        self._io_lock = threading.Lock()
        channels_opt = entry.options.get(CONF_CHANNELS)
        if isinstance(channels_opt, str):
            channels = tuple(
                int(c.strip()) for c in channels_opt.split(",") if c.strip()
            )
        elif isinstance(channels_opt, (list, tuple)):
            channels = tuple(int(c) for c in channels_opt)
        else:
            channels = DEFAULT_CHANNELS

        self._connect_timeout = float(
            entry.options.get(CONF_CONNECT_TIMEOUT, CONNECT_TIMEOUT)
        )
        per_channel_timeout = float(
            entry.options.get(CONF_PER_CHANNEL_TIMEOUT, PER_CHANNEL_TIMEOUT)
        )

        self._client = SoundbarClient(
            LinuxRFCOMMTransport(
                self.address,
                channels,
                per_channel_timeout=per_channel_timeout,
            ),
            listener=self._handle_client_state_update,
        )
        try:
            self._preferred_source = InputSource(entry.options[CONF_LAST_INPUT_SOURCE])
        except (KeyError, TypeError, ValueError):
            self._preferred_source = None
        # Tracks the last known NON-Bluetooth input, used exclusively to restore
        # the soundbar after it wakes onto Bluetooth. Must never be set to
        # Bluetooth itself, or the restore logic permanently disables itself.
        self._restore_target_source: InputSource | None = (
            self._preferred_source
            if self._preferred_source is not None
            and self._preferred_source is not InputSource.BLUETOOTH
            else None
        )
        stored_powered = entry.options.get(CONF_POWERED)
        self._powered = stored_powered if isinstance(stored_powered, bool) else None
        _LOGGER.debug(
            "Created on-demand coordinator for %s with RFCOMM channels %s (timeout %.1fs)",
            self.address,
            channels,
            self._connect_timeout,
        )

    @property
    def channel(self) -> int | None:
        """Return the active RFCOMM channel."""
        return self._client.channel

    @property
    def powered(self) -> bool | None:
        """Return the last observed or commanded power state."""
        return self._powered

    @property
    def preferred_source(self) -> InputSource | None:
        """Return the input restored after a command-driven wake."""
        return self._preferred_source

    def _handle_client_state_update(self, state: SoundbarState) -> None:
        """Handle real-time push updates from the soundbar."""
        self.hass.loop.call_soon_threadsafe(self._async_handle_push_update, state)

    @callback
    def _async_handle_push_update(self, state: SoundbarState) -> None:
        if state.connected:
            self._powered = True
            if state.input_source is not None:
                self._preferred_source = state.input_source
                if state.input_source is not InputSource.BLUETOOTH:
                    self._restore_target_source = state.input_source
        self.async_set_updated_data(state)

    @callback
    def async_initialize(self) -> None:
        """Initialize entities from persisted state and start background connection."""
        self.async_set_updated_data(SoundbarState(input_source=self._preferred_source))
        if self._persistent_connection:
            self.hass.async_create_background_task(
                self._async_connect_background(),
                name=f"lg_soundbar_{self.address}_connect",
            )

    async def _async_connect_background(self) -> None:
        try:
            await self.async_refresh()
        except Exception as error:
            _LOGGER.debug("Initial background connection to soundbar: %s", error)
    async def _async_update_data(self) -> SoundbarState:
        _LOGGER.debug("Refreshing soundbar state in an explicit SPP session")
        try:
            state = await self.hass.async_add_executor_job(self._refresh)
        except (OSError, TimeoutError) as error:
            _LOGGER.warning("Soundbar refresh failed: %s", error)
            if self._persistent_connection:
                await self.hass.async_add_executor_job(self._close)
            raise UpdateFailed(
                f"Unable to communicate with {self.address}: {error}"
            ) from error
        self._record_success(state, powered=state.connected)
        return state

    def _refresh(self) -> SoundbarState:
        return self._run_command(None)

    async def async_turn_on(self) -> None:
        await self._async_command(None)

    async def async_power_off(self) -> None:
        if self._powered is False:
            return
        await self._async_command("power_off")
        if self._persistent_connection:
            await self.hass.async_add_executor_job(self._close)

    async def async_set_volume(self, volume: int) -> None:
        await self._async_command("set_volume", volume)

    async def async_set_input_source(self, source: InputSource | str) -> None:
        await self._async_command("set_input_source", source)

    async def async_set_sound_mode(self, mode: SoundMode | str) -> None:
        await self._async_command("set_sound_mode", mode)

    async def async_set_woofer_level(self, level: int) -> None:
        await self._async_command("set_woofer_level", level)

    async def async_set_center_level(self, level: int) -> None:
        await self._async_command("set_center_level", level)

    async def async_set_rear_level(self, level: int) -> None:
        await self._async_command("set_rear_level", level)

    async def async_set_night_mode(self, enabled: bool) -> None:
        await self._async_command("set_night_mode", enabled)
    async def async_set_mute(self, mute: bool) -> None:
        await self._async_command("set_mute", mute)
    async def async_set_overhead_level(self, level: int) -> None:
        await self._async_command("set_overhead_level", level)

    async def _async_command(self, method: str | None, *args: Any) -> None:
        operation = method or "turn_on"
        _LOGGER.debug(
            "Running soundbar operation %s with arguments %r", operation, args
        )
        try:
            state = await self.hass.async_add_executor_job(
                partial(self._run_command, method, *args)
            )
        except (OSError, TimeoutError) as error:
            _LOGGER.info(
                "Soundbar operation %s initial attempt failed (%s); retrying once after baseband wake...",
                operation,
                error,
            )
            try:
                state = await self.hass.async_add_executor_job(
                    partial(self._run_command, method, *args)
                )
            except (OSError, TimeoutError) as retry_error:
                _LOGGER.exception("Soundbar operation %s failed on retry", operation)
                raise HomeAssistantError(
                    f"Unable to send command to {self.address}: {retry_error}"
                ) from retry_error
        powered = method != "power_off"
        self._record_success(
            state,
            powered=powered,
            update_source=powered,
        )
        self.async_set_updated_data(state)
        _LOGGER.info("Soundbar operation %s completed", operation)

    def _run_command(
        self,
        method: str | None,
        *args: Any,
    ) -> SoundbarState:
        with self._io_lock:
            try:
                if self._client.state.connected:
                    if method is None:
                        self._client.query_state(timeout=COMMAND_TIMEOUT)
                        # A live session can still lose the soundbar to Bluetooth
                        # (paired phone reconnecting, standby/wake, the TV moving
                        # inputs). Enforcing here means the forced input is
                        # applied on every poll, not only after a new session.
                        self._apply_forced_input(
                            self._client.state, on_connect=False
                        )
                else:
                    self._connect()

                if method is not None:
                    command = getattr(self._client, method)
                    command(*args, timeout=COMMAND_TIMEOUT)
            except Exception:
                self._client.close()
                raise
            finally:
                if not self._persistent_connection:
                    self._client.close()
            return self._client.state
    def _connect(self) -> SoundbarState:
        _LOGGER.info("Opening on-demand RFCOMM connection to %s", self.address)
        self._client.close()
        state = self._client.connect(timeout=self._connect_timeout)
        return self._apply_forced_input(state, on_connect=True)

    def _forced_target_source(self) -> InputSource | None:
        """Return the input the soundbar is meant to sit on, if configured."""
        forced_opt = self._entry.options.get(
            CONF_FORCED_INPUT_SOURCE, DEFAULT_FORCED_INPUT_SOURCE
        )
        if forced_opt == "restore_previous":
            return self._restore_target_source
        if not forced_opt or forced_opt in ("none", "disabled"):
            return None
        try:
            return InputSource.from_name(forced_opt)
        except ValueError:
            return None

    def _apply_forced_input(
        self, state: SoundbarState, *, on_connect: bool
    ) -> SoundbarState:
        """Put the soundbar back on the configured input when it drifts away.

        Opening an RFCOMM session always wakes the soundbar onto Bluetooth, so a
        mismatch right after connecting is corrected whatever it is. While an
        existing session stays open only a Bluetooth latch is undone: any other
        input was picked by the user or by the TV and must not be fought.
        """
        target_source = self._forced_target_source()
        if (
            target_source is None
            or state.input_source is None
            or state.input_source == target_source
        ):
            return state
        if not on_connect and state.input_source is not InputSource.BLUETOOTH:
            return state
        _LOGGER.info(
            "Soundbar input drifted to %s; forcing configured input %s",
            state.input_source.label,
            target_source.label,
        )
        try:
            return self._client.set_input_source(
                target_source, timeout=COMMAND_TIMEOUT
            )
        except TimeoutError as error:
            # Keep the refreshed state and let the next poll retry.
            _LOGGER.warning(
                "Forced input switch to %s was not confirmed: %s",
                target_source.label,
                error,
            )
            return self._client.state
    @callback
    def _record_success(
        self,
        state: SoundbarState,
        *,
        powered: bool,
        update_source: bool = True,
    ) -> None:
        self._powered = powered
        if update_source and state.input_source is not None:
            self._preferred_source = state.input_source
            if state.input_source is not InputSource.BLUETOOTH:
                self._restore_target_source = state.input_source

        options = dict(self._entry.options)
        options[CONF_POWERED] = powered
        if self._preferred_source is not None:
            options[CONF_LAST_INPUT_SOURCE] = int(self._preferred_source)
        if options != dict(self._entry.options):
            self.hass.config_entries.async_update_entry(
                self._entry,
                options=options,
            )

    async def async_shutdown(self) -> None:
        _LOGGER.info("Shutting down LG US60TR coordinator")
        await self.hass.async_add_executor_job(self._close)

    def _close(self) -> None:
        with self._io_lock:
            self._client.close()


def probe_soundbar(
    address: str,
    channels: tuple[int, ...] = DEFAULT_CHANNELS,
    timeout: float = CONNECT_TIMEOUT,
    per_channel_timeout: float = PER_CHANNEL_TIMEOUT,
) -> SoundbarState:
    """Connect once during config flow validation and return the initial state."""
    _LOGGER.info("Probing soundbar %s over RFCOMM channels %s", address, channels)
    client = SoundbarClient(
        LinuxRFCOMMTransport(
            address,
            channels,
            per_channel_timeout=per_channel_timeout,
        )
    )
    try:
        state = client.connect(timeout=timeout, per_channel_timeout=per_channel_timeout)
        _LOGGER.info(
            "Soundbar %s RFCOMM probe succeeded on channel %s",
            address,
            client.channel,
        )
        return state
    finally:
        client.close()
