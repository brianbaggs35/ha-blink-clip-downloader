"""Google Drive backup client — OAuth device flow + resumable upload/list/delete.

Thin ``aiohttp``-based client, no ``google-api-python-client``/``google-auth``
dependency — this add-on is deliberately dependency-lean (see the base image
size discussion around the optional CV pipeline) and the REST surface needed
here (device auth, resumable upload, list/create folder, trash-delete, quota)
is small enough to implement directly. Mirrors the lazy-session/``close()``
shape every other HTTP-calling module in this package uses (see
``analyzer/ollama_provider.py``'s ``ClipAnalyzer``).

Because this add-on runs behind Home Assistant ingress (no fixed,
pre-registerable redirect URL), the connection flow is Google's OAuth 2.0
**Device Flow** ("TVs and Limited Input devices") rather than a redirect-based
sign-in: the user is shown a short code and a URL, completes sign-in on any
device, and this client polls for the resulting token.
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Literal

import aiofiles
import aiohttp

from .gdrive_rules import CleanupRules
from .log_text import loggable

_LOGGER = logging.getLogger(__name__)

_DEVICE_CODE_URL = "https://oauth2.googleapis.com/device/code"
# The OAuth endpoint URL trips bandit's hardcoded-password check purely
# because the constant's name contains "TOKEN" — it is a URL, not a secret.
_TOKEN_URL = "https://oauth2.googleapis.com/token"  # nosec B105
_REVOKE_URL = "https://oauth2.googleapis.com/revoke"
_DRIVE_API = "https://www.googleapis.com/drive/v3"
_DRIVE_UPLOAD_API = "https://www.googleapis.com/upload/drive/v3/files"

# drive.file only: per-file access to files/folders this app itself creates
# or that the user opens through the app. A broader scope like
# drive.readonly was tried once (to let the folder picker list *all* of the
# user's existing Drive folders, not just ones the app created) and had to
# be reverted — Google's device-flow/limited-input-device OAuth consent
# screen (what this add-on uses, being a TV-like non-browser client) blocks
# sensitive/restricted scopes such as drive.readonly outright, so it broke
# the ability to connect at all. Do not add any scope back without
# confirming it's allowed on that consent flow first, not just doable in a
# browser-based OAuth flow. Everything in this module (browsing folders,
# creating date/camera subfolders, uploads) works within drive.file alone
# because it only ever touches folders the app itself created or that were
# explicitly selected via this app's own folder browser.
_SCOPE = "https://www.googleapis.com/auth/drive.file"

_FOLDER_MIME_TYPE = "application/vnd.google-apps.folder"

# Credentials persisted the same way as Blink's own OAuth token
# (downloader.py's AUTH_FILE/_persist_auth) — atomic tmp+rename, not the
# plain-write convention used for user-editable settings files like
# camera_configs.json. Losing this file mid-write bricks the connection the
# same way losing AUTH_FILE would, so it gets the same care.
CREDENTIALS_FILE = Path("/data/google_drive_credentials.json")

# The OAuth client id/secret (a one-time Google Cloud registration the admin
# does themselves) and the backup policy — both user-editable from the
# Storage tab, so this uses the same plain-write convention as
# vehicle_settings.json/camera_configs.json (Convention B), not the atomic
# convention above: this is an ordinary edited-via-a-form settings file, not
# an opaque bearer token that bricks the connection if a write is lost.
SETTINGS_FILE = Path("/data/google_drive_settings.json")


def _write_private(path: Path, text: str) -> None:
    """Write *text* to *path* atomically, readable by its owner only.

    A temp file is written and renamed over the target, so a crash mid-write
    cannot leave a truncated file (os.replace() is atomic on one filesystem),
    and it is created 0600 so the OAuth client secret and tokens never exist
    with the default, wider mode, even briefly.
    """
    tmp_path = path.with_suffix(path.suffix + ".tmp")
    fd = os.open(tmp_path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as handle:
        handle.write(text)
    os.chmod(tmp_path, 0o600)  # an older .tmp left by a crash keeps its mode
    os.replace(tmp_path, path)


_BACKUP_POLICIES = {"archived_only", "all_clips"}

_HTTP_TIMEOUT = aiohttp.ClientTimeout(total=30)
# Clip uploads can be large and links slow — a much longer budget than the
# small metadata calls above.
_UPLOAD_TIMEOUT = aiohttp.ClientTimeout(total=1800)
_QUOTA_CACHE_SECONDS = 60
# A listing longer than this many pages of 1,000 is not read to the end.
_MAX_LIST_PAGES = 200

_JSON_ERRORS = (
    aiohttp.ClientError,
    asyncio.TimeoutError,
    OSError,
    json.JSONDecodeError,
)
_HTTP_ERRORS = (aiohttp.ClientError, asyncio.TimeoutError, OSError)
# A request that failed for one of these may well work later: the network, or a
# reply cut short or replaced on the way. Any other OSError is a local one.
_TEMPORARY_ERRORS = (
    aiohttp.ClientError,
    asyncio.TimeoutError,
    ConnectionError,
    json.JSONDecodeError,
)

PollStatus = Literal["pending", "slow_down", "success", "expired", "denied", "error"]

# What one attempt to trade the refresh token for a new access token came to:
# ``revoked`` is Google's ``invalid_grant`` (RFC 6749 section 5.2: the grant is
# invalid, expired or revoked); ``failed`` is anything that says nothing about
# the grant itself, such as a network error or a Google outage.
RefreshOutcome = Literal["ok", "revoked", "failed"]


def is_temporary_error(exc: BaseException) -> bool:
    """Whether *exc* says nothing about the file, so trying later may work."""
    return isinstance(exc, _TEMPORARY_ERRORS)


@dataclass
class DeviceFlowInfo:
    device_code: str
    user_code: str
    verification_url: str
    expires_in: int
    interval: int


@dataclass
class TokenPollResult:
    status: PollStatus
    message: str = ""


@dataclass
class DriveQuota:
    limit: int | None  # None means unlimited (Google Workspace accounts)
    usage: int
    usage_in_drive: int


@dataclass
class DriveFolder:
    id: str
    name: str
    modified_time: str = ""


class GDriveClient:
    """Google Drive backup client (device-flow OAuth + resumable upload).

    ``connected``/``rate_limited``/``quota_exceeded`` are plain instance
    attributes rather than computed properties — kept simple since nothing
    here needs property indirection, and so a ``MagicMock(spec=GDriveClient)``
    in tests can have them set directly, exactly like every other provider
    mock in this codebase (see ``test_analysis_queue.py``'s
    ``_make_analyzer_mock()`` explicitly overriding ``.rate_limited``).
    """

    def __init__(self) -> None:
        self._client_id = ""
        self._client_secret = ""  # nosec B105
        self.backup_policy = "archived_only"
        # Stops the upload queue without tearing down the connection. The
        # only way to stop uploading used to be Disconnect, which throws
        # away the OAuth tokens and the chosen backup folder with it — far
        # too blunt for "hold off until I've cleared some space in Drive".
        self.uploads_paused = False
        # Why, when the queue paused itself rather than the user doing it
        # (see GDriveUploadQueue._pause_for_quota). Empty for a pause the
        # user chose, which needs no explaining back to them.
        self.pause_reason = ""
        # How long backups are kept and how much they may use. Both are off
        # until someone sets them on the Storage tab.
        self.cleanup_rules = CleanupRules()
        self._session: aiohttp.ClientSession | None = None

        self.connected = False
        # Google rejected the saved sign-in (``invalid_grant``), so uploads
        # are stopped, but the refresh token, the account and the chosen
        # backup folder are all kept. Deleting them on the first rejection
        # made a transient refusal as costly as a revoked one: a new sign-in
        # and the folder picked all over again. ``reconnect()`` tries the
        # saved sign-in again, and a fresh sign-in clears the flag.
        self.needs_reauthorization = False
        self.rate_limited = False
        self.quota_exceeded = False
        # What the upload queue reads after a failed attempt (see
        # begin_attempt): whether trying again later may work, and what went
        # wrong. A temporary failure is never un-noted by a later call, since
        # one wrongly read as permanent is a clip that is never retried.
        self.temporary_failure = False
        self.upload_error = ""

        self._access_token = ""  # nosec B105
        self._refresh_token = ""  # nosec B105
        self._expires_at = 0.0
        self._account_email = ""
        self._folder_id = ""
        self._folder_name = ""

        self._quota_cache: DriveQuota | None = None
        self._quota_cached_at = 0.0

        # get_or_create_folder_path()'s memo: "<parent_id>/<child name>" ->
        # child folder id. Uploading many clips that share the same date/
        # camera subfolder (the common case — a whole batch from one day)
        # would otherwise re-list-or-create the same folders on every
        # single upload; this makes every one after the first a cache hit.
        self._subfolder_cache: dict[str, str] = {}

        self._load_settings()
        self._load_credentials()

    # ------------------------------------------------------------------
    # Lifecycle
    # ------------------------------------------------------------------

    def _get_session(self) -> aiohttp.ClientSession:
        if self._session is None or self._session.closed:
            self._session = aiohttp.ClientSession()
        return self._session

    async def close(self) -> None:
        if self._session and not self._session.closed:
            await self._session.close()

    # ------------------------------------------------------------------
    # Credential persistence
    # ------------------------------------------------------------------

    def _load_credentials(self) -> None:
        if not CREDENTIALS_FILE.exists():
            return
        try:
            data = json.loads(CREDENTIALS_FILE.read_text(encoding="utf-8"))
            self._access_token = str(data.get("access_token", ""))
            self._refresh_token = str(data.get("refresh_token", ""))
            self._expires_at = float(data.get("expires_at", 0) or 0)
            self._account_email = str(data.get("account_email", ""))
            self._folder_id = str(data.get("folder_id", ""))
            self._folder_name = str(data.get("folder_name", ""))
            self.needs_reauthorization = bool(data.get("needs_reauthorization", False))
            self.connected = (
                bool(self._refresh_token) and not self.needs_reauthorization
            )
        except Exception as exc:  # noqa: BLE001
            _LOGGER.warning("Could not load Google Drive credentials: %s", exc)

    def _persist_credentials(self) -> None:
        data = {
            "access_token": self._access_token,
            "refresh_token": self._refresh_token,
            "expires_at": self._expires_at,
            "account_email": self._account_email,
            "folder_id": self._folder_id,
            "folder_name": self._folder_name,
            "needs_reauthorization": self.needs_reauthorization,
        }
        try:
            # Atomic and owner-only; same convention as downloader.py's
            # _persist_auth()/AUTH_FILE.
            _write_private(CREDENTIALS_FILE, json.dumps(data, indent=2))
        except OSError as exc:
            _LOGGER.warning("Could not persist Google Drive credentials: %s", exc)

    def _clear_credentials(self) -> None:
        self._access_token = ""  # nosec B105
        self._refresh_token = ""  # nosec B105
        self._expires_at = 0.0
        self._account_email = ""
        self._folder_id = ""
        self._folder_name = ""
        self.connected = False
        self.needs_reauthorization = False
        CREDENTIALS_FILE.unlink(missing_ok=True)

    def _auth_headers(self) -> dict[str, str]:
        return {"Authorization": f"Bearer {self._access_token}"}

    # ------------------------------------------------------------------
    # Settings (OAuth client id/secret + backup policy — edited from the
    # Storage tab, not config.yaml; see media_server/storage.py's
    # _handle_gdrive_settings_get/_put)
    # ------------------------------------------------------------------

    def _load_settings(self) -> None:
        if not SETTINGS_FILE.exists():
            return
        try:
            data = json.loads(SETTINGS_FILE.read_text(encoding="utf-8"))
            self._client_id = str(data.get("client_id", ""))
            self._client_secret = str(data.get("client_secret", ""))
            policy = str(data.get("backup_policy", "archived_only") or "archived_only")
            self.backup_policy = (
                policy if policy in _BACKUP_POLICIES else "archived_only"
            )
            self.uploads_paused = bool(data.get("uploads_paused", False))
            self.pause_reason = str(data.get("pause_reason", "") or "")
            self.cleanup_rules = CleanupRules.from_mapping(data)
        except Exception as exc:  # noqa: BLE001
            _LOGGER.warning("Could not load Google Drive settings: %s", exc)

    def set_settings(
        self, client_id: str, client_secret: str | None, backup_policy: str
    ) -> None:
        """Update OAuth client id/secret + backup policy and persist them.

        *client_secret* of None (or empty) keeps the previously stored
        secret — the settings form doesn't need to re-collect it on every
        save of an unrelated field like backup_policy. The in-memory update
        above happens before the write below so the change still takes
        immediate effect this session even if persisting it fails; that
        failure propagates to the caller (media_server/storage.py's
        _handle_gdrive_settings_put turns it into a 500) rather than being
        swallowed here, so a user clicking Save gets an honest result
        instead of a false "saved" response.
        """
        self._client_id = client_id.strip()
        if client_secret:
            self._client_secret = client_secret.strip()
        self.backup_policy = (
            backup_policy if backup_policy in _BACKUP_POLICIES else "archived_only"
        )
        self._write_settings()

    def set_uploads_paused(self, paused: bool, reason: str = "") -> None:
        """Pause or resume the upload queue, and persist the choice.

        Deliberately its own method rather than another argument to
        set_settings: pausing is a one-click action from the Storage tab
        that must not require re-submitting (or risk overwriting) the OAuth
        client id and secret alongside it. Persisting matters because the
        add-on restarting is exactly when someone who paused because Drive
        was full would least expect uploads to start again on their own.

        *reason* is set only when the queue pauses itself (a full Drive);
        a pause the user chose carries none, and resuming always clears it.
        """
        self.uploads_paused = paused
        self.pause_reason = reason if paused else ""
        self._write_settings()

    def set_cleanup_rules(self, rules: CleanupRules) -> None:
        """Change how long backups are kept and how much they may use.

        Saved before it takes effect: rules that could not be written must not
        delete anything for the rest of this session and then be gone.
        """
        previous = self.cleanup_rules
        self.cleanup_rules = rules
        try:
            self._write_settings()
        except OSError:
            self.cleanup_rules = previous
            raise

    def _write_settings(self) -> None:
        """Persist every settings field at once.

        One writer for the whole file, so adding a field cannot leave some
        other caller silently writing a copy without it — which is exactly
        how saving the OAuth form would have wiped a pause that was set
        from the queue controls.
        """
        text = json.dumps(
            {
                "client_id": self._client_id,
                "client_secret": self._client_secret,
                "backup_policy": self.backup_policy,
                "uploads_paused": self.uploads_paused,
                "pause_reason": self.pause_reason,
                **self.cleanup_rules.as_dict(),
            },
            indent=2,
        )
        # The add-on must read the OAuth client secret back to refresh Google
        # tokens, so it cannot be hashed, and encrypting it would need a key
        # kept in this same /data folder, which protects nothing. What it can
        # do is keep the file owner-only (see _write_private), which is the
        # protection that is real here.
        _write_private(SETTINGS_FILE, text)

    @property
    def client_id(self) -> str:
        return self._client_id

    @property
    def has_client_secret(self) -> bool:
        return bool(self._client_secret)

    @property
    def is_configured(self) -> bool:
        return bool(self._client_id and self._client_secret)

    # ------------------------------------------------------------------
    # Status
    # ------------------------------------------------------------------

    @property
    def account_email(self) -> str:
        return self._account_email

    @property
    def folder_id(self) -> str:
        return self._folder_id

    @property
    def folder_name(self) -> str:
        return self._folder_name

    def begin_attempt(self) -> None:
        """Forget what went wrong last time, before trying an upload."""
        self.rate_limited = False
        self.quota_exceeded = False
        self.temporary_failure = False
        self.upload_error = ""

    async def _note_refusal(self, resp: aiohttp.ClientResponse, doing: str) -> None:
        """Note why Drive refused a request on the way to an upload."""
        self.upload_error = f"Google Drive answered HTTP {resp.status} when {doing}"
        if resp.status == 429:
            self.rate_limited = True
        elif resp.status == 403:
            try:
                body = await resp.json()
            except _JSON_ERRORS:
                body = {}
            self._note_quota_or_rate_limit(body)
        elif resp.status in (401, 408) or resp.status >= 500:
            self.temporary_failure = True
            if resp.status == 401:
                self._expires_at = 0.0  # get a new access token next time

    def _note_error(self, exc: BaseException) -> None:
        """Note an exception raised on the way to an upload."""
        if is_temporary_error(exc):
            self.temporary_failure = True
        self.upload_error = str(exc)[:500] or type(exc).__name__

    # ------------------------------------------------------------------
    # Device flow
    # ------------------------------------------------------------------

    async def start_device_flow(self) -> DeviceFlowInfo | None:
        """Begin a device-flow login. Returns None (logged) on failure."""
        if not self.is_configured:
            _LOGGER.warning(
                "Cannot start Google Drive device flow — client id/secret not set"
            )
            return None
        try:
            session = self._get_session()
            async with session.post(
                _DEVICE_CODE_URL,
                data={"client_id": self._client_id, "scope": _SCOPE},
                timeout=_HTTP_TIMEOUT,
            ) as resp:
                data = await resp.json()
                if resp.status != 200:
                    _LOGGER.warning(
                        "Could not start Google Drive device flow: HTTP %d %s",
                        resp.status,
                        data,
                    )
                    return None
        except _JSON_ERRORS as exc:
            _LOGGER.warning("Could not start Google Drive device flow: %s", exc)
            return None

        return DeviceFlowInfo(
            device_code=data["device_code"],
            user_code=data["user_code"],
            verification_url=data.get("verification_url")
            or data.get("verification_uri", ""),
            expires_in=int(data.get("expires_in", 1800)),
            interval=int(data.get("interval", 5)),
        )

    async def poll_once_for_token(self, device_code: str) -> TokenPollResult:
        """Poll once for the device-flow token. Never raises."""
        try:
            session = self._get_session()
            async with session.post(
                _TOKEN_URL,
                data={
                    "client_id": self._client_id,
                    "client_secret": self._client_secret,
                    "device_code": device_code,
                    "grant_type": "urn:ietf:params:oauth:grant-type:device_code",
                },
                timeout=_HTTP_TIMEOUT,
            ) as resp:
                data = await resp.json()
                status = resp.status
        except _JSON_ERRORS as exc:
            return TokenPollResult(status="error", message=str(exc))

        if status == 200:
            previous_email = self._account_email
            self._access_token = str(data.get("access_token", ""))
            if data.get("refresh_token"):
                self._refresh_token = str(data["refresh_token"])
            self._expires_at = time.time() + float(data.get("expires_in", 3600))
            self.connected = bool(self._refresh_token)
            self.needs_reauthorization = False
            await self._fetch_account_email()
            if previous_email and self._account_email not in ("", previous_email):
                # Signed in as someone else: the remembered folder is theirs
                # to have chosen, not this account's.
                self._folder_id = ""
                self._folder_name = ""
                self._subfolder_cache.clear()
            self._persist_credentials()
            return TokenPollResult(status="success")

        error = str(data.get("error", ""))
        if error in (
            "authorization_pending",
            "slow_down",
            "expired_token",
            "access_denied",
        ):
            # The "expired" status goes through a named constant: a string
            # literal against the "expired_token" key reads to bandit (B105)
            # as a hardcoded credential, and a nosec inside a multi-line dict
            # sprays spurious per-line "unused nosec" warnings.
            expired_status: PollStatus = "expired"
            mapped: dict[str, PollStatus] = {
                "authorization_pending": "pending",
                "slow_down": "slow_down",
                "expired_token": expired_status,
                "access_denied": "denied",
            }
            return TokenPollResult(status=mapped[error])
        return TokenPollResult(
            status="error", message=str(data.get("error_description") or error)
        )

    async def _fetch_account_email(self) -> None:
        try:
            session = self._get_session()
            async with session.get(
                f"{_DRIVE_API}/about",
                params={"fields": "user"},
                headers=self._auth_headers(),
                timeout=_HTTP_TIMEOUT,
            ) as resp:
                if resp.status == 200:
                    data = await resp.json()
                    self._account_email = str(
                        data.get("user", {}).get("emailAddress", "")
                    )
        except _JSON_ERRORS as exc:
            _LOGGER.debug("Could not fetch Google Drive account email: %s", exc)

    async def _ensure_valid_token(self) -> bool:
        """Refresh the access token if near/past expiry. Returns True if usable."""
        if self._refresh_token and not self.needs_reauthorization:
            if self._access_token and time.time() < self._expires_at - 60:
                return True
            outcome = await self._refresh_access_token()
            if outcome == "ok":
                return True
            if outcome == "revoked":
                self._mark_reauthorization_needed()
        # No usable sign-in is nothing to do with the file being uploaded.
        self.temporary_failure = True
        return False

    async def _refresh_access_token(self) -> RefreshOutcome:
        """Trade the refresh token for a new access token, and keep it."""
        try:
            session = self._get_session()
            async with session.post(
                _TOKEN_URL,
                data={
                    "client_id": self._client_id,
                    "client_secret": self._client_secret,
                    "refresh_token": self._refresh_token,
                    "grant_type": "refresh_token",
                },
                timeout=_HTTP_TIMEOUT,
            ) as resp:
                data = await resp.json()
                status = resp.status
        except _JSON_ERRORS as exc:
            _LOGGER.warning("Google Drive token refresh failed: %s", exc)
            return "failed"

        if status != 200:
            if str(data.get("error", "")) == "invalid_grant":
                return "revoked"
            _LOGGER.warning("Google Drive token refresh failed: %s", data)
            return "failed"

        self._access_token = str(data.get("access_token", ""))
        # Google's refresh-grant response frequently omits refresh_token
        # entirely (only occasionally rotates it) — only overwrite ours if a
        # new one was actually returned, or the *next* refresh would find
        # nothing to send and silently brick the connection.
        if data.get("refresh_token"):
            self._refresh_token = str(data["refresh_token"])
        self._expires_at = time.time() + float(data.get("expires_in", 3600))
        self._persist_credentials()
        return "ok"

    def _mark_reauthorization_needed(self) -> None:
        """Stop using a sign-in Google has rejected, without forgetting it.

        Only the access token goes. The refresh token is kept so
        ``reconnect()`` can try it again (a refusal is not always final),
        and the account and backup folder are kept so a new sign-in does
        not also mean choosing the folder again.
        """
        _LOGGER.warning(
            "Google Drive rejected the saved sign-in — uploads stopped until "
            "it is accepted again or Drive is connected again"
        )
        self._access_token = ""  # nosec B105
        self._expires_at = 0.0
        self.connected = False
        self.needs_reauthorization = True
        self._persist_credentials()

    async def reconnect(self) -> bool:
        """Try the saved sign-in again after Google rejected it.

        Returns True, and resumes using Drive, when Google now accepts it.
        Never raises, and never asks anyone for anything: a sign-in Google
        still rejects stays flagged for the person to connect again.
        """
        if not (self.needs_reauthorization and self._refresh_token):
            return False
        if await self._refresh_access_token() != "ok":
            return False
        self.needs_reauthorization = False
        self.connected = True
        self._persist_credentials()
        _LOGGER.info("Google Drive accepted the saved sign-in again — reconnected")
        return True

    async def disconnect(self) -> None:
        """Best-effort revoke, then always clear local credentials."""
        token = self._refresh_token or self._access_token
        if token:
            try:
                session = self._get_session()
                # The response body is never needed -- this is a
                # fire-and-forget revoke. `async with` (rather than a bare
                # await) is what makes aiohttp release the connection
                # properly; there's nothing else to do with the response.
                async with session.post(
                    _REVOKE_URL, data={"token": token}, timeout=_HTTP_TIMEOUT
                ):
                    pass  # NOSONAR
            except _HTTP_ERRORS as exc:
                _LOGGER.warning(
                    "Could not revoke Google Drive token (disconnecting locally anyway): %s",
                    exc,
                )
        self._clear_credentials()

    # ------------------------------------------------------------------
    # Folders
    # ------------------------------------------------------------------

    async def list_folders(self, parent_id: str = "root") -> list[DriveFolder]:
        """List the non-trashed folders directly inside *parent_id*.

        Defaults to the Drive root, so the folder browser can drill down one
        level at a time (breadcrumb navigation) rather than showing every
        folder in the account flattened into one list. Empty when the listing
        could not be read.
        """
        return await self._child_folders(parent_id) or []

    async def _child_folders(self, parent_id: str) -> list[DriveFolder] | None:
        """Every folder directly inside *parent_id*, or None.

        None unless every page was read: get_or_create_folder_path would
        otherwise make a second copy of a folder it did not see.
        """
        found = await self.list_files(
            f"mimeType='{_FOLDER_MIME_TYPE}' and trashed=false "
            f"and '{parent_id}' in parents",
            "id,name,modifiedTime",
            order_by="name",
            doing="listing folders",
        )
        if found is None:
            return None
        return [
            DriveFolder(
                id=str(f["id"]),
                name=str(f.get("name", "")),
                modified_time=str(f.get("modifiedTime", "")),
            )
            for f in found
        ]

    async def list_files(
        self, query: str, fields: str, order_by: str = "", doing: str = ""
    ) -> list[dict[str, Any]] | None:
        """Every file matching *query* that this add-on can see, or None.

        None unless the whole listing was read: a caller deciding what to
        delete must not mistake part of it for all of it.

        *doing* says the listing is a step of an upload, so a failure is noted
        for the upload queue to decide whether trying again can help.
        """
        if not await self._ensure_valid_token():
            return None
        found: list[dict[str, Any]] = []
        page_token = ""  # nosec B105 -- a paging cursor, not a password
        try:
            session = self._get_session()
            for _page in range(_MAX_LIST_PAGES):
                params = {
                    "q": query,
                    "fields": f"nextPageToken,files({fields})",
                    "pageSize": "1000",
                }
                if order_by:
                    params["orderBy"] = order_by
                if page_token:
                    params["pageToken"] = page_token
                data = await self._list_page(session, params, doing)
                if data is None:
                    return None
                found.extend(data.get("files", []))
                page_token = str(data.get("nextPageToken", ""))
                if not page_token:
                    return found
        except _JSON_ERRORS as exc:
            _LOGGER.warning("Could not list Google Drive files: %s", exc)
            if doing:
                self._note_error(exc)
            return None
        _LOGGER.warning("Google Drive listing is too long to read in full")
        return None

    async def _list_page(
        self, session: aiohttp.ClientSession, params: dict[str, str], doing: str
    ) -> dict[str, Any] | None:
        """One page of a file listing, or None when Drive refused it."""
        async with session.get(
            f"{_DRIVE_API}/files",
            params=params,
            headers=self._auth_headers(),
            timeout=_HTTP_TIMEOUT,
        ) as resp:
            if resp.status == 200:
                return await resp.json()
            _LOGGER.warning("Could not list Google Drive files: HTTP %d", resp.status)
            if doing:
                await self._note_refusal(resp, doing)
            return None

    async def create_folder(
        self, name: str, parent_id: str = "root"
    ) -> DriveFolder | None:
        """Create a new folder inside *parent_id*. Does not select it as the
        active backup destination — see select_folder."""
        if not await self._ensure_valid_token():
            return None
        try:
            session = self._get_session()
            async with session.post(
                f"{_DRIVE_API}/files",
                json={
                    "name": name,
                    "mimeType": _FOLDER_MIME_TYPE,
                    "parents": [parent_id],
                },
                params={"fields": "id,name,modifiedTime"},
                headers=self._auth_headers(),
                timeout=_HTTP_TIMEOUT,
            ) as resp:
                if resp.status not in (200, 201):
                    _LOGGER.warning(
                        "Could not create Google Drive folder %r: HTTP %d",
                        loggable(name),
                        resp.status,
                    )
                    await self._note_refusal(resp, "creating a folder")
                    return None
                data = await resp.json()
        except _JSON_ERRORS as exc:
            self._note_error(exc)
            _LOGGER.warning(
                "Could not create Google Drive folder %r: %s",
                loggable(name),
                loggable(exc),
            )
            return None

        return DriveFolder(
            id=str(data["id"]),
            name=str(data.get("name", name)),
            modified_time=str(data.get("modifiedTime", "")),
        )

    def select_folder(self, folder_id: str, folder_name: str) -> None:
        """Set the active backup destination folder and persist the choice."""
        self._folder_id = folder_id
        self._folder_name = folder_name
        self._persist_credentials()

    async def get_or_create_folder_path(
        self, path_parts: list[str], root_id: str | None = None
    ) -> str | None:
        """Resolve a nested folder path under *root_id*, creating any
        folder along the way that doesn't already exist.

        E.g. ``["2026-06-05", "Driveway"]`` under the connected backup
        folder resolves to (creating first if needed)
        ``<backup folder>/2026-06-05/Driveway``, returning that innermost
        folder's id — this is what gives clip backups their
        date-then-camera structure in Drive (see ``GDriveUploadQueue``)
        instead of dumping everything flat into one folder. Generic over
        *any* nested path, not clip-specific, so it's reusable for other
        folder-organizing needs. Returns None (logged by the underlying
        list/create calls) if no root is available or any step fails —
        callers should treat that as "could not resolve, don't upload
        into an unknown location" rather than falling back to the root.
        """
        parent = root_id or self._folder_id
        if not parent:
            return None
        cache_prefix = parent
        for part in path_parts:
            cache_key = f"{cache_prefix}/{part}"
            cached = self._subfolder_cache.get(cache_key)
            if cached:
                parent = cached
                cache_prefix = cache_key
                continue

            folders = await self._child_folders(parent)
            if folders is None:
                return None
            existing = next((f for f in folders if f.name == part), None)
            if existing is not None:
                parent = existing.id
            else:
                created = await self.create_folder(part, parent_id=parent)
                if created is None:
                    return None
                parent = created.id

            self._subfolder_cache[cache_key] = parent
            cache_prefix = cache_key
        return parent

    # ------------------------------------------------------------------
    # Upload / delete / quota
    # ------------------------------------------------------------------

    async def upload_file(
        self,
        local_path: Path,
        remote_name: str,
        content_type: str = "video/mp4",
        folder_id: str | None = None,
    ) -> str | None:
        """Upload a file into *folder_id* (default: the connected default
        folder). Returns the new Drive file id.

        *folder_id* lets a manual, one-off upload (e.g. Library's "Upload to
        Drive" bulk action) target a different folder than the one used for
        automatic archived-clip backups, without changing that default.

        Uses the resumable-upload endpoint for a single whole-file PUT (correct
        and simple for typical clip sizes) rather than persisted chunk-by-chunk
        resumption — true crash-resumable upload is a possible future
        enhancement, not required for this to work correctly.
        """
        # Reset per-attempt flags at the start of each upload (mirrors
        # BaseAnalyzer._reset_analysis_state's _last_rate_limited reset) so a
        # rate limit/quota error from a previous attempt doesn't permanently
        # block every future upload — only *this* attempt's outcome counts.
        self.rate_limited = False
        self.quota_exceeded = False

        if not await self._ensure_valid_token():
            return None
        target_folder = folder_id or self._folder_id
        if not target_folder:
            self.upload_error = "No Google Drive folder selected"
            _LOGGER.warning(
                "Cannot upload %s — no Google Drive folder selected", remote_name
            )
            return None

        size = local_path.stat().st_size
        metadata = {"name": remote_name, "parents": [target_folder]}

        try:
            session = self._get_session()
            async with session.post(
                _DRIVE_UPLOAD_API,
                params={"uploadType": "resumable"},
                json=metadata,
                headers={
                    **self._auth_headers(),
                    "X-Upload-Content-Type": content_type,
                    "X-Upload-Content-Length": str(size),
                },
                timeout=_HTTP_TIMEOUT,
            ) as resp:
                if resp.status != 200:
                    await self._note_refusal(resp, "starting the upload")
                    _LOGGER.warning(
                        "Could not start Google Drive upload for %s: HTTP %d",
                        remote_name,
                        resp.status,
                    )
                    return None
                session_uri = resp.headers.get("Location")

            if not session_uri:
                _LOGGER.warning(
                    "Google Drive upload init for %s returned no session URI",
                    remote_name,
                )
                return None

            async with aiofiles.open(local_path, "rb") as fh:
                file_bytes = await fh.read()

            async with session.put(
                session_uri,
                data=file_bytes,
                headers={"Content-Length": str(size)},
                timeout=_UPLOAD_TIMEOUT,
            ) as put_resp:
                if put_resp.status not in (200, 201):
                    _LOGGER.warning(
                        "Google Drive upload PUT for %s failed: HTTP %d",
                        remote_name,
                        put_resp.status,
                    )
                    await self._note_refusal(put_resp, "sending the file")
                    # The upload session has gone; a new one will work.
                    if put_resp.status in (404, 410):
                        self.temporary_failure = True
                    return None
                result = await put_resp.json()
        except _JSON_ERRORS as exc:
            _LOGGER.warning("Google Drive upload failed for %s: %s", remote_name, exc)
            self._note_error(exc)
            return None

        return str(result.get("id", "")) or None

    def _note_quota_or_rate_limit(self, body: dict[str, Any]) -> None:
        reasons = {e.get("reason", "") for e in body.get("error", {}).get("errors", [])}
        if any("quota" in r.lower() for r in reasons):
            self.quota_exceeded = True
        elif any("ratelimit" in r.lower() for r in reasons):
            self.rate_limited = True

    async def delete_file(self, file_id: str) -> bool:
        """Move a file (or folder — in Drive both are files) to the trash.

        Trash, not permanent delete — deleting a clip from our UI shouldn't
        make its Drive backup unrecoverable too.

        A 404 counts as success: the file is already gone, which is the
        state the caller asked for, and reporting failure there made
        "deleted N Drive backups" under-report every re-run.

        Every other non-200 is logged with Drive's own reason. It used to
        return False silently, which meant a Drive-side refusal looked
        exactly like having nothing to delete — there was no way to tell,
        from the add-on's log, why a backup was still sitting in Drive
        after its clip had been deleted here.
        """
        if not await self._ensure_valid_token():
            return False
        try:
            session = self._get_session()
            async with session.patch(
                f"{_DRIVE_API}/files/{file_id}",
                json={"trashed": True},
                headers=self._auth_headers(),
                timeout=_HTTP_TIMEOUT,
            ) as resp:
                if resp.status == 429:
                    self.rate_limited = True
                if resp.status == 200:
                    return True
                if resp.status == 404:
                    _LOGGER.info(
                        "Google Drive file %s was already gone — nothing to trash",
                        file_id,
                    )
                    return True
                _LOGGER.warning(
                    "Google Drive refused to trash file %s: HTTP %d %s",
                    file_id,
                    resp.status,
                    (await resp.text())[:200],
                )
                return False
        except _HTTP_ERRORS as exc:
            _LOGGER.warning("Could not trash Google Drive file %s: %s", file_id, exc)
            return False

    async def find_folder_path(
        self, path_parts: list[str], root_id: str | None = None
    ) -> str | None:
        """Resolve a nested folder path, **without creating anything**.

        The lookup-only counterpart to get_or_create_folder_path, for
        callers that want to tidy up a folder that may or may not still be
        there — creating it on the way to deleting it would be absurd.
        Returns None as soon as any step is missing.
        """
        parent = root_id or self._folder_id
        if not parent:
            return None
        cache_prefix = parent
        for part in path_parts:
            cache_key = f"{cache_prefix}/{part}"
            cached = self._subfolder_cache.get(cache_key)
            if cached:
                parent = cached
                cache_prefix = cache_key
                continue
            existing = next(
                (f for f in await self.list_folders(parent) if f.name == part), None
            )
            if existing is None:
                return None
            parent = existing.id
            self._subfolder_cache[cache_key] = parent
            cache_prefix = cache_key
        return parent

    async def folder_is_empty(self, folder_id: str) -> bool:
        """Whether *folder_id* holds nothing at all (files or subfolders).

        Deliberately counts files as well as folders, unlike list_folders:
        this gates deleting the folder, and "no subfolders" is not the same
        question as "safe to remove". Anything the caller cannot see — a
        file the user put there themselves — keeps the folder alive.

        False on any error, so a failed lookup never reads as "empty".
        """
        if not await self._ensure_valid_token():
            return False
        try:
            session = self._get_session()
            async with session.get(
                f"{_DRIVE_API}/files",
                params={
                    "q": f"'{folder_id}' in parents and trashed=false",
                    "fields": "files(id)",
                    "pageSize": "1",
                },
                headers=self._auth_headers(),
                timeout=_HTTP_TIMEOUT,
            ) as resp:
                if resp.status == 429:
                    self.rate_limited = True
                if resp.status != 200:
                    _LOGGER.warning(
                        "Could not check whether Google Drive folder %s is empty: "
                        "HTTP %d",
                        folder_id,
                        resp.status,
                    )
                    return False
                data = await resp.json()
        except _JSON_ERRORS as exc:
            _LOGGER.warning(
                "Could not check whether Google Drive folder %s is empty: %s",
                folder_id,
                exc,
            )
            return False
        return not data.get("files")

    def forget_folder(self, folder_id: str) -> None:
        """Drop *folder_id* from the subfolder-path memo.

        Needed after trashing it: the memo exists so a batch of uploads
        sharing one date/camera folder resolves it once, and a stale entry
        would send the next upload into a folder that is in the trash.
        """
        self._subfolder_cache = {
            key: value
            for key, value in self._subfolder_cache.items()
            if value != folder_id
        }

    async def get_quota(self) -> DriveQuota | None:
        now = time.time()
        if self._quota_cache and now - self._quota_cached_at < _QUOTA_CACHE_SECONDS:
            return self._quota_cache
        if not await self._ensure_valid_token():
            return None

        try:
            session = self._get_session()
            async with session.get(
                f"{_DRIVE_API}/about",
                params={"fields": "storageQuota"},
                headers=self._auth_headers(),
                timeout=_HTTP_TIMEOUT,
            ) as resp:
                if resp.status != 200:
                    return None
                data = await resp.json()
        except _JSON_ERRORS as exc:
            _LOGGER.warning("Could not fetch Google Drive quota: %s", exc)
            return None

        quota_data = data.get("storageQuota", {})
        quota = DriveQuota(
            limit=int(quota_data["limit"]) if quota_data.get("limit") else None,
            usage=int(quota_data.get("usage", 0) or 0),
            usage_in_drive=int(quota_data.get("usageInDrive", 0) or 0),
        )
        self._quota_cache = quota
        self._quota_cached_at = now
        return quota
