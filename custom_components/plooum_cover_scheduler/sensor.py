"""Two sensors per group: when it opens next, when it closes next."""

from __future__ import annotations

from datetime import datetime
from typing import Any

from homeassistant.components.sensor import SensorDeviceClass, SensorEntity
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
        [lambda s, gid: NextEventSensor(s, gid, OPEN), lambda s, gid: NextEventSensor(s, gid, CLOSE)],
    )


class NextEventSensor(GroupEntity, SensorEntity):
    _attr_device_class = SensorDeviceClass.TIMESTAMP

    def __init__(self, scheduler: Scheduler, group_id: str, action: str) -> None:
        super().__init__(scheduler, group_id, f"next_{action}")
        self.action = action

    def _event(self):
        if not self.runner.enabled:
            return None
        s = self.runner.situation
        return s.next_open if self.action == OPEN else s.next_close

    @property
    def native_value(self) -> datetime | None:
        event = self._event()
        return event.at if event else None

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        event = self._event()
        return {**super().extra_state_attributes, "position": event.position if event else None}
