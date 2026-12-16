"""Two buttons per group: open now, close now (to today's positions, doors respected)."""

from __future__ import annotations

from homeassistant.components.button import ButtonEntity
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from . import CoverSchedulerConfigEntry
from .engine import Scheduler
from .entity import GroupEntity, setup_group_entities
from .schedule import CLOSE, OPEN


async def async_setup_entry(
    hass: HomeAssistant, entry: CoverSchedulerConfigEntry, async_add_entities: AddConfigEntryEntitiesCallback
) -> None:
    setup_group_entities(
        hass,
        entry,
        async_add_entities,
        [lambda s, gid: RunButton(s, gid, OPEN), lambda s, gid: RunButton(s, gid, CLOSE)],
    )


class RunButton(GroupEntity, ButtonEntity):
    def __init__(self, scheduler: Scheduler, group_id: str, action: str) -> None:
        super().__init__(scheduler, group_id, f"{action}_now")
        self.action = action

    async def async_press(self) -> None:
        self.scheduler.run_now(self.group_id, self.action)
