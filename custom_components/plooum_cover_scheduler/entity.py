"""Base of each group's entities (switch, sensors, buttons), on the group's device."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.dispatcher import async_dispatcher_connect
from homeassistant.helpers.entity import Entity
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from . import CoverSchedulerConfigEntry
from .const import DOMAIN, SIGNAL_GROUP_ADDED, SIGNAL_MODE_ADDED
from .engine import GroupRunner, Scheduler


class GroupEntity(Entity):
    _attr_has_entity_name = True
    _attr_should_poll = False

    def __init__(self, scheduler: Scheduler, group_id: str, key: str) -> None:
        self.scheduler = scheduler
        self.group_id = group_id
        self._attr_translation_key = key
        self._attr_unique_id = f"{group_id}_{key}"
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, group_id)},
            name=self.runner.name,
            manufacturer="Plooum",
            model="Cover schedule",
        )

    @property
    def runner(self) -> GroupRunner:
        return self.scheduler.runners[self.group_id]

    @property
    def available(self) -> bool:
        return self.group_id in self.scheduler.runners

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        self.async_on_remove(self.scheduler.async_add_listener(self._handle_update))

    @callback
    def _handle_update(self) -> None:
        if self.group_id in self.scheduler.runners:  # a deleted group's entities are being removed
            self.async_write_ha_state()

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        return {"group_id": self.group_id, "cover_entities": list(self.runner.covers)}


class ModeEntity(Entity):
    """Base of a mode's entities, on the mode's own device (`Mode <name>`)."""

    _attr_has_entity_name = True
    _attr_should_poll = False

    def __init__(self, scheduler: Scheduler, mode_id: str, key: str) -> None:
        self.scheduler = scheduler
        self.mode_id = mode_id
        self._attr_translation_key = key
        self._attr_unique_id = f"mode_{mode_id}_{key}"
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, f"mode_{mode_id}")},
            name=f"Mode {self.mode['name']}",
            manufacturer="Plooum",
            model="Cover mode",
        )

    @property
    def mode(self) -> dict[str, Any]:
        return next((m for m in self.scheduler.modes if m["id"] == self.mode_id), {"name": ""})

    @property
    def available(self) -> bool:
        return any(m["id"] == self.mode_id for m in self.scheduler.modes)

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        self.async_on_remove(self.scheduler.async_add_listener(self._handle_update))

    @callback
    def _handle_update(self) -> None:
        if self.available:  # a deleted mode's entities are being removed
            self.async_write_ha_state()


def setup_mode_entities(
    hass: HomeAssistant,
    entry: CoverSchedulerConfigEntry,
    add: AddConfigEntryEntitiesCallback,
    factories: list[Callable[[Scheduler, str], Entity]],
) -> None:
    """Add the entities of every mode, now and when one is created."""
    scheduler = entry.runtime_data
    add([factory(scheduler, m["id"]) for m in scheduler.modes for factory in factories])

    @callback
    def added(mode_id: str) -> None:
        add([factory(scheduler, mode_id) for factory in factories])

    entry.async_on_unload(async_dispatcher_connect(hass, SIGNAL_MODE_ADDED, added))


def setup_group_entities(
    hass: HomeAssistant,
    entry: CoverSchedulerConfigEntry,
    add: AddConfigEntryEntitiesCallback,
    factories: list[Callable[[Scheduler, str], Entity]],
) -> None:
    """Add the entities of every group, now and when one is created."""
    scheduler = entry.runtime_data
    add([factory(scheduler, gid) for gid in scheduler.runners for factory in factories])

    @callback
    def added(group_id: str) -> None:
        add([factory(scheduler, group_id) for factory in factories])

    entry.async_on_unload(async_dispatcher_connect(hass, SIGNAL_GROUP_ADDED, added))
