"""The scheduler: stored groups of covers, and one runner per group that moves its covers at
each event (open, close, and the extra ones) and leaves them alone in between: a cover moved by
hand stays where it is until the next event. An opening never lowers a cover and a closing never
raises one: a cover already more open (or more closed) than the event's position stays put. A
forcing (an extra `force` event, or a mode applied by hand) moves it to its position whichever way.
Modes (sets of cover positions, shared or for some groups) are stored with the groups. A mode may
have a second set of positions, used while the house is `away`; turning away on or off moves the
covers from one version of the mode in place to the other, except those moved by hand since."""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from datetime import datetime, timedelta
import logging
from typing import Any
import uuid

from homeassistant.components.cover import (
    ATTR_CURRENT_POSITION,
    ATTR_POSITION,
    DOMAIN as COVER_DOMAIN,
    CoverEntityFeature,
)
from homeassistant.const import (
    ATTR_ENTITY_ID,
    ATTR_SUPPORTED_FEATURES,
    SERVICE_CLOSE_COVER,
    SERVICE_OPEN_COVER,
    SERVICE_SET_COVER_POSITION,
    STATE_CLOSED,
    STATE_CLOSING,
    STATE_ON,
    STATE_OPEN,
    STATE_OPENING,
    STATE_UNAVAILABLE,
    STATE_UNKNOWN,
)
from homeassistant.core import CALLBACK_TYPE, Event as HassEvent, EventStateChangedData, HomeAssistant, State, callback
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import device_registry as dr, entity_registry as er
from homeassistant.helpers.dispatcher import async_dispatcher_send
from homeassistant.helpers.event import async_track_point_in_time, async_track_state_change_event
from homeassistant.helpers.storage import Store
from homeassistant.util import dt as dt_util

from . import schedule
from .const import (
    CATCH_UP,
    DOMAIN,
    GROUP_ENTITIES,
    MODE_ENTITIES,
    SIGNAL_GROUP_ADDED,
    SIGNAL_MODE_ADDED,
    STORAGE_KEY,
    STORAGE_VERSION,
)
from .schedule import ACTIONS, CLOSE, EXTRA_ACTIONS, FORCE, MAX_MODES, OPEN, WEEKDAY, WEEKEND, Event, Situation

_LOGGER = logging.getLogger(__name__)

# Entities that can hold a cover back from closing: open when "on".
DOOR_DOMAINS = ("binary_sensor", "input_boolean")

PENDING_UNAVAILABLE = "unavailable"
PENDING_DOOR = "door"


def new_id() -> str:
    return uuid.uuid4().hex[:12]


def _unavailable(state: State | None) -> bool:
    return state is None or state.state in (STATE_UNAVAILABLE, STATE_UNKNOWN)


def _position(state: State) -> int | None:
    """Where a cover is, 0 closed … 100 open (None: it does not say)."""
    pos = state.attributes.get(ATTR_CURRENT_POSITION)
    if isinstance(pos, (int, float)):
        return int(pos)
    if state.state == STATE_CLOSED:
        return 0
    return None


def _current_position(state: State | None) -> int | None:
    """The position to save in a mode: `current_position`, else closed 0 / open 100, else None."""
    if _unavailable(state):
        return None
    pos = state.attributes.get(ATTR_CURRENT_POSITION)
    if isinstance(pos, (int, float)):
        return round(pos)
    return {STATE_CLOSED: 0, STATE_OPEN: 100}.get(state.state)


def _has_position(state: State) -> bool:
    return bool((state.attributes.get(ATTR_SUPPORTED_FEATURES) or 0) & CoverEntityFeature.SET_POSITION)


class GroupRunner:
    """Moves one group's covers at its events."""

    def __init__(
        self,
        scheduler: Scheduler,
        group: dict[str, Any],
        last_run: datetime | None,
        applied: dict[str, Any] | None = None,
    ) -> None:
        self.scheduler = scheduler
        self.hass = scheduler.hass
        self.group = group
        self.last_run = last_run  # the time of the last event applied
        self.situation = Situation(None, None, None, None)
        self.current: Event | None = None  # the event being applied (pending covers wait for it)
        self.pending: dict[str, str] = {}  # cover -> why it has not moved yet (unavailable, door)
        applied = applied or {}
        self.mode_id: str | None = applied.get("mode")  # the mode in place: the last event's, if it had one
        # Where the engine left each cover (None: found somewhere else, and left there).
        self.placed: dict[str, int | None] = {c: p for c, p in applied.get("placed", {}).items() if c in group["covers"]}
        self._waiting: set[str] = set()  # covers the staggered run has not reached yet
        self._unsub_timer: CALLBACK_TYPE | None = None
        self._unsub_state: CALLBACK_TYPE | None = None
        self._task: asyncio.Task | None = None

    @property
    def id(self) -> str:
        return self.group["id"]

    @property
    def name(self) -> str:
        return self.group["name"]

    @property
    def covers(self) -> list[str]:
        return self.group["covers"]

    @property
    def enabled(self) -> bool:
        return self.group["enabled"]

    def doors_of(self, cover: str) -> list[str]:
        return self.group.get("doors", {}).get(cover, [])

    def position_of(self, cover: str, event: Event) -> int | None:
        """Where a cover goes at an event: its position in the event's mode (None: the mode does not
        mention it, it stays put), else its own position for that action (the plan's opening and
        closing only, not the extra events), else the event's."""
        if event.mode and (mode := self.scheduler.find_mode(event.mode)):
            return self.scheduler.mode_positions(mode).get(cover)
        if event.extra:
            return event.position
        own = self.group.get("positions", {}).get(cover, {}).get(event.action)
        return event.position if own is None else own

    # ----- lifecycle -----

    @callback
    def start(self, catch_up: bool = False) -> None:
        watched = list(dict.fromkeys([*self.covers, *(d for c in self.covers for d in self.doors_of(c))]))
        if watched:
            self._unsub_state = async_track_state_change_event(self.hass, watched, self._on_state)
        self.arm()
        last = self.situation.last
        if (
            catch_up and self.enabled and last and self.last_run
            and self.last_run < last.at and dt_util.now() - last.at <= CATCH_UP
        ):
            _LOGGER.info("%s: catching up the %s of %s", self.name, last.action, last.at)
            self.last_run = last.at
            self.scheduler.save()
            self.run(last)

    @callback
    def stop(self) -> None:
        for unsub in (self._unsub_timer, self._unsub_state):
            if unsub:
                unsub()
        self._unsub_timer = self._unsub_state = None
        self._cancel_task()

    def _cancel_task(self) -> None:
        if self._task and not self._task.done():
            self._task.cancel()
        self._task = None

    @callback
    def arm(self) -> None:
        """Compute the last and next events, and wait for the next one."""
        if self._unsub_timer:
            self._unsub_timer()
            self._unsub_timer = None
        self.situation = schedule.situation(self.group, dt_util.now(), *self.scheduler.place())
        if self.enabled and self.situation.next:
            self._unsub_timer = async_track_point_in_time(self.hass, self._on_event, self.situation.next.at)
        self.scheduler.notify()

    @callback
    def _on_event(self, _now: datetime) -> None:
        self._unsub_timer = None
        event = self.situation.next
        self.arm()
        if event and self.enabled:
            self.last_run = event.at
            self.scheduler.save()
            self.run(event)

    # ----- moving the covers -----

    def applied(self) -> dict[str, Any]:
        """What is stored to know, after a restart, the mode in place and the covers moved by hand."""
        return {"mode": self.mode_id, "placed": dict(self.placed)}

    @callback
    def run(self, event: Event, covers: list[str] | None = None) -> None:
        """Move every cover (or just some) to the event's position, one after the other (stagger)."""
        self._cancel_task()
        covers = self.covers if covers is None else covers
        self.current = event
        self.pending = {}
        self.mode_id = event.mode
        self._waiting = set(covers)
        self.scheduler.save()
        _LOGGER.debug("%s: %s to %s%%", self.name, event.action, event.position)
        self._task = self.hass.async_create_background_task(self._run(event, covers), f"{DOMAIN} {self.name} {event.action}")
        self.scheduler.notify()

    async def _run(self, event: Event, covers: list[str]) -> None:
        stagger = self.group.get("stagger") or 0
        for index, cover in enumerate(covers):
            if index and stagger:
                await asyncio.sleep(stagger)
            self._waiting.discard(cover)
            await self._apply(cover, event)

    @callback
    def switch_version(self) -> None:
        """Away was just turned on or off: move the covers to the other version of the mode in place.
        Covers moved by hand since the engine placed them stay put, and so does a group whose
        automation is off, or whose last event had no mode."""
        mode = next((m for m in self.scheduler.modes if m["id"] == self.mode_id), None)
        if not self.enabled or mode is None or mode.get("away_positions") is None:
            return
        positions = self.scheduler.mode_positions(mode)
        covers = [c for c in self.covers if c in positions and self._follows(c)]
        self.run(Event(dt_util.now(), FORCE, 0, "mode", mode["id"]), covers)

    def _follows(self, cover: str) -> bool:
        if cover in self._waiting or cover in self.pending:
            return True  # the last event has not moved it yet
        state = self.hass.states.get(cover)
        if _unavailable(state) or state.state in (STATE_OPENING, STATE_CLOSING):
            return self.placed.get(cover, 0) is not None  # on its way, or judged by where it was left
        return schedule.still_placed(self.placed, cover, _current_position(state))

    def _place(self, cover: str, position: int | None) -> None:
        if cover not in self.placed or self.placed[cover] != position:
            self.placed[cover] = position
            self.scheduler.save()

    def _door_open(self, cover: str) -> bool:
        return any((s := self.hass.states.get(d)) is not None and s.state == STATE_ON for d in self.doors_of(cover))

    async def _apply(self, cover: str, event: Event) -> None:
        state = self.hass.states.get(cover)
        if _unavailable(state):
            self._set_pending(cover, PENDING_UNAVAILABLE)  # moved when it comes back
            return
        target = self.position_of(cover, event)
        if target is None:
            self._set_pending(cover, None)  # not in the event's mode: left alone
            return
        current = _position(state)
        if event.action == FORCE and state.state in (STATE_OPENING, STATE_CLOSING):
            current = None  # on its way somewhere else, even if it is passing the target right now
        if not schedule.moves(event.action, current, target):
            if current == target:
                self._place(cover, target)
            elif cover not in self.placed or not schedule.still_placed(self.placed, cover, current):
                self._place(cover, None)
            self._set_pending(cover, None)  # already as open (or as closed) as that: left alone
            return
        lowering = target < current if current is not None else target < 100
        if lowering and self._door_open(cover):
            _LOGGER.info("%s: %s not lowered, a door is open", self.name, cover)
            self._set_pending(cover, PENDING_DOOR)  # moved when the door closes
            return
        self._set_pending(cover, None)
        # A cover without positions only opens or closes.
        self._place(cover, target if _has_position(state) else 100 if target else 0)
        if current == target:
            return
        if _has_position(state):
            await self._call(SERVICE_SET_COVER_POSITION, {ATTR_ENTITY_ID: cover, ATTR_POSITION: target})
        else:
            await self._call(SERVICE_CLOSE_COVER if target == 0 else SERVICE_OPEN_COVER, {ATTR_ENTITY_ID: cover})

    def _set_pending(self, cover: str, reason: str | None) -> None:
        if self.pending.get(cover) == reason:
            return
        if reason:
            self.pending[cover] = reason
        else:
            self.pending.pop(cover, None)
        self.scheduler.notify()

    async def _call(self, service: str, data: dict[str, Any]) -> None:
        _LOGGER.debug("%s: cover.%s %s", self.name, service, data)
        try:
            await self.hass.services.async_call(COVER_DOMAIN, service, data, blocking=False)
        except (HomeAssistantError, ValueError) as err:
            _LOGGER.warning("%s: cover.%s %s failed: %s", self.name, service, data, err)

    @callback
    def _on_state(self, event: HassEvent[EventStateChangedData]) -> None:
        if not self.pending or not self.current:
            return
        entity, new = event.data["entity_id"], event.data["new_state"]
        if entity in self.pending:
            if self.pending[entity] == PENDING_UNAVAILABLE and not _unavailable(new):
                self.hass.async_create_task(self._apply(entity, self.current))
            return
        if new is None or new.state == STATE_ON:
            return
        for cover, reason in list(self.pending.items()):  # a door closed
            if reason == PENDING_DOOR and entity in self.doors_of(cover):
                self.hass.async_create_task(self._apply(cover, self.current))

    @callback
    def run_now(self, action: str) -> None:
        """Do today's open or close now (a button, an action): the position of today's plan."""
        event = schedule.plan_for(self.group, dt_util.now().date())[action]
        self.run(Event(dt_util.now(), action, event["position"], action, event.get("mode")))

    # ----- reading -----

    def status(self) -> dict[str, Any]:
        s = self.situation
        tz, obs = self.scheduler.place()
        today = dt_util.now().date()
        today_events = schedule.day_events(self.group, today, tz, obs)
        todays = {e.slot: e.at.isoformat() for e in today_events}

        def ev(e: Event | None) -> dict[str, Any] | None:
            return e.as_dict() if e else None

        return {
            "state": s.last.action if s.last else None,
            "last": ev(s.last),
            "next": ev(s.next) if self.enabled else None,
            "next_open": ev(s.next_open) if self.enabled else None,
            "next_close": ev(s.next_close) if self.enabled else None,
            "today": {action: todays.get(action) for action in ACTIONS},
            "today_events": [e.as_dict() for e in today_events],
            "last_run": self.last_run.isoformat() if self.last_run else None,
            "running": ev(self.current),
            "pending": dict(self.pending),
        }


class Scheduler:
    """Stored groups; the runners."""

    def __init__(self, hass: HomeAssistant, entry_id: str) -> None:
        self.hass = hass
        self.entry_id = entry_id
        self._store: Store[dict[str, Any]] = Store(hass, STORAGE_VERSION, STORAGE_KEY)
        self.modes: list[dict[str, Any]] = []
        self.away = False  # nobody home: the modes use their away version, when they have one
        self.runners: dict[str, GroupRunner] = {}
        self._listeners: list[Callable[[], None]] = []
        self._started = False

    def place(self):
        """(time zone, astral observer) of the house."""
        tz = dt_util.get_default_time_zone()
        return tz, schedule.observer(self.hass.config.latitude, self.hass.config.longitude)

    # ----- storage -----

    async def async_load(self) -> None:
        data = await self._store.async_load() or {}
        runs = data.get("last_run", {})
        self.modes = [{"away_positions": None, **m} for m in data.get("modes", [])]
        self.away = bool(data.get("away", False))
        applied = data.get("applied", {})
        for group in data.get("groups", []):
            last = dt_util.parse_datetime(runs[group["id"]]) if runs.get(group["id"]) else None
            self.runners[group["id"]] = GroupRunner(self, group, last, applied.get(group["id"]))

    @callback
    def save(self) -> None:
        self._store.async_delay_save(self._data_to_save, 1)

    @callback
    def _data_to_save(self) -> dict[str, Any]:
        return {
            **self.config(),
            "last_run": {gid: r.last_run.isoformat() for gid, r in self.runners.items() if r.last_run},
            "applied": {gid: r.applied() for gid, r in self.runners.items()},
        }

    # ----- lifecycle -----

    @callback
    def start(self) -> None:
        self._started = True
        for runner in self.runners.values():
            runner.start(catch_up=True)

    @callback
    def stop(self) -> None:
        self._started = False
        for runner in self.runners.values():
            runner.stop()

    # ----- listeners (entities, websocket subscriptions) -----

    @callback
    def async_add_listener(self, listener: Callable[[], None]) -> Callable[[], None]:
        self._listeners.append(listener)
        return lambda: self._listeners.remove(listener)

    @callback
    def notify(self) -> None:
        for listener in list(self._listeners):
            listener()

    # ----- reading -----

    def config(self) -> dict[str, Any]:
        return {"groups": [r.group for r in self.runners.values()], "modes": self.modes, "away": self.away}

    def status(self) -> dict[str, Any]:
        return {gid: r.status() for gid, r in self.runners.items()}

    def find_group(self, key: str) -> GroupRunner | None:
        """A group from an id or a name (case-insensitive)."""
        for runner in self.runners.values():
            if key == runner.id or key.casefold() == runner.name.casefold():
                return runner
        return None

    def find_mode(self, key: str) -> dict[str, Any] | None:
        """A mode from an id or a name (case-insensitive)."""
        for mode in self.modes:
            if key == mode["id"] or key.casefold() == mode["name"].casefold():
                return mode
        return None

    def mode_positions(self, mode: dict[str, Any]) -> dict[str, int]:
        """The positions of a mode now: its away version when away, if it has one."""
        return mode[schedule.positions_key(mode, self.away)]

    def mode_groups(self, mode: dict[str, Any]) -> list[GroupRunner]:
        """The groups a mode applies to."""
        return [r for r in self.runners.values() if mode["groups"] is None or r.id in mode["groups"]]

    def groups_using(self, mode_id: str) -> list[GroupRunner]:
        """The groups with an event (any plan) that applies that mode."""
        out = []
        for runner in self.runners.values():
            for plan in (runner.group[WEEKDAY], runner.group[WEEKEND]):
                if plan and any(e.get("mode") == mode_id for e in _plan_events(plan)):
                    out.append(runner)
                    break
        return out

    def preview(self, group: dict[str, Any], days: int) -> dict[str, Any]:
        """The events of an unsaved group for the coming days, and the sun's times, for the card."""
        group = self._check_group({**group, "name": group.get("name") or "preview"})
        tz, obs = self.place()
        start = dt_util.now().date()
        out = []
        for offset in range(days):
            day = start + timedelta(days=offset)
            day_events = schedule.day_events(group, day, tz, obs)
            events = {e.slot: e.as_dict() for e in day_events}
            out.append({"date": day.isoformat(), "open": events.get(OPEN), "close": events.get(CLOSE),
                        "extra": [e.as_dict() for e in day_events if e.extra],
                        "sun": schedule.sun_times(day, tz, obs)})
        return {"days": out}

    # ----- changes -----

    def _check_group(self, group: dict[str, Any]) -> dict[str, Any]:
        name = str(group.get("name", "")).strip()
        if not name:
            raise ValueError("a group needs a name")
        covers = list(dict.fromkeys(group.get("covers", [])))
        for cover in covers:
            if not isinstance(cover, str) or not cover.startswith(f"{COVER_DOMAIN}."):
                raise ValueError(f"not a cover entity: {cover!r}")
            other = next((r for r in self.runners.values() if r.id != group.get("id") and cover in r.covers), None)
            if other:
                raise ValueError(f"{cover} is already in group {other.name!r}")
        doors: dict[str, list[str]] = {}
        for cover, entities in (group.get("doors") or {}).items():
            if cover not in covers:
                continue  # a cover taken out of the group
            entities = list(dict.fromkeys(entities or []))
            for entity in entities:
                if not isinstance(entity, str) or entity.split(".", 1)[0] not in DOOR_DOMAINS or "." not in entity:
                    raise ValueError(f"a door is a binary_sensor or input_boolean entity: {entity!r}")
            if entities:
                doors[cover] = entities
        positions: dict[str, dict[str, int]] = {}
        for cover, own in (group.get("positions") or {}).items():
            if cover not in covers or not isinstance(own, dict):
                continue  # a cover taken out of the group
            if set(own) - set(ACTIONS):
                raise ValueError(f"{cover}: positions are given for open and close only")
            kept = {
                action: int(schedule._number(own[action], "position", 0, 100))
                for action in ACTIONS
                if own.get(action) is not None
            }
            if kept:
                positions[cover] = kept
        weekend = group.get(WEEKEND)
        group_id = group.get("id") or new_id()
        plans = {WEEKDAY: schedule.validate_plan(group.get(WEEKDAY) or {}),
                 WEEKEND: schedule.validate_plan(weekend) if weekend else None}
        for plan in plans.values():
            for event in _plan_events(plan) if plan else ():
                if event["mode"]:
                    self._check_event_mode(event["mode"], group_id, bool(group.get("id")), name)
        return {
            "id": group_id,
            "name": name,
            "covers": covers,
            "enabled": bool(group.get("enabled", True)),
            **plans,
            "doors": doors,
            "positions": positions,
            "stagger": int(schedule._number(group.get("stagger") or 0, "stagger", 0, schedule.MAX_STAGGER)),
            "random": int(schedule._number(group.get("random") or 0, "random shift", 0, schedule.MAX_RANDOM)),
        }

    def _check_event_mode(self, mode_id: str, group_id: str, existing: bool, group_name: str) -> None:
        mode = next((m for m in self.modes if m["id"] == mode_id), None)
        if mode is None:
            raise ValueError(f"unknown mode {mode_id!r}")
        if mode["groups"] is not None and not (existing and group_id in mode["groups"]):
            raise ValueError(f"mode {mode['name']!r} does not apply to group {group_name!r}")

    def _clean_modes(self) -> None:
        """After a change of groups: modes keep only the groups that exist and the covers of their scope."""
        covers = {gid: r.covers for gid, r in self.runners.items()}
        for mode in self.modes:
            groups = None if mode["groups"] is None else [g for g in mode["groups"] if g in covers]
            mode.update(schedule.validate_mode({**mode, "groups": groups}, covers, covers))

    @callback
    def save_group(self, group: dict[str, Any]) -> dict[str, Any]:
        if group.get("id") and group["id"] not in self.runners:
            raise ValueError(f"unknown group {group['id']!r}")
        group = self._check_group(group)
        old = self.runners.get(group["id"])
        if old:
            old.stop()
            if old.name != group["name"] and (device := self._device(group["id"])):
                dr.async_get(self.hass).async_update_device(device.id, name=group["name"])
        # A new group starts from now: the events before it was made are not caught up.
        runner = GroupRunner(self, group, old.last_run if old else dt_util.now(), old.applied() if old else None)
        self.runners[group["id"]] = runner
        self._clean_modes()
        self.save()
        if not old:
            async_dispatcher_send(self.hass, SIGNAL_GROUP_ADDED, group["id"])
        if self._started:
            runner.start()
        else:
            self.notify()
        return group

    @callback
    def set_enabled(self, group_id: str, enabled: bool) -> None:
        self.save_group(dict(self._runner(group_id).group, enabled=enabled))

    @callback
    def delete_group(self, group_id: str) -> None:
        runner = self.runners.pop(self._runner(group_id).id)
        runner.stop()
        registry = er.async_get(self.hass)
        for platform, key in GROUP_ENTITIES:
            if entity_id := registry.async_get_entity_id(platform, DOMAIN, f"{group_id}_{key}"):
                registry.async_remove(entity_id)
        if device := self._device(group_id):
            dr.async_get(self.hass).async_remove_device(device.id)
        self._clean_modes()
        self.save()
        self.notify()

    # ----- away -----

    @callback
    def set_away(self, away: bool) -> None:
        """Everybody left, or somebody is back: the modes in place change version at once."""
        if away == self.away:
            return
        self.away = away
        self.save()
        for runner in self.runners.values():
            runner.switch_version()
        self.notify()

    # ----- modes -----

    @callback
    def save_mode(self, mode: dict[str, Any]) -> dict[str, Any]:
        old = self.find_mode(mode["id"]) if mode.get("id") else None
        if mode.get("id") and old is None:
            raise ValueError(f"unknown mode {mode['id']!r}")
        if old is None and len(self.modes) >= MAX_MODES:
            raise ValueError(f"at most {MAX_MODES} modes")
        if old and "away_positions" not in mode:
            mode = {**mode, "away_positions": old["away_positions"]}  # an older card does not know about it
        covers = {gid: r.covers for gid, r in self.runners.items()}
        others = [m["name"] for m in self.modes if m is not old]
        clean = schedule.validate_mode(mode, covers, covers, others)
        clean["id"] = old["id"] if old else new_id()
        if old:
            lost = [r for r in self.groups_using(clean["id"]) if r not in self.mode_groups(clean)]
            if lost:
                raise ValueError(f"mode {clean['name']!r} is used by group {', '.join(repr(r.name) for r in lost)}")
            self.modes[self.modes.index(old)] = clean
            if old["name"] != clean["name"] and (device := self._device(f"mode_{clean['id']}")):
                dr.async_get(self.hass).async_update_device(device.id, name=f"Mode {clean['name']}")
        else:
            self.modes.append(clean)
        self.save()
        if not old:
            async_dispatcher_send(self.hass, SIGNAL_MODE_ADDED, clean["id"])
        self.notify()
        return clean

    @callback
    def delete_mode(self, mode_id: str) -> None:
        mode = self._mode(mode_id)
        if users := self.groups_using(mode_id):
            raise ValueError(f"mode {mode['name']!r} is used by group {', '.join(repr(r.name) for r in users)}")
        self.modes.remove(mode)
        registry = er.async_get(self.hass)
        for platform, key in MODE_ENTITIES:
            if entity_id := registry.async_get_entity_id(platform, DOMAIN, f"mode_{mode_id}_{key}"):
                registry.async_remove(entity_id)
        if device := self._device(f"mode_{mode_id}"):
            dr.async_get(self.hass).async_remove_device(device.id)
        self.save()
        self.notify()

    @callback
    def apply_mode(self, mode_id: str, group_id: str | list[str] | None = None, direction: str = FORCE) -> None:
        """Apply a mode now to the groups of its scope (or just one), staggered like an event."""
        mode = self._mode(mode_id)
        if direction not in EXTRA_ACTIONS:
            raise ValueError(f"unknown direction {direction!r}")
        runners = self._scoped_runners(mode, group_id)
        for runner in runners:
            runner.run(Event(dt_util.now(), direction, 0, "mode", mode["id"]))

    @callback
    def capture_mode(self, mode_id: str, group_id: str | list[str] | None = None) -> dict[str, Any]:
        """Save the current positions of the covers of the groups of a mode (or just one) in its
        version in force (the away one when away, if it has one)."""
        mode = self._mode(mode_id)
        runners = self._scoped_runners(mode, group_id)
        key = schedule.positions_key(mode, self.away)
        positions = dict(mode[key])
        # Without a group, only the covers already in the mode are saved (a completely empty mode takes all
        # those of its scope); with one, a group none of whose covers is in the mode takes them all.
        fill = bool(group_id) or not positions
        for runner in runners:
            current = {c: _current_position(self.hass.states.get(c)) for c in runner.covers}
            positions = schedule.capture_positions(positions, runner.covers, current, fill)
        return self.save_mode({**mode, key: positions})

    def _scoped_runners(self, mode: dict[str, Any], group_id: str | list[str] | None) -> list[GroupRunner]:
        """The runners of a mode's scope, or only the given group(s), which must all be in that scope."""
        runners = self.mode_groups(mode)
        if group_id is None:
            return runners
        ids = [group_id] if isinstance(group_id, str) else list(group_id)
        wanted = [self._runner(i).id for i in ids]
        for given, runner_id in zip(ids, wanted):
            if all(r.id != runner_id for r in runners):
                raise ValueError(f"mode {mode['name']!r} does not apply to group {given!r}")
        return [r for r in runners if r.id in wanted]

    def _mode(self, mode_id: str) -> dict[str, Any]:
        mode = next((m for m in self.modes if m["id"] == mode_id), None)
        if mode is None:
            raise ValueError(f"unknown mode {mode_id!r}")
        return mode

    @callback
    def run_now(self, group_id: str, action: str) -> None:
        if action not in ACTIONS:
            raise ValueError(f"unknown action {action!r}")
        self._runner(group_id).run_now(action)

    def _device(self, group_id: str) -> dr.DeviceEntry | None:
        devices = dr.async_get(self.hass)
        if hasattr(devices, "async_get_device_by_identifier"):  # Home Assistant 2026.x
            return devices.async_get_device_by_identifier((DOMAIN, group_id), self.entry_id)
        return devices.async_get_device({(DOMAIN, group_id)})

    def _runner(self, group_id: str) -> GroupRunner:
        if group_id not in self.runners:
            raise ValueError(f"unknown group {group_id!r}")
        return self.runners[group_id]


def _plan_events(plan: dict[str, Any]) -> list[dict[str, Any]]:
    return [plan[OPEN], plan[CLOSE], *plan.get("extra", [])]
