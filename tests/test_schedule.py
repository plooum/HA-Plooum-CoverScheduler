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
        self.assertEqual(schedule.validate_event({}, OPEN), {"type": "none", "position": 100})
        e = schedule.validate_event({"type": "sun"}, CLOSE)
        self.assertEqual(e, {"type": "sun", "position": 0, "sun": "horizon", "offset": 0, "not_before": None, "not_after": None})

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


class SunTimes(unittest.TestCase):
    def test_keys(self):
        t = schedule.sun_times(WINTER, PARIS, OBS)
        self.assertEqual(t["sunrise"][11:16], "08:38")
        self.assertEqual(t["civil_dusk"][11:16], "17:31")
        self.assertIsNone(schedule.sun_times(SUMMER, PARIS, OBS)["astronomical_dusk"])


if __name__ == "__main__":
    unittest.main()
