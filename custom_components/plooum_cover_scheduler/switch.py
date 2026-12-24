"""One switch per group: does the group open and close by itself; and one for the house: away."""

from __future__ import annotations

from typing import Any

from homeassistant.components.switch import SwitchEntity
from homeassistant.core import HomeAssistant
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from . import CoverSchedulerConfigEntry
from .const import DOMAIN, HOUSE_ID
from .engine import Scheduler
from .entity import GroupEntity, setup_group_entities


async def async_setup_entry(
    hass: HomeAssistant, entry: CoverSchedulerConfigEntry, async_add_entities: AddConfigEntryEntitiesCallback
) -> None:
    async_add_entities([AwaySwitch(entry.runtime_data)])
    setup_group_entities(hass, entry, async_add_entities, [AutomationSwitch])


class AutomationSwitch(GroupEntity, SwitchEntity):
    def __init__(self, scheduler: Scheduler, group_id: str) -> None:
        super().__init__(scheduler, group_id, "automation")

    @property
    def is_on(self) -> bool:
        return self.runner.enabled

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        status = self.runner.status()
        return {**super().extra_state_attributes, "state": status["state"], "pending": status["pending"]}

    async def async_turn_on(self, **kwargs: Any) -> None:
        self.scheduler.set_enabled(self.group_id, True)

    async def async_turn_off(self, **kwargs: Any) -> None:
        self.scheduler.set_enabled(self.group_id, False)


class AwaySwitch(SwitchEntity):
    """Nobody is home: the modes use their away version, when they have one."""

    _attr_has_entity_name = True
    _attr_should_poll = False
    _attr_translation_key = "away"
    _attr_unique_id = "away"
    _attr_device_info = DeviceInfo(
        identifiers={(DOMAIN, HOUSE_ID)}, name="Cover scheduler", manufacturer="Plooum", model="Cover scheduler"
    )

    def __init__(self, scheduler: Scheduler) -> None:
        self.scheduler = scheduler

    async def async_added_to_hass(self) -> None:
        self.async_on_remove(self.scheduler.async_add_listener(self.async_write_ha_state))

    @property
    def is_on(self) -> bool:
        return self.scheduler.away

    async def async_turn_on(self, **kwargs: Any) -> None:
        self.scheduler.set_away(True)

    async def async_turn_off(self, **kwargs: Any) -> None:
        self.scheduler.set_away(False)
