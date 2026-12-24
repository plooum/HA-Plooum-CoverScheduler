# Plooum Cover Scheduler

*[Version française](README.fr.md)*

Opens and closes **groups of covers** (roller shutters, blinds…) of Home Assistant at a time of day or with the **sun**.

- A **group** drives one or more covers, a room or a floor for instance.
- It **opens** and **closes** at a fixed time, or when the sun crosses an elevation: sunrise / sunset, the end of the civil, nautical or astronomical twilight (*pitch dark*), or any angle. An offset and bounds (*not before 07:30*, *not after 22:00*) fine-tune it.
- Each event moves the covers to a **position** (100 to open and 0 to close by default; 50 for a half-open bedroom). A cover can have its own position, such as a shutter that stops at 15 % to let the cats through.
- **Extra events**: a plan can have more than one opening and closing, for a shutter half-closed at dusk to let the cats in, then closed at 23:00.
- **Modes** (0.4.0): a named set of cover positions (*Night*, *Away*…), shared by every group or only by some. An event can apply a mode instead of a position, and a mode can be applied by hand.
- **Away** (0.7.0): a mode can have a second set of positions for when nobody is home. One switch for the whole house moves the covers from one version to the other.
- An extra event can also **force**: it moves the covers to its position whichever way, raising or lowering.
- The **weekend** can have its own plan.
- A cover held by an **open door** (a French window) is not lowered: it closes when the door does.

Groups are edited in the **cover schedule card** of [HA-Plooum-Cards](https://github.com/plooum/HA-Plooum-Cards) (coming soon).

## Installation

1. HACS → Integrations → ⋮ → Custom repositories → `https://github.com/plooum/HA-Plooum-CoverScheduler`, category *Integration*. Install **Plooum Cover Scheduler** and restart Home Assistant.
2. Settings → Devices & services → Add integration → **Plooum Cover Scheduler**. There is nothing to set.

The sun's times use the location and time zone of Home Assistant (Settings → System → General).

## Entities

Each group is a device with:

| Entity | Role |
| :--- | :--- |
| `switch.<group>_automation` | turns the group's automation on or off; off, its covers are left alone. Attributes: `state` (the last event, `open` or `close`), `pending` (covers that have not moved yet, and why: `door`, `unavailable`) |
| `sensor.<group>_next_opening` | when the group opens next (attribute `position`) |
| `sensor.<group>_next_closing` | when the group closes next (attribute `position`) |
| `button.<group>_open_now` / `button.<group>_close_now` | opens or closes the group now, to today's positions |

Each mode is a device named `Mode <name>` with `button.mode_<name>_apply`, which applies the mode (forcing).

The house has a `Cover scheduler` device with one switch, `switch.cover_scheduler_away` (its id follows Home Assistant's language when it is created): on while nobody is home.

```yaml
# Away as soon as everybody left
triggers:
  - trigger: state
    entity_id: zone.home
    to: "0"
actions:
  - action: switch.turn_on
    target:
      entity_id: switch.cover_scheduler_away
```

## Actions

| Action | Data |
| :--- | :--- |
| `plooum_cover_scheduler.run` | `group`: name of the group, `action`: `open` or `close` |
| `plooum_cover_scheduler.capture_mode` | `mode`: name or id of the mode, `group` (optional): one group of the mode, or a list of them. Saves the current positions of covers in the mode. Without `group`, only the covers the mode already mentions (a completely empty mode takes all those of its groups); with `group`, the covers of those groups it already mentions, or all of them if it mentions none. An unavailable cover keeps its value |
| `plooum_cover_scheduler.apply_mode` | `mode`: name or id of the mode, `group` (optional): one group of the mode, or a list of them, `direction` (optional): `open`, `close` or `force` (default) |

```yaml
# Close the ground floor when the alarm is set
action: plooum_cover_scheduler.run
data:
  group: Ground floor
  action: close
```

```yaml
# A button card: a tap applies the "Evening" mode, a long press saves the current
# positions of the ground floor and bedroom covers in it (after a confirmation)
type: custom:ha-plooum-button-card
name: Evening
tap_action:
  action: perform-action
  perform_action: plooum_cover_scheduler.apply_mode
  data:
    mode: Evening
    group:
      - Ground floor
      - Bedroom
hold_action:
  action: perform-action
  perform_action: plooum_cover_scheduler.capture_mode
  data:
    mode: Evening
    group:
      - Ground floor
      - Bedroom
  confirmation: true
```

## How it behaves

- The covers move **only at the events**. A cover moved by hand stays where it is until the next event; saving a group or turning it on moves nothing.
- **An opening never lowers a cover, a closing never raises one**: a cover already more open than the opening's position (or more closed than the closing's) stays where it is. A shutter closed by hand before a half-closing at dusk stays closed. The same goes for the *open now* / *close now* buttons and the `run` action.
- **Extra events** (0.3.0): up to 8 per plan, each an opening or a closing with its own time or sun event, bounds and position. They follow the same rules; the own position of a cover applies to the plan's main opening and closing only. The next opening and closing sensors include them.
- **Forcing** (0.4.0): an extra `force` event, and a mode applied by hand (button, action, default direction), move a cover to its position whichever way. With the sun, a `force` event has a `sun_direction`, `rising` or `setting` (default). Next opening / closing sensors count only `open` and `close` events.
- **Modes** (0.4.0): up to 20, each with a unique name and positions for the covers of its groups; a cover a mode does not mention is not moved by it. An event with a mode ignores its own position. A mode cannot be deleted, nor taken away from a group, while an event of that group applies it. When a group loses a cover or is deleted, modes forget it. Doors hold back a cover that would be lowered, forced or not.
- **Away** (0.7.0): while away is on, everything that applies a mode (an event, the button, the action) uses its away version if it has one, else its standard one. A cover the away version does not mention is not moved by it. Turning away on or off moves the covers at once to the other version of the last mode applied to their group, whichever way, doors respected; not those moved by hand since (more than 3 % from where the scheduler left them), nor the groups whose automation is off or whose last event was a plain position. Saving a mode moves nothing. `capture_mode` saves in the version in force. Away and the last mode applied survive a restart.
- **Sun events**: opening follows the rising sun, closing the setting sun. Sunrise and sunset are when the top of the sun crosses the horizon; the twilights end (or start) when the sun is 6° (civil: lights needed), 12° (nautical) or 18° (astronomical: pitch dark) below it. When the sun does not reach the elevation that day (no astronomical night in June in northern France), the event happens when it comes closest: at solar midnight (about 01:50 in Paris in June). Set a *not after* bound to avoid that.
- The offset (± minutes) applies to sun events, then the bounds.
- **Random shift** (± up to 60 minutes, per group): the events move a little every day, for a lived-in house when you are away. The next times shown already include it.
- **Stagger** (seconds, per group): the covers of a group move one after the other.
- **Doors**: a cover can be tied to door sensors (`binary_sensor`, `input_boolean`, open when *on*). While one is open, the cover is not lowered (raising it is never held back); it moves as soon as the doors close, until the next event.
- A cover that is **unavailable** at an event moves as soon as it comes back, until the next event.
- **Position of a cover**: optional, for the opening, the closing or both; it replaces the event's position for that cover, on weekdays and on the weekend.
- Covers without a position open for any position above 0 and close at 0.
- **After a restart**, an event missed by less than 30 minutes is applied; older ones are not.
- Times follow Home Assistant's time zone.

## Developers

The card talks to the engine through the websocket API described in [docs/CONCEPTION.md](docs/CONCEPTION.md) (French). Tests: `python -m unittest discover tests` (needs `astral`, shipped with Home Assistant). The development Home Assistant of [HA-Plooum-Cards](https://github.com/plooum/HA-Plooum-Cards) links this integration from a checkout next to it and creates two test groups.
