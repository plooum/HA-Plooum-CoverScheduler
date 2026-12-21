"""Plooum Cover Scheduler: open and close groups of covers by time or by the sun.

A group (a set of covers, a room…) has an open and a close event for weekdays, and optionally
others for the weekend: at a fixed time, or when the sun crosses an elevation (sunrise, sunset,
the twilights, any angle), with bounds. The engine moves the covers at each event and leaves them
alone in between. The cover schedule card of HA-Plooum-Cards edits the groups through the
websocket API (websocket.py).
"""

from __future__ import annotations

import voluptuous as vol

from homeassistant.config_entries import ConfigEntry, ConfigEntryState
from homeassistant.const import Platform
from homeassistant.core import HomeAssistant, ServiceCall, callback
from homeassistant.exceptions import ServiceValidationError
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers.start import async_at_started
from homeassistant.helpers.typing import ConfigType

from . import websocket
from .const import (
    ATTR_ACTION,
    ATTR_DIRECTION,
    ATTR_GROUP,
    ATTR_MODE,
    DOMAIN,
    SERVICE_APPLY_MODE,
    SERVICE_CAPTURE_MODE,
    SERVICE_RUN,
)
from .engine import Scheduler
from .schedule import ACTIONS, EXTRA_ACTIONS, FORCE

PLATFORMS = [Platform.BUTTON, Platform.SENSOR, Platform.SWITCH]
CONFIG_SCHEMA = cv.config_entry_only_config_schema(DOMAIN)

type CoverSchedulerConfigEntry = ConfigEntry[Scheduler]


def get_scheduler(hass: HomeAssistant) -> Scheduler:
    for entry in hass.config_entries.async_entries(DOMAIN):
        if entry.state is ConfigEntryState.LOADED:
            return entry.runtime_data
    raise ServiceValidationError("Plooum Cover Scheduler is not set up")


def _resolve_groups(scheduler: Scheduler, keys: list[str] | None) -> list[str] | None:
    """Group ids for the names or ids given (duplicates dropped); None when there are none."""
    ids: list[str] = []
    for key in keys or []:
        runner = scheduler.find_group(key)
        if runner is None:
            raise ServiceValidationError(f"Unknown group: {key}")
        if runner.id not in ids:
            ids.append(runner.id)
    return ids or None


async def async_setup(hass: HomeAssistant, config: ConfigType) -> bool:
    websocket.async_register(hass)

    async def run(call: ServiceCall) -> None:
        scheduler = get_scheduler(hass)
        runner = scheduler.find_group(call.data[ATTR_GROUP])
        if runner is None:
            raise ServiceValidationError(f"Unknown group: {call.data[ATTR_GROUP]}")
        runner.run_now(call.data[ATTR_ACTION])

    hass.services.async_register(
        DOMAIN,
        SERVICE_RUN,
        run,
        vol.Schema({vol.Required(ATTR_GROUP): cv.string, vol.Required(ATTR_ACTION): vol.In(ACTIONS)}),
    )

    async def apply_mode(call: ServiceCall) -> None:
        scheduler = get_scheduler(hass)
        mode = scheduler.find_mode(call.data[ATTR_MODE])
        if mode is None:
            raise ServiceValidationError(f"Unknown mode: {call.data[ATTR_MODE]}")
        group_id = _resolve_groups(scheduler, call.data.get(ATTR_GROUP))
        try:
            scheduler.apply_mode(mode["id"], group_id, call.data[ATTR_DIRECTION])
        except ValueError as err:
            raise ServiceValidationError(str(err)) from err

    hass.services.async_register(
        DOMAIN,
        SERVICE_APPLY_MODE,
        apply_mode,
        vol.Schema(
            {
                vol.Required(ATTR_MODE): cv.string,
                vol.Optional(ATTR_GROUP): vol.All(cv.ensure_list, [cv.string]),
                vol.Optional(ATTR_DIRECTION, default=FORCE): vol.In(EXTRA_ACTIONS),
            }
        ),
    )

    async def capture_mode(call: ServiceCall) -> None:
        scheduler = get_scheduler(hass)
        mode = scheduler.find_mode(call.data[ATTR_MODE])
        if mode is None:
            raise ServiceValidationError(f"Unknown mode: {call.data[ATTR_MODE]}")
        group_id = _resolve_groups(scheduler, call.data.get(ATTR_GROUP))
        try:
            scheduler.capture_mode(mode["id"], group_id)
        except ValueError as err:
            raise ServiceValidationError(str(err)) from err

    hass.services.async_register(
        DOMAIN,
        SERVICE_CAPTURE_MODE,
        capture_mode,
        vol.Schema({vol.Required(ATTR_MODE): cv.string, vol.Optional(ATTR_GROUP): vol.All(cv.ensure_list, [cv.string])}),
    )
    return True


async def async_setup_entry(hass: HomeAssistant, entry: CoverSchedulerConfigEntry) -> bool:
    scheduler = Scheduler(hass, entry.entry_id)
    await scheduler.async_load()
    entry.runtime_data = scheduler
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)

    @callback
    def start(_hass: HomeAssistant) -> None:
        # Once Home Assistant runs, so that the covers exist (at once if it already runs).
        scheduler.start()

    entry.async_on_unload(async_at_started(hass, start))
    entry.async_on_unload(scheduler.stop)
    return True


async def async_unload_entry(hass: HomeAssistant, entry: CoverSchedulerConfigEntry) -> bool:
    return await hass.config_entries.async_unload_platforms(entry, PLATFORMS)
