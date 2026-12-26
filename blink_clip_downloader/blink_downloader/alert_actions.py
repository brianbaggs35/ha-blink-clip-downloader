"""The buttons on phone alerts ("Not a threat" and "Mute"), and what they do.

The companion app reports a tapped button by firing Home Assistant's
``mobile_app_notification_action`` event, carrying the button's ``action``
string back verbatim; ``event_watcher.py`` hears it over the WebSocket the
add-on already holds, so nothing reaches the add-on's own port. The action
string names the clip and carries a signature made with a key only this
add-on holds: anyone able to fire an event in Home Assistant could otherwise
mark any clip "not a threat", and feedback is exactly what teaches a camera
to alert less. The mute button is signed the same way, names the camera, and
stops working a day after its alert, so an old event cannot be replayed.
"""

from __future__ import annotations

import hashlib
import hmac
import logging
import secrets
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import TYPE_CHECKING

from .alert_rules import PHONE_MUTE_MINUTES
from .atomic_write import write_atomic
from .log_text import loggable
from .verdict_feedback import record_not_a_threat

if TYPE_CHECKING:
    from .database import ClipDatabase

_LOGGER = logging.getLogger(__name__)

ACTION_PREFIX = "BLINK_NOT_A_THREAT_"
MUTE_PREFIX = "BLINK_MUTE_CAMERA_"
#: How long after an alert its mute button still works.
MUTE_BUTTON_LIFE = timedelta(hours=24)
# Hex characters of the signature kept in the action string: 64 bits is far
# beyond guessing through Home Assistant's event API, and short enough that
# the string stays readable in Home Assistant's event log.
_SIGNATURE_CHARS = 16
_KEY_BYTES = 32
_KEY_FILE = Path("/data/alert_action_key")


class AlertActionSigner:
    """Builds and checks the action strings behind the alert's buttons."""

    def __init__(self, key_file: Path | None = None) -> None:
        # None looks the module default up at call time, so tests can redirect it.
        self._key_file = key_file
        self._key: bytes | None = None

    def _path(self) -> Path:
        return self._key_file if self._key_file is not None else _KEY_FILE

    def _load_key(self) -> bytes:
        """This install's signing key, created on first use (owner-only)."""
        if self._key is not None:
            return self._key
        path = self._path()
        try:
            key = path.read_bytes()
        except FileNotFoundError:
            key = b""
        if len(key) != _KEY_BYTES:
            key = secrets.token_bytes(_KEY_BYTES)
            write_atomic(path, key, mode=0o600)
        self._key = key
        return key

    def _signature(self, clip_id: str) -> str:
        digest = hmac.new(self._load_key(), clip_id.encode(), hashlib.sha256)
        return digest.hexdigest()[:_SIGNATURE_CHARS]

    def action_for(self, clip_id: str) -> str | None:
        """The action string for *clip_id*'s button; None if no key can be made."""
        try:
            return f"{ACTION_PREFIX}{self._signature(clip_id)}_{clip_id}"
        except OSError as exc:
            _LOGGER.warning("Could not create the alert action key: %s", exc)
            return None

    def mute_action_for(self, camera: str, now: datetime | None = None) -> str | None:
        """The action string for *camera*'s mute button; None if it cannot be made."""
        if not camera:
            return None
        sent = int((now or datetime.now(UTC)).timestamp())
        try:
            signature = self._signature(f"mute:{sent}:{camera}")
        except OSError as exc:
            _LOGGER.warning("Could not create the alert action key: %s", exc)
            return None
        return f"{MUTE_PREFIX}{signature}_{sent}_{camera}"

    def camera_to_mute(self, action: str, now: datetime | None = None) -> str | None:
        """The camera a genuine, recent mute button names; None for anything else."""
        if not action.startswith(MUTE_PREFIX):
            return None
        rest = action[len(MUTE_PREFIX) :]
        signature, sep, payload = (
            rest[:_SIGNATURE_CHARS],
            rest[_SIGNATURE_CHARS : _SIGNATURE_CHARS + 1],
            rest[_SIGNATURE_CHARS + 1 :],
        )
        sent, divider, camera = payload.partition("_")
        if sep != "_" or not divider or not camera or not sent.isdecimal():
            return None
        try:
            expected = self._signature(f"mute:{sent}:{camera}")
        except OSError as exc:
            _LOGGER.warning("Could not read the alert action key: %s", exc)
            return None
        # As bytes: compare_digest raises on a str holding non-ASCII text.
        if not hmac.compare_digest(signature.encode(), expected.encode()):
            _LOGGER.warning("Ignored a mute action with a bad signature")
            return None
        age = (now or datetime.now(UTC)).timestamp() - int(sent)
        if age > MUTE_BUTTON_LIFE.total_seconds():
            _LOGGER.info("Ignored a mute button from an alert more than a day old")
            return None
        return camera

    def clip_for(self, action: str) -> str | None:
        """The clip a genuine action string names; None for anything else."""
        if not action.startswith(ACTION_PREFIX):
            return None
        rest = action[len(ACTION_PREFIX) :]
        signature, sep, clip_id = (
            rest[:_SIGNATURE_CHARS],
            rest[_SIGNATURE_CHARS : _SIGNATURE_CHARS + 1],
            rest[_SIGNATURE_CHARS + 1 :],
        )
        if sep != "_" or not clip_id:
            return None
        try:
            expected = self._signature(clip_id)
        except OSError as exc:
            _LOGGER.warning("Could not read the alert action key: %s", exc)
            return None
        # As bytes: compare_digest raises on a str holding non-ASCII text.
        if not hmac.compare_digest(signature.encode(), expected.encode()):
            _LOGGER.warning("Ignored a Not a threat action with a bad signature")
            return None
        return clip_id


class AlertActionHandler:
    """Turns a tapped button into the Library's thumbs-down, or a mute."""

    def __init__(
        self,
        db: ClipDatabase,
        signer: AlertActionSigner,
        mute: Callable[[str, int], None] | None = None,
    ) -> None:
        self._db = db
        self._signer = signer
        self._mute = mute

    def _handle_mute(self, action: str) -> bool:
        camera = self._signer.camera_to_mute(action)
        if camera is None or self._mute is None:
            return False
        try:
            self._mute(camera, PHONE_MUTE_MINUTES)
        except Exception as exc:  # noqa: BLE001
            _LOGGER.warning("Could not mute %s: %s", loggable(camera), exc)
            return False
        return True

    async def handle(self, action: str) -> bool:
        """Act on a genuine action; True when something was saved.

        Never raises: a failure here is logged, since the only thing waiting
        on it is Home Assistant's event stream.
        """
        if action.startswith(MUTE_PREFIX):
            return self._handle_mute(action)
        clip_id = self._signer.clip_for(action)
        if clip_id is None:
            return False
        try:
            saved = await record_not_a_threat(self._db, clip_id)
        except Exception as exc:  # noqa: BLE001
            _LOGGER.warning(
                "Could not record Not a threat for clip %s: %s", clip_id, exc
            )
            return False
        if saved:
            _LOGGER.info("Clip %s marked not a threat from a phone alert", clip_id)
        else:
            _LOGGER.info(
                "Not a threat tapped for clip %s, which has no stored verdict", clip_id
            )
        return saved
