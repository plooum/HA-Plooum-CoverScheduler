"""Tests of the open / close times (schedule.py), without Home Assistant (astral only).

Run: python -m unittest discover tests
"""

from __future__ import annotations

from datetime import date, datetime, timedelta
import importlib.util
from pathlib import Path
import sys
import unittest
from zoneinfo import ZoneInfo

SRC = Path(__file__).resolve().parents[1] / "custom_components" / "plooum_cover_scheduler" / "schedule.py"
spec = importlib.util.spec_from_file_location("cover_schedule", SRC)
schedule = importlib.util.module_from_spec(spec)
sys.modules[spec.name] = schedule  # for its dataclasses
spec.loader.exec_module(schedule)

PARIS = ZoneInfo("Europe/Paris")
OBS = schedule.observer(48.85, 2.35)
WINTER = date(2026, 12, 16)  # a Wednesday
SUMMER = date(2026, 6, 21)  # a Sunday
OPEN, CLOSE = schedule.OPEN, schedule.CLOSE


def hm(dt: datetime) -> str:
    return dt.astimezone(PARIS).strftime("%H:%M")


def when(event: dict, action: str, day: date) -> datetime | None:
    return schedule.event_time(schedule.validate_event(event, action), action, day, PARIS, OBS)


def group(weekday: dict, weekend: dict | None = None, **extra) -> dict:
    return {
        "id": "g1",
        "weekday": schedule.validate_plan(weekday),
        "weekend": schedule.validate_plan(weekend) if weekend else None,
        **extra,
    }


class Validation(unittest.TestCase):
    def test_defaults(self):
        self.assertEqual(schedule.validate_event({}, OPEN), {"type": "none", "position": 100, "mode": None})
        e = schedule.validate_event({"type": "sun"}, CLOSE)
        self.assertEqual(e, {"type": "sun", "position": 0, "mode": None, "sun": "horizon", "offset": 0, "not_before": None, "not_after": None})

    def test_rejects(self):
        for event in (
            {"type": "time", "at": "25:00"},
            {"type": "sun", "sun": "moon"},
            {"type": "sun", "sun": "elevation"},  # no angle
            {"type": "sun", "offset": 1000},
            {"type": "time", "at": "07:00", "position": 120},
            {"type": "time", "at": "07:00", "not_before": "09:00", "not_after": "08:00"},
            {"type": "alarm"},
        ):
            with self.subTest(event=event), self.assertRaises(ValueError):
                schedule.validate_event(event, OPEN)

    def test_plan(self):
        plan = schedule.validate_plan({"open": {"type": "time", "at": "07:30"}})
        self.assertEqual(plan["close"]["type"], "none")
        with self.assertRaises(ValueError):
            schedule.validate_plan({"opening": {}})


class Extra(unittest.TestCase):
    def test_validate(self):
        plan = schedule.validate_plan({"extra": [{"action": "close", "type": "time", "at": "23:00"}]})
        self.assertEqual(
            plan["extra"],
            [{"action": "close", "type": "time", "position": 0, "mode": None, "at": "23:00", "not_before": None, "not_after": None}],
        )
        self.assertEqual(schedule.validate_plan({})["extra"], [])

    def test_rejects(self):
        at = {"type": "time", "at": "23:00"}
        for extra in (
            [at],  # no action
            [{**at, "action": "stop"}],
            [{"action": "close", "type": "none"}],
            [{"action": "close"}],
            [{**at, "action": "close", "position": 150}],
            [{**at, "action": "close"}] * (schedule.MAX_EXTRA + 1),
            {"action": "close"},
        ):
            with self.subTest(extra=extra), self.assertRaises(ValueError):
                schedule.validate_plan({"extra": extra})

    # The cats' shutter: half-closed at nautical dusk, then closed at 23:00.
    CATS = group({
        "open": {"type": "time", "at": "09:30", "position": 80},
        "close": {"type": "sun", "sun": "nautical", "position": 35},
        "extra": [{"action": "close", "type": "time", "at": "23:00", "position": 0}],
    })

    def test_day_events(self):
        events = schedule.day_events(self.CATS, WINTER, PARIS, OBS)
        self.assertEqual(
            [(e.action, hm(e.at), e.position, e.slot, e.extra) for e in events],
            [("open", "09:30", 80, "open", False), ("close", "18:12", 35, "close", False),
             ("close", "23:00", 0, "extra-0", True)],
        )
        self.assertTrue(events[2].as_dict()["extra"])

    def test_situation(self):
        evening = datetime(2026, 12, 16, 20, 0, tzinfo=PARIS)
        s = schedule.situation(self.CATS, evening, PARIS, OBS)
        self.assertEqual((s.last.position, hm(s.last.at)), (35, "18:12"))
        self.assertEqual((s.next.slot, hm(s.next.at)), ("extra-0", "23:00"))
        self.assertEqual(s.next_close, s.next)

    def test_extra_open_rises_with_the_sun(self):
        g = group({"extra": [{"action": "open", "type": "sun", "position": 30}]})
        self.assertEqual(hm(schedule.day_events(g, WINTER, PARIS, OBS)[0].at), "08:38")

    def test_force_follows_the_sun_direction(self):
        rising = group({"extra": [{"action": "force", "type": "sun", "sun_direction": "rising", "position": 30}]})
        self.assertEqual(hm(schedule.day_events(rising, WINTER, PARIS, OBS)[0].at), "08:38")
        setting = group({"extra": [{"action": "force", "type": "sun", "position": 30}]})  # setting by default
        e = schedule.day_events(setting, WINTER, PARIS, OBS)[0]
        self.assertEqual((e.action, hm(e.at)), ("force", "16:53"))
        self.assertNotEqual(schedule.situation(setting, datetime(2026, 12, 16, 12, 0, tzinfo=PARIS), PARIS, OBS).next, None)
        self.assertIsNone(schedule.situation(setting, datetime(2026, 12, 16, 12, 0, tzinfo=PARIS), PARIS, OBS).next_open)

    def test_mode_on_an_event(self):
        g = group({"open": {"type": "time", "at": "07:00", "mode": "m1"}})
        self.assertEqual(schedule.day_events(g, WINTER, PARIS, OBS)[0].as_dict()["mode"], "m1")

    def test_own_jitter(self):
        self.assertNotEqual(schedule.jitter("g1", WINTER, "close", 30), schedule.jitter("g1", WINTER, "extra-0", 30))


class Modes(unittest.TestCase):
    COVERS = {"g1": ["cover.a", "cover.b"], "g2": ["cover.c"]}

    def mode(self, **kw):
        return schedule.validate_mode({"name": "Night", **kw}, self.COVERS, self.COVERS)

    def test_shared_mode_keeps_covers_of_any_group(self):
        m = self.mode(groups=None, positions={"cover.a": 0, "cover.c": 35, "cover.z": 10})
        self.assertEqual(m["groups"], None)
        self.assertEqual(m["positions"], {"cover.a": 0, "cover.c": 35})

    def test_scoped_mode_drops_covers_out_of_scope(self):
        m = self.mode(groups=["g1"], positions={"cover.a": 0, "cover.c": 35})
        self.assertEqual((m["groups"], m["positions"]), (["g1"], {"cover.a": 0}))
        self.assertEqual(self.mode(groups=[], positions={"cover.a": 0})["positions"], {})

    def test_rejects(self):
        for mode, others in (
            ({"name": "  "}, ()),
            ({"name": "night"}, ["Night"]),
            ({"name": "x", "groups": ["nope"]}, ()),
            ({"name": "x", "positions": {"cover.a": 120}}, ()),
        ):
            with self.subTest(mode=mode), self.assertRaises(ValueError):
                schedule.validate_mode(mode, self.COVERS, self.COVERS, others)


class Away(unittest.TestCase):
    COVERS = {"g1": ["cover.a", "cover.b"], "g2": ["cover.c"]}

    def mode(self, **kwargs):
        return schedule.validate_mode({"name": "Night", "positions": {"cover.a": 0}, **kwargs}, self.COVERS, self.COVERS)

    def test_no_away_version(self):
        mode = self.mode()
        self.assertIsNone(mode["away_positions"])
        self.assertEqual(schedule.positions_key(mode, True), "positions")

    def test_away_version(self):
        mode = self.mode(away_positions={"cover.a": 30, "cover.b": 10})
        self.assertEqual(mode["away_positions"], {"cover.a": 30, "cover.b": 10})
        self.assertEqual(schedule.positions_key(mode, True), "away_positions")
        self.assertEqual(schedule.positions_key(mode, False), "positions")

    def test_empty_away_version_moves_nothing(self):
        mode = self.mode(away_positions={})
        self.assertEqual(mode[schedule.positions_key(mode, True)], {})

    def test_covers_out_of_scope_are_dropped(self):
        self.assertEqual(self.mode(groups=["g1"], away_positions={"cover.a": 5, "cover.c": 5})["away_positions"], {"cover.a": 5})

    def test_rejects(self):
        for away in ([], {"cover.a": 101}):
            with self.assertRaises(ValueError):
                self.mode(away_positions=away)

    def test_still_placed(self):
        self.assertTrue(schedule.still_placed({}, "a", 40))  # never dealt with
        self.assertTrue(schedule.still_placed({"a": 40}, "a", 42))  # roughly where it was told to go
        self.assertTrue(schedule.still_placed({"a": 40}, "a", None))
        self.assertFalse(schedule.still_placed({"a": 40}, "a", 60))  # moved by hand
        self.assertFalse(schedule.still_placed({"a": None}, "a", 40))  # already moved by hand at the event


class Moves(unittest.TestCase):
    def test_forcing_goes_both_ways(self):
        self.assertTrue(schedule.moves(schedule.FORCE, 0, 80))
        self.assertTrue(schedule.moves(schedule.FORCE, 100, 80))
        self.assertFalse(schedule.moves(schedule.FORCE, 80, 80))
        self.assertTrue(schedule.moves(schedule.FORCE, None, 80))

    def test_opening_only_raises(self):
        self.assertTrue(schedule.moves(OPEN, 0, 80))
        self.assertFalse(schedule.moves(OPEN, 80, 80))
        self.assertFalse(schedule.moves(OPEN, 100, 80))  # opened by hand: not lowered

    def test_closing_only_lowers(self):
        self.assertTrue(schedule.moves(CLOSE, 100, 35))
        self.assertFalse(schedule.moves(CLOSE, 35, 35))
        self.assertFalse(schedule.moves(CLOSE, 0, 35))  # closed by hand: not raised

    def test_unknown_position_moves(self):
        self.assertTrue(schedule.moves(OPEN, None, 100))
        self.assertTrue(schedule.moves(CLOSE, None, 0))


class Times(unittest.TestCase):
    def test_fixed_time(self):
        self.assertEqual(hm(when({"type": "time", "at": "07:30"}, OPEN, WINTER)), "07:30")
        self.assertIsNone(when({"type": "none"}, OPEN, WINTER))

    def test_sunrise_sunset(self):
        self.assertEqual(hm(when({"type": "sun"}, OPEN, WINTER)), "08:38")
        self.assertEqual(hm(when({"type": "sun"}, CLOSE, WINTER)), "16:53")
        self.assertEqual(hm(when({"type": "sun", "offset": 20}, CLOSE, WINTER)), "17:13")

    def test_twilights(self):
        self.assertEqual(hm(when({"type": "sun", "sun": "civil"}, CLOSE, WINTER)), "17:31")
        self.assertEqual(hm(when({"type": "sun", "sun": "nautical"}, CLOSE, WINTER)), "18:12")
        self.assertEqual(hm(when({"type": "sun", "sun": "astronomical"}, CLOSE, WINTER)), "18:50")
        self.assertEqual(hm(when({"type": "sun", "sun": "civil"}, OPEN, WINTER)), "08:00")

    def test_custom_elevation(self):
        self.assertEqual(hm(when({"type": "sun", "sun": "elevation", "elevation": 5}, OPEN, WINTER)), "09:23")

    def test_never_reached_is_solar_midnight(self):
        # No astronomical night in Paris in June: the darkest moment, after midnight.
        closing = when({"type": "sun", "sun": "astronomical"}, CLOSE, SUMMER)
        self.assertEqual(closing.date(), SUMMER + timedelta(days=1))
        self.assertEqual(hm(closing), "01:52")
        opening = when({"type": "sun", "sun": "astronomical"}, OPEN, SUMMER)
        self.assertEqual((opening.date(), hm(opening)), (SUMMER, "01:52"))

    def test_polar_night_is_noon(self):
        tromso = schedule.observer(69.65, 18.96)
        oslo = ZoneInfo("Europe/Oslo")
        e = schedule.validate_event({"type": "sun"}, OPEN)
        opening = schedule.event_time(e, OPEN, WINTER, oslo, tromso)
        self.assertEqual(opening.date(), WINTER)
        self.assertTrue(11 <= opening.hour <= 12)

    def test_bounds(self):
        sunrise = {"type": "sun", "not_before": "09:00"}
        self.assertEqual(hm(when(sunrise, OPEN, WINTER)), "09:00")
        self.assertEqual(hm(when(sunrise, OPEN, SUMMER)), "09:00")
        self.assertEqual(hm(when({"type": "sun", "not_before": "07:00"}, OPEN, WINTER)), "08:38")
        dusk = {"type": "sun", "sun": "civil", "not_after": "22:00"}
        self.assertEqual(hm(when(dusk, CLOSE, SUMMER)), "22:00")
        self.assertEqual(hm(when(dusk, CLOSE, WINTER)), "17:31")

    def test_daylight_saving(self):
        # 2026-03-29: clocks go forward at 02:00.
        self.assertEqual(when({"type": "time", "at": "07:00"}, OPEN, date(2026, 3, 29)).utcoffset(), timedelta(hours=2))
        self.assertEqual(when({"type": "time", "at": "07:00"}, OPEN, date(2026, 3, 28)).utcoffset(), timedelta(hours=1))


class Jitter(unittest.TestCase):
    def test_stable_and_bounded(self):
        a = schedule.jitter("g1", WINTER, OPEN, 15)
        self.assertEqual(a, schedule.jitter("g1", WINTER, OPEN, 15))
        shifts = {schedule.jitter("g1", WINTER + timedelta(days=i), OPEN, 15) for i in range(60)}
        self.assertGreater(len(shifts), 30)
        self.assertTrue(all(abs(s) <= timedelta(minutes=15) for s in shifts))
        self.assertEqual(schedule.jitter("g1", WINTER, OPEN, 0), timedelta())

    def test_bounds_hold_with_jitter(self):
        g = group({"open": {"type": "time", "at": "07:00", "not_before": "07:00"}}, random=30)
        for i in range(30):
            ev = schedule.day_events(g, WINTER + timedelta(days=i), PARIS, OBS)[0]
            self.assertGreaterEqual(hm(ev.at), "07:00")


class Situations(unittest.TestCase):
    G = group(
        {"open": {"type": "time", "at": "07:00"}, "close": {"type": "sun", "sun": "civil"}},
        {"open": {"type": "time", "at": "09:30", "position": 60}, "close": {"type": "sun", "sun": "civil"}},
    )

    def test_weekend_plan(self):
        sat = date(2026, 12, 19)
        events = schedule.day_events(self.G, sat, PARIS, OBS)
        self.assertEqual([(e.action, hm(e.at), e.position) for e in events], [("open", "09:30", 60), ("close", "17:32", 0)])
        self.assertEqual(hm(schedule.day_events(self.G, WINTER, PARIS, OBS)[0].at), "07:00")

    def test_weekend_falls_back_to_weekday(self):
        g = group({"open": {"type": "time", "at": "07:00"}})
        self.assertEqual(hm(schedule.day_events(g, date(2026, 12, 19), PARIS, OBS)[0].at), "07:00")

    def test_last_and_next(self):
        noon = datetime(2026, 12, 16, 12, 0, tzinfo=PARIS)
        s = schedule.situation(self.G, noon, PARIS, OBS)
        self.assertEqual((s.last.action, hm(s.last.at)), ("open", "07:00"))
        self.assertEqual((s.next.action, hm(s.next.at)), ("close", "17:31"))
        self.assertEqual(s.next_close, s.next)
        self.assertEqual((s.next_open.at.date(), hm(s.next_open.at)), (date(2026, 12, 17), "07:00"))

    def test_friday_night_to_saturday(self):
        night = datetime(2026, 12, 18, 23, 0, tzinfo=PARIS)
        s = schedule.situation(self.G, night, PARIS, OBS)
        self.assertEqual((s.next.action, s.next.at.date(), hm(s.next.at)), ("open", date(2026, 12, 19), "09:30"))

    def test_nothing_planned(self):
        s = schedule.situation(group({}), datetime(2026, 12, 16, 12, 0, tzinfo=PARIS), PARIS, OBS)
        self.assertEqual(s, schedule.Situation(None, None, None, None))


class CapturePositions(unittest.TestCase):
    def test_covers_in_the_mode_are_updated(self):
        out = schedule.capture_positions({"a": 10, "b": 20, "z": 99}, ["a", "c"], {"a": 40, "c": 70, "z": 5})
        self.assertEqual(out, {"a": 40, "b": 20, "z": 99})  # c is not in the mode: it does not enter

    def test_no_cover_of_the_group_in_the_mode(self):
        self.assertEqual(schedule.capture_positions({"z": 99}, ["a", "c"], {"a": 40, "c": 70}), {"z": 99, "a": 40, "c": 70})
        self.assertEqual(schedule.capture_positions({}, ["a"], {"a": 0}), {"a": 0})

    def test_no_fill_leaves_other_groups_out(self):
        mode, now = {"a": 10}, {"a": 40, "b": 70, "c": 5}
        out = schedule.capture_positions(mode, ["a", "b"], now, fill=False)
        out = schedule.capture_positions(out, ["c"], now, fill=False)  # another group: none of its covers is in the mode
        self.assertEqual(out, {"a": 40})

    def test_unknown_position_keeps_the_value(self):
        self.assertEqual(schedule.capture_positions({"a": 10, "b": 20}, ["a", "b"], {"a": None, "b": 50}), {"a": 10, "b": 50})
        self.assertEqual(schedule.capture_positions({}, ["a", "b"], {"a": None, "b": 50}), {"b": 50})


class SunTimes(unittest.TestCase):
    def test_keys(self):
        t = schedule.sun_times(WINTER, PARIS, OBS)
        self.assertEqual(t["sunrise"][11:16], "08:38")
        self.assertEqual(t["civil_dusk"][11:16], "17:31")
        self.assertIsNone(schedule.sun_times(SUMMER, PARIS, OBS)["astronomical_dusk"])


if __name__ == "__main__":
    unittest.main()
