"""Constants of Plooum Cover Scheduler."""

from __future__ import annotations

from datetime import timedelta

DOMAIN = "plooum_cover_scheduler"
ENTRY_TITLE = "Plooum Cover Scheduler"

STORAGE_KEY = DOMAIN
STORAGE_VERSION = 1

# After a restart, an event missed by less than this is still applied.
CATCH_UP = timedelta(minutes=30)

SIGNAL_GROUP_ADDED = f"{DOMAIN}_group_added"
SIGNAL_MODE_ADDED = f"{DOMAIN}_mode_added"

# The device of the house-wide entities (the away switch).
HOUSE_ID = "house"

ATTR_GROUP = "group"
ATTR_ACTION = "action"
ATTR_MODE = "mode"
ATTR_DIRECTION = "direction"
SERVICE_RUN = "run"
SERVICE_APPLY_MODE = "apply_mode"
SERVICE_CAPTURE_MODE = "capture_mode"

# (platform, unique_id suffix / translation key) of each group's entities
GROUP_ENTITIES = (
    ("switch", "automation"),
    ("sensor", "next_open"),
    ("sensor", "next_close"),
    ("button", "open_now"),
    ("button", "close_now"),
)

# (platform, unique_id suffix / translation key) of each mode's entities (unique_id: mode_<id>_<key>)
MODE_ENTITIES = (("button", "apply"),)
