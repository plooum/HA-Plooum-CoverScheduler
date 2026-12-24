"""When a group of covers opens and closes, without Home Assistant (only astral, which it ships).

A group has a plan for weekdays and, optionally, another for the weekend. A plan holds two
events, `open` and `close`, and a list of `extra` events (each with its own `action`, `open` or
`close`: a shutter half-closed at dusk, then closed at 23:00). An event is:

- `{"type": "none"}`: nothing is done automatically;
- `{"type": "time", "at": "HH:MM"}`: at a fixed time;
- `{"type": "sun", "sun": "horizon" | "civil" | "nautical" | "astronomical" | "elevation",
   "elevation": degrees (with "elevation"), "offset": minutes}`: when the sun crosses that
  elevation, rising for `open` and setting for `close` (horizon: sunrise / sunset; civil, nautical,
  astronomical: the end or start of the twilight, the sun 6°, 12°, 18° below the horizon).

Every event also has a `position` (0 closed … 100 open; 100 to open and 0 to close by default),
or a `mode` (the id of a mode, a set of cover positions that replaces `position`), and optional
bounds `not_before` / `not_after` ("HH:MM"), applied last. An `open` event only raises covers and
a `close` event only lowers them; an extra `force` event moves them to their position whichever
way (with the sun, `sun_direction` says rising or setting; see engine.py). A group may add a random
shift of ± `random` minutes to its events (the same all day long: the next times shown are the
real ones).

When the sun does not reach an elevation that day (no astronomical night in June at 48° N), the
event happens when the sun comes closest to it: at solar midnight when it stays above, at solar
noon when it stays below.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta, tzinfo
import hashlib
import math
import re
from typing import Any

from astral import Observer, SunDirection, sun as astral_sun

OPEN = "open"
CLOSE = "close"
FORCE = "force"
ACTIONS = (OPEN, CLOSE)
EXTRA_ACTIONS = (OPEN, CLOSE, FORCE)  # the actions of an extra event, and of applying a mode
DEFAULT_POSITION = {OPEN: 100, CLOSE: 0, FORCE: 0}
RISING = "rising"
SETTING = "setting"
SUN_DIRECTIONS = (RISING, SETTING)

NONE = "none"
TIME = "time"
SUN = "sun"
TRIGGERS = (NONE, TIME, SUN)

# Sun events: the elevation of the sun's centre they stand for (horizon: astral's sunrise / sunset).
SUN_ELEVATIONS = {"horizon": None, "civil": -6.0, "nautical": -12.0, "astronomical": -18.0, "elevation": None}

WEEKDAY = "weekday"
WEEKEND = "weekend"

MAX_OFFSET = 6 * 60  # minutes
MAX_RANDOM = 60  # minutes
MAX_STAGGER = 120  # seconds
MAX_EXTRA = 8  # extra events in a plan
MAX_MODES = 20
PLACED_TOLERANCE = 3  # %: covers do not always stop exactly where they are told to

EXTRA = "extra"

_TIME = re.compile(r"^([01]\d|2[0-3]):([0-5]\d)$")


def parse_time(text: Any) -> time:
    m = _TIME.match(text) if isinstance(text, str) else None
    if not m:
        raise ValueError(f"invalid time {text!r}, expected HH:MM")
    return time(int(m.group(1)), int(m.group(2)))


def _number(value: Any, what: str, lo: float, hi: float) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
        raise ValueError(f"invalid {what}: {value!r}")
    if not lo <= value <= hi:
        raise ValueError(f"{what} out of range ({lo:g} to {hi:g}): {value!r}")
    return value


# ----- validation -----


def validate_event(event: Any, action: str) -> dict[str, Any]:
    """A clean event, with every key set."""
    if not isinstance(event, dict):
        raise ValueError(f"invalid {action} event {event!r}")
    kind = event.get("type", NONE)
    if kind not in TRIGGERS:
        raise ValueError(f"unknown {action} trigger {kind!r}")
    out: dict[str, Any] = {"type": kind}
    position = event.get("position")
    direction = event.get("sun_direction") or SETTING
    if action == FORCE and direction not in SUN_DIRECTIONS:
        raise ValueError(f"unknown sun direction {direction!r}")
    if position is None:
        position = 100 if action == FORCE and kind == SUN and direction == RISING else DEFAULT_POSITION[action]
    out["position"] = int(_number(position, "position", 0, 100))
    mode = event.get("mode")
    if mode is not None and not isinstance(mode, str):
        raise ValueError(f"invalid {action} mode {mode!r}")
    out["mode"] = mode or None
    if kind == TIME:
        out["at"] = parse_time(event.get("at")).strftime("%H:%M")
    elif kind == SUN:
        sun = event.get("sun", "horizon")
        if sun not in SUN_ELEVATIONS:
            raise ValueError(f"unknown sun event {sun!r}")
        out["sun"] = sun
        if sun == "elevation":
            out["elevation"] = round(float(_number(event.get("elevation"), "sun elevation", -20, 60)), 2)
        out["offset"] = int(_number(event.get("offset", 0) or 0, "offset", -MAX_OFFSET, MAX_OFFSET))
        if action == FORCE:
            out["sun_direction"] = direction
    if kind != NONE:
        for bound in ("not_before", "not_after"):
            value = event.get(bound)
            out[bound] = parse_time(value).strftime("%H:%M") if value else None
        if out["not_before"] and out["not_after"] and parse_time(out["not_before"]) > parse_time(out["not_after"]):
            raise ValueError(f"{action}: 'not before' is later than 'not after'")
    return out


def validate_extra(event: Any) -> dict[str, Any]:
    """A clean extra event: an `action` and a trigger (a time or the sun, never `none`)."""
    if not isinstance(event, dict) or event.get("action") not in EXTRA_ACTIONS:
        raise ValueError(f"an extra event needs an action, open, close or force: {event!r}")
    action = event["action"]
    if event.get("type", NONE) == NONE:
        raise ValueError(f"an extra {action} event needs a time or the sun")
    return {"action": action, **validate_event(event, action)}


def validate_plan(plan: Any) -> dict[str, Any]:
    if not isinstance(plan, dict) or set(plan) - {*ACTIONS, EXTRA}:
        raise ValueError(f"invalid plan {plan!r}")
    extra = plan.get(EXTRA) or []
    if not isinstance(extra, list):
        raise ValueError(f"invalid extra events {extra!r}")
    if len(extra) > MAX_EXTRA:
        raise ValueError(f"at most {MAX_EXTRA} extra events in a plan")
    out: dict[str, Any] = {action: validate_event(plan.get(action) or {"type": NONE}, action) for action in ACTIONS}
    out[EXTRA] = [validate_extra(event) for event in extra]
    return out


def validate_mode(
    mode: Any, group_ids: Iterable[str], covers_by_group: dict[str, list[str]], other_names: Iterable[str] = ()
) -> dict[str, Any]:
    """A clean mode: a name (not empty, not in `other_names`, whatever the case), its scope (`groups`:
    None for every group, else existing group ids) and the positions of covers of that scope only.
    `away_positions` is its optional version for when nobody is home (None: the same all the time)."""
    if not isinstance(mode, dict):
        raise ValueError(f"invalid mode {mode!r}")
    name = str(mode.get("name") or "").strip()
    if not name:
        raise ValueError("a mode needs a name")
    if name.casefold() in {str(n).casefold() for n in other_names}:
        raise ValueError(f"a mode named {name!r} already exists")
    group_ids = list(group_ids)
    groups = mode.get("groups")
    if groups is not None:
        if not isinstance(groups, list) or any(not isinstance(g, str) for g in groups):
            raise ValueError(f"invalid mode groups {groups!r}")
        groups = list(dict.fromkeys(groups))
        for group in groups:
            if group not in group_ids:
                raise ValueError(f"unknown group {group!r}")
    scope = group_ids if groups is None else groups
    in_scope = {cover for g in scope for cover in covers_by_group.get(g, [])}

    def clean(raw: Any) -> dict[str, int]:
        if not isinstance(raw, dict):
            raise ValueError(f"invalid mode positions {raw!r}")
        return {
            cover: int(_number(value, f"position of {cover}", 0, 100))
            for cover, value in raw.items()
            if cover in in_scope
        }

    away = mode.get("away_positions")
    return {
        "id": mode.get("id"),
        "name": name,
        "groups": groups,
        "positions": clean(mode.get("positions") or {}),
        "away_positions": None if away is None else clean(away),
    }


def positions_key(mode: dict[str, Any], away: bool) -> str:
    """The version of a mode in force: its away one when away, if it has one, else the standard one."""
    return "away_positions" if away and mode.get("away_positions") is not None else "positions"


def still_placed(placed: dict[str, int | None], cover: str, current: int | None) -> bool:
    """Whether a cover is still where the engine left it (`placed`), and not moved by hand since. A
    cover the engine never dealt with counts as such; None: it was found somewhere else and left there."""
    if cover not in placed:
        return True
    left = placed[cover]
    return left is not None and (current is None or abs(current - left) <= PLACED_TOLERANCE)


def capture_positions(
    positions: dict[str, int], covers: Iterable[str], current: dict[str, int | None], fill: bool = True
) -> dict[str, int]:
    """The positions of a mode after saving the current ones of a group's `covers` in it: the covers
    already in the mode take their current position, and if none of them is (and `fill`), all of them enter. A cover
    whose position is unknown (None) keeps its value (or stays out). Other covers are left alone."""
    covers = list(covers)
    out = dict(positions)
    targets = [c for c in covers if c in out] or (covers if fill else [])
    for cover in targets:
        if (pos := current.get(cover)) is not None:
            out[cover] = int(pos)
    return out


def moves(action: str, current: int | None, target: int) -> bool:
    """Whether an event moves a cover: an opening only raises it, a closing only lowers it (a cover
    already as open, or as closed, as the event's position stays put), a forcing moves it whichever
    way, unless it is already there. Position unknown: it moves."""
    if current is None:
        return True
    if action == FORCE:
        return current != target
    return current < target if action == OPEN else current > target


# ----- times -----


def observer(latitude: float, longitude: float) -> Observer:
    # Elevation 0: the height above the sea does not lower a house's horizon.
    return Observer(latitude, longitude, 0.0)


def _on_day(compute, day: date, tz: tzinfo) -> datetime:
    """astral works on UTC dates: make sure the result falls on the local `day`."""
    result = compute(day)
    shift = (day - result.astimezone(tz).date()).days
    if shift:
        result = compute(day + timedelta(days=shift))
    return result.astimezone(tz)


def sun_time(sun: str, elevation: float | None, action: str, day: date, tz: tzinfo, obs: Observer) -> datetime:
    """When the sun crosses that elevation on `day` (rising to open, setting to close)."""
    direction = SunDirection.RISING if action == OPEN else SunDirection.SETTING
    target = elevation if sun == "elevation" else SUN_ELEVATIONS[sun]

    def compute(d: date) -> datetime:
        if target is None:  # horizon
            return (astral_sun.sunrise if action == OPEN else astral_sun.sunset)(obs, d, tzinfo=tz)
        return astral_sun.time_at_elevation(obs, target, d, direction, tzinfo=tz)

    try:
        return _on_day(compute, day, tz)
    except ValueError:
        pass
    # Never reached that day: when the sun comes closest to it.
    noon = _on_day(lambda d: astral_sun.noon(obs, d, tzinfo=tz), day, tz)
    level = -0.833 if target is None else target
    if astral_sun.elevation(obs, noon) < level:
        return noon  # stays below (polar night)
    # Stays above: solar midnight, before the day's noon to open, after it to close.
    return astral_sun.midnight(obs, day if action == OPEN else day + timedelta(days=1), tzinfo=tz).astimezone(tz)


def sun_times(day: date, tz: tzinfo, obs: Observer) -> dict[str, str | None]:
    """The sun's events of a day, for the card's timeline (None when not reached)."""
    out: dict[str, str | None] = {}
    for sun in ("astronomical", "nautical", "civil", "horizon"):
        for action, key in ((OPEN, "dawn"), (CLOSE, "dusk")):
            name = {"horizon": "sunrise" if action == OPEN else "sunset"}.get(sun, f"{sun}_{key}")
            target = SUN_ELEVATIONS[sun]
            try:
                if target is None:
                    fn = astral_sun.sunrise if action == OPEN else astral_sun.sunset
                    value = _on_day(lambda d, fn=fn: fn(obs, d, tzinfo=tz), day, tz)
                else:
                    direction = SunDirection.RISING if action == OPEN else SunDirection.SETTING
                    value = _on_day(
                        lambda d, t=target, dr=direction: astral_sun.time_at_elevation(obs, t, d, dr, tzinfo=tz), day, tz
                    )
                out[name] = value.isoformat()
            except ValueError:
                out[name] = None
    out["noon"] = _on_day(lambda d: astral_sun.noon(obs, d, tzinfo=tz), day, tz).isoformat()
    return out


def _local(day: date, at: time, tz: tzinfo) -> datetime:
    return datetime.combine(day, at, tzinfo=tz)


def jitter(group_id: str, day: date, action: str, minutes: int) -> timedelta:
    """A random shift in [-minutes, +minutes], always the same for a group, a day and an event
    (`action`: open, close, extra-<index>)."""
    if minutes <= 0:
        return timedelta()
    digest = hashlib.sha256(f"{group_id}/{day.isoformat()}/{action}".encode()).digest()
    span = 2 * minutes * 60
    return timedelta(seconds=int.from_bytes(digest[:4], "big") % (span + 1) - minutes * 60)


def event_time(
    event: dict[str, Any], action: str, day: date, tz: tzinfo, obs: Observer, shift: timedelta = timedelta()
) -> datetime | None:
    """When an event happens on `day` (None: a `none` event)."""
    kind = event["type"]
    if kind == NONE:
        return None
    if kind == TIME:
        when = _local(day, parse_time(event["at"]), tz)
    else:
        # An extra `force` event follows the sun upwards or downwards, as its `sun_direction` says.
        rising = action == OPEN or (action == FORCE and event.get("sun_direction") == RISING)
        when = sun_time(event["sun"], event.get("elevation"), OPEN if rising else CLOSE, day, tz, obs)
        when += timedelta(minutes=event.get("offset") or 0)
    when += shift
    if event.get("not_before"):
        when = max(when, _local(day, parse_time(event["not_before"]), tz))
    if event.get("not_after"):
        when = min(when, _local(day, parse_time(event["not_after"]), tz))
    return when.replace(microsecond=0)


def day_type(day: date) -> str:
    return WEEKEND if day.weekday() >= 5 else WEEKDAY


def plan_for(group: dict[str, Any], day: date) -> dict[str, Any]:
    """The plan of a group on a day: its weekend plan on Saturday and Sunday if it has one."""
    if day_type(day) == WEEKEND and group.get(WEEKEND):
        return group[WEEKEND]
    return group[WEEKDAY]


@dataclass(frozen=True)
class Event:
    at: datetime
    action: str
    position: int
    slot: str = ""  # where it comes from in the plan: "open", "close" or "extra-<index>"
    mode: str | None = None  # the id of the mode whose positions it applies, instead of `position`

    @property
    def extra(self) -> bool:
        return self.slot.startswith(EXTRA)

    def as_dict(self) -> dict[str, Any]:
        return {"at": self.at.isoformat(), "action": self.action, "position": self.position, "extra": self.extra,
                "mode": self.mode}


def day_events(group: dict[str, Any], day: date, tz: tzinfo, obs: Observer) -> list[Event]:
    plan = plan_for(group, day)
    slots = [(action, action, plan[action]) for action in ACTIONS]
    slots += [(f"{EXTRA}-{i}", e["action"], e) for i, e in enumerate(plan.get(EXTRA) or [])]
    out = []
    for slot, action, event in slots:
        shift = jitter(group["id"], day, slot, group.get("random") or 0)
        when = event_time(event, action, day, tz, obs, shift)
        if when is not None:
            out.append(Event(when, action, event["position"], slot, event.get("mode")))
    return sorted(out, key=lambda e: e.at)


def events_between(group: dict[str, Any], start: date, end: date, tz: tzinfo, obs: Observer) -> list[Event]:
    """Every event of the days start..end (included), in order."""
    out: list[Event] = []
    day = start
    while day <= end:
        out.extend(day_events(group, day, tz, obs))
        day += timedelta(days=1)
    return sorted(out, key=lambda e: e.at)


@dataclass(frozen=True)
class Situation:
    last: Event | None
    next: Event | None
    next_open: Event | None
    next_close: Event | None


def situation(group: dict[str, Any], now: datetime, tz: tzinfo, obs: Observer) -> Situation:
    """The last event before `now` (within a week) and the next ones."""
    today = now.astimezone(tz).date()
    events = events_between(group, today - timedelta(days=7), today + timedelta(days=8), tz, obs)
    past = [e for e in events if e.at <= now]
    future = [e for e in events if e.at > now]
    return Situation(
        past[-1] if past else None,
        future[0] if future else None,
        next((e for e in future if e.action == OPEN), None),
        next((e for e in future if e.action == CLOSE), None),
    )
