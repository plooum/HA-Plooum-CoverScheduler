"""One switch per group: does the group open and close by itself."""

from __future__ import annotations

from typing import Any

from homeassistant.components.switch import SwitchEntity
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from . import CoverSchedulerConfigEntry
from .engine import Scheduler
from .entity import GroupEntity, setup_group_entities


async def async_setup_entry(
    hass: HomeAssistant, entry: CoverSchedulerConfigEntry, async_add_entities: AddConfigEntryEntitiesCallback
) -> None:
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
