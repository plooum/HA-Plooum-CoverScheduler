"""Websocket API of the cover schedule card: read, subscribe to and change the groups."""

from __future__ import annotations

from typing import Any

import voluptuous as vol

from homeassistant.components import websocket_api
from homeassistant.core import HomeAssistant, callback
from homeassistant.exceptions import HomeAssistantError

from .const import DOMAIN
from .schedule import ACTIONS

PREFIX = f"{DOMAIN}/"


@callback
def async_register(hass: HomeAssistant) -> None:
    for command in (ws_get, ws_subscribe, ws_save_group, ws_delete_group, ws_run, ws_preview):
        websocket_api.async_register_command(hass, command)


def _scheduler(hass: HomeAssistant):
    from . import get_scheduler  # noqa: PLC0415 (circular)

    return get_scheduler(hass)


def _snapshot(hass: HomeAssistant) -> dict[str, Any]:
    scheduler = _scheduler(hass)
    return {"config": scheduler.config(), "status": scheduler.status()}


def _run(connection: websocket_api.ActiveConnection, msg: dict[str, Any], action) -> None:
    try:
        result = action()
    except ValueError as err:
        connection.send_error(msg["id"], websocket_api.ERR_INVALID_FORMAT, str(err))
    except HomeAssistantError as err:
        connection.send_error(msg["id"], websocket_api.ERR_NOT_FOUND, str(err))
    else:
        connection.send_result(msg["id"], result)


@websocket_api.websocket_command({vol.Required("type"): PREFIX + "get"})
@callback
def ws_get(hass: HomeAssistant, connection: websocket_api.ActiveConnection, msg: dict[str, Any]) -> None:
    _run(connection, msg, lambda: _snapshot(hass))


@websocket_api.websocket_command({vol.Required("type"): PREFIX + "subscribe"})
@callback
def ws_subscribe(hass: HomeAssistant, connection: websocket_api.ActiveConnection, msg: dict[str, Any]) -> None:
    try:
        scheduler = _scheduler(hass)
    except HomeAssistantError as err:
        connection.send_error(msg["id"], websocket_api.ERR_NOT_FOUND, str(err))
        return

    @callback
    def forward() -> None:
        connection.send_message(websocket_api.event_message(msg["id"], _snapshot(hass)))

    connection.subscriptions[msg["id"]] = scheduler.async_add_listener(forward)
    connection.send_result(msg["id"])
    forward()


# Events and plans are checked by schedule.validate_event / validate_plan.
_GROUP = vol.Schema(
    {
        vol.Optional("id"): vol.Any(None, str),
        vol.Required("name"): str,
        vol.Optional("covers", default=list): [str],
        vol.Optional("enabled", default=True): bool,
        vol.Optional("weekday"): vol.Any(None, dict),
        vol.Optional("weekend"): vol.Any(None, dict),
        vol.Optional("doors", default=dict): {str: [str]},
        vol.Optional("positions", default=dict): {str: {str: vol.Any(None, vol.Coerce(int))}},
        vol.Optional("stagger", default=0): vol.Coerce(int),
        vol.Optional("random", default=0): vol.Coerce(int),
    }
)


@websocket_api.websocket_command({vol.Required("type"): PREFIX + "group/save", vol.Required("group"): _GROUP})
@callback
def ws_save_group(hass: HomeAssistant, connection: websocket_api.ActiveConnection, msg: dict[str, Any]) -> None:
    _run(connection, msg, lambda: _scheduler(hass).save_group(msg["group"]))


@websocket_api.websocket_command({vol.Required("type"): PREFIX + "group/delete", vol.Required("group_id"): str})
@callback
def ws_delete_group(hass: HomeAssistant, connection: websocket_api.ActiveConnection, msg: dict[str, Any]) -> None:
    _run(connection, msg, lambda: _scheduler(hass).delete_group(msg["group_id"]))


@websocket_api.websocket_command(
    {vol.Required("type"): PREFIX + "group/run", vol.Required("group_id"): str, vol.Required("action"): vol.In(ACTIONS)}
)
@callback
def ws_run(hass: HomeAssistant, connection: websocket_api.ActiveConnection, msg: dict[str, Any]) -> None:
    _run(connection, msg, lambda: _scheduler(hass).run_now(msg["group_id"], msg["action"]))


@websocket_api.websocket_command(
    {
        vol.Required("type"): PREFIX + "preview",
        vol.Required("group"): _GROUP.extend({vol.Optional("name"): str}),
        vol.Optional("days", default=7): vol.All(vol.Coerce(int), vol.Range(min=1, max=31)),
    }
)
@callback
def ws_preview(hass: HomeAssistant, connection: websocket_api.ActiveConnection, msg: dict[str, Any]) -> None:
    _run(connection, msg, lambda: _scheduler(hass).preview(msg["group"], msg["days"]))
