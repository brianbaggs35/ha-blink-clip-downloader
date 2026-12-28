"""Home Assistant WebSocket listener: Blink motion, and taps on alert buttons."""

from __future__ import annotations

import asyncio
import json
import logging
from collections.abc import Awaitable, Callable

import aiohttp

from .ha_motion_sensors import (
    MotionSensor,
    blink_binary_sensors,
    camera_for_entity,
    legacy_camera_name,
    motion_sensors,
)
from .log_text import loggable

_LOGGER = logging.getLogger(__name__)

# Internal HA Supervisor API on the isolated `hassio` Docker network — not
# exposed externally and does not terminate TLS, so ws:// is correct here.
_WS_URL = "ws://supervisor/core/websocket"  # NOSONAR
_RECONNECT_DELAY = 30  # seconds before reconnecting after a drop
# Fired by the companion app when a button on one of its notifications is
# tapped; the button's ``action`` string rides along in the event data.
NOTIFICATION_ACTION_EVENT = "mobile_app_notification_action"
# Either one can change which entities are Blink motion sensors.
ENTITY_REGISTRY_EVENT = "entity_registry_updated"
DEVICE_REGISTRY_EVENT = "device_registry_updated"
# A large home's whole entity registry arrives as one message, well past
# aiohttp's 4 MiB default, which would drop the connection over and over.
_MAX_MESSAGE_BYTES = 64 * 1024 * 1024
_COMMAND_TIMEOUT = 30  # seconds to wait for Home Assistant to answer
_REFRESH_DELAY = 5  # seconds for a burst of registry changes to settle
_RETRY_DELAY = 300  # seconds before asking again after a failed read


class HAEventWatcher:
    """Subscribes to HA state_changed events and fires callbacks on Blink motion.

    When a Blink motion sensor flips to "on", the supplied *on_motion* callback
    is called with the camera's name. Which entities those are comes from Home
    Assistant's entity registry (see ``ha_motion_sensors.py``), read on every
    connection and again when it changes; an entity id shaped
    ``binary_sensor.blink_<camera>_motion`` counts too, whoever made it. Only
    if the registry cannot be read are *list_camera_names* matched against
    entity ids instead.

    When the same entity flips back to "off" (motion cleared), the optional
    *on_motion_cleared* callback is called, enabling a post-motion delayed
    download to capture the clip after Blink has had time to upload it.

    With *on_notification_action*, it also hears the companion app's
    notification buttons (the "Not a threat" button on alerts — see
    ``alert_actions.py``) and passes each tapped action string on. Either
    half can run without the other: *watch_motion* False subscribes to the
    button event alone, so turning off event-driven downloads does not also
    turn off the button.
    """

    def __init__(
        self,
        supervisor_token: str,
        on_motion: Callable[[str], None],
        on_motion_cleared: Callable[[str], None] | None = None,
        event_cameras: list[str] | None = None,
        *,
        watch_motion: bool = True,
        on_notification_action: Callable[[str], Awaitable[object]] | None = None,
        list_camera_names: Callable[[], list[str]] | None = None,
        current_camera_name: Callable[[str], str] | None = None,
    ) -> None:
        self._token = supervisor_token
        self._on_motion = on_motion
        self._on_motion_cleared = on_motion_cleared
        self._watch_motion = watch_motion
        self._on_notification_action = on_notification_action
        self._list_camera_names = list_camera_names
        # What a camera is called today, for a sensor still carrying the name
        # its camera had before a rename.
        self._current_camera_name = current_camera_name
        # The registry's motion sensors, by entity id.
        self._sensors: dict[str, MotionSensor] = {}
        self._registry_unavailable = False
        # How many sensors were last logged, so a reconnect does not repeat it.
        self._reported_sensors: int | None = None
        self._registry_changed = asyncio.Event()
        # Commands sent and not yet answered, by message id.
        self._replies: dict[int, asyncio.Future[object]] = {}
        # Handlers still running; held so they are not garbage-collected
        # mid-flight (the event loop keeps only weak references to tasks).
        self._action_tasks: set[asyncio.Task[object]] = set()
        # Lower-cased set of cameras to watch; empty = all Blink cameras.
        self._event_cameras: set[str] = (
            {c.lower() for c in event_cameras} if event_cameras else set()
        )
        self._running = False
        self._session: aiohttp.ClientSession | None = None
        self._msg_id = 0

    @property
    def has_work(self) -> bool:
        """True when there is anything to subscribe to at all."""
        return self._watch_motion or self._on_notification_action is not None

    # ------------------------------------------------------------------
    # Lifecycle
    # ------------------------------------------------------------------

    async def start(self) -> None:
        """Connect to HA WebSocket and watch for motion events (auto-reconnects)."""
        self._running = True
        _LOGGER.info("HA event watcher starting")

        while self._running:
            try:
                await self._connect_and_watch()
            except asyncio.CancelledError:
                _LOGGER.info("HA event watcher stopped")
                raise
            except Exception as exc:  # noqa: BLE001
                if self._running:
                    _LOGGER.warning("Event watcher disconnected (%s)", exc)

            # _connect_and_watch() can also return normally with no
            # exception at all -- _handle_ws_message() treats an
            # ERROR/CLOSE/CLOSED WebSocket message as a clean break out of
            # its receive loop, which is exactly what happens when HA Core
            # sends a graceful close frame instead of just dropping the TCP
            # connection (routine on a HA Core restart: config reload,
            # add-on update, automation edit -- not a rare edge case). The
            # backoff below must apply to *that* path too, or it busy-loops
            # full reconnect+auth handshakes against the Supervisor with no
            # delay at all until a real exception eventually interrupts it.
            if self._running:
                _LOGGER.warning("Reconnecting to HA WebSocket in %ds", _RECONNECT_DELAY)
                await asyncio.sleep(_RECONNECT_DELAY)

        _LOGGER.info("HA event watcher stopped")

    async def stop(self) -> None:
        """Stop the event watcher."""
        self._running = False
        if self._session and not self._session.closed:
            await self._session.close()

    def rename_camera(self, old_name: str, new_name: str) -> None:
        """Keep the optional event-camera allowlist aligned with Blink names."""
        old_lower = old_name.lower()
        if old_lower in self._event_cameras:
            self._event_cameras.remove(old_lower)
            self._event_cameras.add(new_name.lower())

    # ------------------------------------------------------------------
    # Internal: WebSocket session
    # ------------------------------------------------------------------

    async def _connect_and_watch(self) -> None:
        if self._session is None or self._session.closed:
            self._session = aiohttp.ClientSession()

        async with self._session.ws_connect(
            _WS_URL,
            heartbeat=30,
            max_msg_size=_MAX_MESSAGE_BYTES,
        ) as ws:
            _LOGGER.debug("WebSocket connected to %s", _WS_URL)

            # Step 1: receive auth_required.
            raw = await ws.receive_json()
            if raw.get("type") != "auth_required":
                raise ValueError(f"Expected auth_required, got: {raw.get('type')}")

            # Step 2: authenticate.
            await ws.send_json({"type": "auth", "access_token": self._token})
            raw = await ws.receive_json()
            if raw.get("type") != "auth_ok":
                raise ValueError(f"HA WebSocket auth failed: {raw}")

            # Step 3: subscribe.
            for event_type in self._event_types():
                _LOGGER.info(
                    "HA WebSocket authenticated; subscribing to %s", event_type
                )
                self._msg_id += 1
                await ws.send_json(
                    {
                        "id": self._msg_id,
                        "type": "subscribe_events",
                        "event_type": event_type,
                    }
                )

            # Step 4: consume events, reading the registry alongside: its
            # answers arrive on this same stream.
            registry = (
                asyncio.create_task(self._keep_sensors_current(ws))
                if self._watch_motion
                else None
            )
            try:
                async for msg in ws:
                    if not self._running or self._handle_ws_message(msg):
                        break
            finally:
                if registry is not None:
                    registry.cancel()
                    # wait() rather than await: the task's own cancellation
                    # must not look like this one's.
                    await asyncio.wait([registry])

    def _handle_ws_message(self, msg: aiohttp.WSMessage) -> bool:
        """Process one WebSocket message. Returns True if the connection should close."""
        if msg.type == aiohttp.WSMsgType.TEXT:
            try:
                data = json.loads(msg.data)
            except json.JSONDecodeError:
                return False
            if data.get("type") == "result":
                self._handle_result(data)
            elif data.get("type") == "event":
                event = data.get("event", {})
                event_type = event.get("event_type")
                if event_type == NOTIFICATION_ACTION_EVENT:
                    self._handle_notification_action(event)
                elif event_type in (ENTITY_REGISTRY_EVENT, DEVICE_REGISTRY_EVENT):
                    self._handle_registry_changed(event)
                else:
                    self._handle_state_changed(event)
            return False
        if msg.type in (
            aiohttp.WSMsgType.ERROR,
            aiohttp.WSMsgType.CLOSE,
            aiohttp.WSMsgType.CLOSED,
        ):
            _LOGGER.debug("WebSocket closed (type=%s)", msg.type)
            return True
        return False

    def _event_types(self) -> list[str]:
        """The events this watcher subscribes to, per what it was asked to do."""
        types = (
            ["state_changed", ENTITY_REGISTRY_EVENT, DEVICE_REGISTRY_EVENT]
            if self._watch_motion
            else []
        )
        if self._on_notification_action is not None:
            types.append(NOTIFICATION_ACTION_EVENT)
        return types

    # ------------------------------------------------------------------
    # Internal: which entities are Blink motion sensors
    # ------------------------------------------------------------------

    async def _keep_sensors_current(self, ws: aiohttp.ClientWebSocketResponse) -> None:
        """Read the registry now, and again after anything relevant changes."""
        while True:
            self._registry_changed.clear()
            retry_after: float | None = None
            try:
                await self._load_sensors(ws)
            except Exception as exc:  # noqa: BLE001
                # Sensors read earlier are kept. Matching by camera name is
                # only for when there have never been any to keep.
                self._registry_unavailable = self._reported_sensors is None
                retry_after = _RETRY_DELAY
                _LOGGER.warning(
                    "Could not read Home Assistant's entity registry (%s); %s",
                    loggable(exc) or type(exc).__name__,
                    "matching motion sensors by camera name meanwhile"
                    if self._registry_unavailable
                    else "keeping the motion sensors read before",
                )
            try:
                await asyncio.wait_for(self._registry_changed.wait(), retry_after)
            except TimeoutError:
                continue
            await asyncio.sleep(_REFRESH_DELAY)

    async def _load_sensors(self, ws: aiohttp.ClientWebSocketResponse) -> None:
        candidates = blink_binary_sensors(
            await self._command(ws, "config/entity_registry/list")
        )
        sensors: dict[str, MotionSensor] = {}
        if candidates:
            details = await self._command(
                ws, "config/entity_registry/get_entries", entity_ids=list(candidates)
            )
            devices = await self._command(ws, "config/device_registry/list")
            sensors = motion_sensors(candidates, details, devices)
        self._sensors = sensors
        self._registry_unavailable = False
        self._report_sensors()

    def _report_sensors(self) -> None:
        """Log how many motion sensors are watched, when that changes."""
        count = len(self._sensors)
        if count == self._reported_sensors:
            return
        self._reported_sensors = count
        if count == 0:
            _LOGGER.warning(
                "No Blink motion sensors found in Home Assistant, so motion will "
                "not start a fast poll. Add Home Assistant's Blink integration "
                "and enable its motion sensors, or turn watch_ha_events off"
            )
            return
        cameras = sorted({s.camera_names[0] for s in self._sensors.values()})
        _LOGGER.info(
            "Watching %d Blink motion sensor(s) in Home Assistant: %s",
            count,
            loggable(", ".join(cameras)),
        )

    async def _command(
        self, ws: aiohttp.ClientWebSocketResponse, command: str, **fields: object
    ) -> object:
        """Send one WebSocket command and return its result."""
        self._msg_id += 1
        msg_id = self._msg_id
        reply: asyncio.Future[object] = asyncio.get_running_loop().create_future()
        self._replies[msg_id] = reply
        try:
            await ws.send_json({"id": msg_id, "type": command, **fields})
            return await asyncio.wait_for(reply, _COMMAND_TIMEOUT)
        finally:
            self._replies.pop(msg_id, None)

    def _handle_result(self, data: dict) -> None:
        reply = self._replies.get(data.get("id", 0))
        if reply is None or reply.done():
            return  # the answer to a subscription, or too late
        if data.get("success"):
            reply.set_result(data.get("result"))
            return
        error = data.get("error") or {}
        reply.set_exception(RuntimeError(error.get("message") or "command failed"))

    def _handle_registry_changed(self, event: dict) -> None:
        """Read the registry again if this change could matter to us."""
        data = event.get("data") or {}
        if event.get("event_type") == DEVICE_REGISTRY_EVENT:
            watched = {sensor.device_id for sensor in self._sensors.values()}
            relevant = data.get("device_id") in watched
        else:
            relevant = any(
                str(data.get(key) or "").startswith("binary_sensor.")
                for key in ("entity_id", "old_entity_id")
            )
        if relevant:
            self._registry_changed.set()

    def _camera_names_for(self, entity_id: str) -> tuple[str, ...]:
        """The names of the camera *entity_id* senses motion for, if any."""
        sensor = self._sensors.get(entity_id)
        if sensor is not None:
            return sensor.camera_names
        name = legacy_camera_name(entity_id)
        if name is None and self._registry_unavailable and self._list_camera_names:
            name = camera_for_entity(entity_id, self._list_camera_names())
        return (name,) if name is not None else ()

    # ------------------------------------------------------------------
    # Internal: event parsing
    # ------------------------------------------------------------------

    def _handle_notification_action(self, event: dict) -> None:
        """Hand a tapped button's action string to its handler, off this loop.

        Run as a task so a slow database write never holds up the event
        stream — motion events arriving meanwhile still trigger fast polls.
        """
        handler = self._on_notification_action
        action = (event.get("data") or {}).get("action")
        if handler is None or not isinstance(action, str) or not action:
            return
        task: asyncio.Task[object] = asyncio.ensure_future(handler(action))
        self._action_tasks.add(task)
        task.add_done_callback(self._action_done)

    def _action_done(self, task: asyncio.Task[object]) -> None:
        self._action_tasks.discard(task)
        if not task.cancelled() and task.exception() is not None:
            _LOGGER.warning(
                "Handling a notification action failed: %s", task.exception()
            )

    def _handle_state_changed(self, event: dict) -> None:
        if event.get("event_type") != "state_changed":
            return

        data = event.get("data", {})
        entity_id: str = data.get("entity_id", "")
        new_state: dict = data.get("new_state") or {}

        names = self._camera_names_for(entity_id)
        if not names:
            return
        if self._current_camera_name is not None:
            names = (*map(self._current_camera_name, names), *names)
        camera_name = names[0]

        # A list written before 6.3.0 may name the camera as the old entity id
        # spells it ("kid s room"), which the registry's own name never matches.
        listed_as = (*names, legacy_camera_name(entity_id) or "")
        if self._event_cameras and self._event_cameras.isdisjoint(
            name.lower() for name in listed_as
        ):
            _LOGGER.debug(
                "Ignoring motion on %r (not in event_cameras whitelist)", camera_name
            )
            return

        state = new_state.get("state", "")
        if state == "on":
            _LOGGER.info(
                "Motion detected on Blink camera %r — triggering fast poll", camera_name
            )
            self._on_motion(camera_name)
        elif state == "off" and self._on_motion_cleared is not None:
            _LOGGER.info(
                "Motion cleared on Blink camera %r — scheduling post-motion download",
                camera_name,
            )
            self._on_motion_cleared(camera_name)
