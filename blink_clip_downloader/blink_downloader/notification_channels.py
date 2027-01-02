"""Extended notification channels: mobile push, SMTP email, Discord webhook."""

from __future__ import annotations

import asyncio
import html
import json
import logging
from datetime import UTC, datetime
from email.message import EmailMessage
from email.mime.text import MIMEText
from email.utils import make_msgid
from typing import TYPE_CHECKING, Any

import aiohttp

from .alert_outbox import AlertMessage
from .alert_rules import PHONE_MUTE_MINUTES
from .delivery import (
    DELIVERED,
    SWITCHED_OFF,
    Delivery,
    home_assistant_status,
    not_set_up,
    request_failure,
    smtp_failure,
    webhook_status,
)
from .rich_alerts import AlertExtras, format_local_time, parse_instant

if TYPE_CHECKING:
    from .alert_outbox import AlertOutbox
    from .alert_rules import AlertRules
    from .analyzer import AnalysisResult
    from .incidents import AlertIncidents, Plan
    from .rich_alerts import RichAlertBuilder

_LOGGER = logging.getLogger(__name__)

# Internal HA Supervisor API on the isolated `hassio` Docker network — not
# exposed externally and does not terminate TLS, so http:// is correct here.
_HA_API = "http://supervisor/core/api"  # NOSONAR
_TIMEOUT = aiohttp.ClientTimeout(total=15)
_TEST_NOTIFICATION_TITLE = "Blink Clip Downloader — Test Notification"
# Only the companion app's own notify services understand a picture URL, a
# tap target and buttons. Anything else (a notify group, another platform)
# keeps getting the plain text it always got, since an unknown key can make
# another platform reject the whole message.
_COMPANION_APP_PREFIX = "mobile_app_"
_NOT_A_THREAT_TITLE = "Not a threat"
_MUTE_TITLE = f"Mute this camera {PHONE_MUTE_MINUTES // 60} h"
_KEY_FRAME_FILENAME = "keyframe.jpg"


def _discord_fields(
    camera: str,
    confidence: float | None,
    risk: float | None,
    severity: str,
    risk_override: bool,
) -> list[dict[str, Any]]:
    """The inline facts under a Discord alert's description."""
    fields: list[dict[str, Any]] = []
    # Discord refuses a field with an empty value, and a system alert has no
    # camera.
    if camera:
        fields.append({"name": "Camera", "value": camera, "inline": True})
    if confidence is not None:
        fields.append(
            {"name": "Confidence", "value": f"{confidence:.0%}", "inline": True}
        )
    if risk is not None:
        label = f"{risk:.0f}/100"
        if severity:
            label += f" ({severity})"
        fields.append({"name": "Risk", "value": label, "inline": True})
    if risk_override:
        fields.append(
            {
                "name": "Why",
                "value": "Flagged on detection evidence, not by the AI model.",
                "inline": False,
            }
        )
    return fields


class NotificationDispatcher:
    """Sends suspicious-activity alerts via mobile, email, and Discord."""

    # Empty-string defaults below mean "channel not configured" — they are
    # placeholders, not credentials (B107).
    def __init__(  # nosec B107
        self,
        supervisor_token: str = "",
        mobile_app_target: str = "",
        mobile_app_enabled: bool = False,
        smtp_host: str = "",
        smtp_port: int = 587,
        smtp_user: str = "",
        smtp_password: str = "",
        smtp_recipients: list[str] | None = None,
        smtp_sender: str = "",
        smtp_enabled: bool = False,
        discord_webhook_url: str = "",
        discord_enabled: bool = False,
        ha_notify_enabled: bool = False,
    ) -> None:
        self._token = supervisor_token
        self._mobile_target = mobile_app_target
        self._mobile_enabled = mobile_app_enabled
        self._smtp_host = smtp_host
        self._smtp_port = smtp_port
        self._smtp_user = smtp_user
        self._smtp_password = smtp_password
        self._smtp_recipients = smtp_recipients or []
        self._smtp_sender = smtp_sender
        self._smtp_enabled = smtp_enabled
        self._discord_url = discord_webhook_url
        self._discord_enabled = discord_enabled
        self._ha_notify_enabled = ha_notify_enabled
        # Builds each alert's picture, clip link and "Not a threat" button
        # (see rich_alerts.py). None sends the plain text alerts alone.
        self._rich: RichAlertBuilder | None = None
        # Saves and retries suspicious-activity alerts (see alert_outbox.py).
        # None gives each channel one attempt.
        self._outbox: AlertOutbox | None = None
        # Quiet hours, home/away and mutes (see alert_rules.py). None sends
        # every alert.
        self._rules: AlertRules | None = None
        # One alert per incident (see incidents.py). None alerts per clip.
        self._incidents: AlertIncidents | None = None
        self._session: aiohttp.ClientSession | None = None

    def attach_rich_alerts(self, builder: RichAlertBuilder) -> None:
        """Send each alert with the extras *builder* gathers (rich_alerts.py)."""
        self._rich = builder

    def attach_rules(self, rules: AlertRules) -> None:
        """Hold back the suspicious-activity alerts *rules* say to."""
        self._rules = rules

    def attach_incidents(self, incidents: AlertIncidents) -> None:
        """Group related clips' alerts. Needs an outbox, which knows whether
        an incident's first alert arrived."""
        self._incidents = incidents

    def attach_outbox(self, outbox: AlertOutbox) -> None:
        """Save each alert until it is delivered, retrying through *outbox*."""
        self._outbox = outbox

    @property
    def smtp_configured(self) -> bool:
        """True if enough SMTP settings are present to attempt sending."""
        return bool(self._smtp_host and self._smtp_recipients)

    @property
    def enabled_channels(self) -> list[str]:
        """The channels suspicious-activity alerts are sent on."""
        return [
            channel
            for channel, enabled in (
                ("mobile", self._mobile_enabled),
                ("email", self._smtp_enabled),
                ("discord", self._discord_enabled),
                ("ha", self._ha_notify_enabled),
            )
            if enabled
        ]

    @property
    def offers_phone_buttons(self) -> bool:
        """Whether alerts go to a phone that can show their buttons."""
        return self._phone_is_companion_app

    # ------------------------------------------------------------------
    # Lifecycle
    # ------------------------------------------------------------------

    async def close(self) -> None:
        if self._session and not self._session.closed:
            await self._session.close()
        if self._rich is not None:
            await self._rich.close()

    def _get_session(self) -> aiohttp.ClientSession:
        # No default headers here: this session is shared with
        # send_discord(), which posts to an arbitrary user-configured Discord
        # webhook URL. The Supervisor token is attached per-request in
        # send_mobile() instead, so it's only ever sent to the HA API and
        # never leaked to Discord's servers.
        if self._session is None or self._session.closed:
            self._session = aiohttp.ClientSession()
        return self._session

    # ------------------------------------------------------------------
    # Dispatch (entry point)
    # ------------------------------------------------------------------

    async def dispatch(self, result: AnalysisResult, clip: dict[str, Any]) -> None:
        """Send alerts for a suspicious analysis result via all enabled channels."""
        if not result.is_suspicious:
            return

        camera = result.camera or clip.get("camera", "Unknown")
        channels = self.enabled_channels
        if channels and await self._held_back(result, clip, camera):
            return
        title = f"Suspicious Activity — {camera}"
        extras = await self._build_extras(result, clip)
        # The deterministic assessment, when there is one. Two independent
        # judgements reached the same alert and an alert that reports only
        # the model's own confidence hides half of why it fired — including,
        # in the override case, the half that fired it.
        assessment = ""
        if result.risk_score > 0:
            assessment = f"Risk: {result.risk_score:.0f}/100 ({result.severity})\n"
            if result.risk_override_applied:
                assessment += "Flagged on detection evidence, not by the AI model.\n"
        body = (
            f"Camera: {camera}\n"
            f"Confidence: {result.confidence:.0%}\n"
            f"{assessment}"
            f"Summary: {result.summary}\n"
            f"{self._time_line(result, extras)}"
        )

        message = AlertMessage(
            title=title,
            body=body,
            camera=camera,
            summary=result.summary,
            confidence=result.confidence,
            risk=result.risk_score if result.risk_score > 0 else None,
            severity=result.severity,
            risk_override=result.risk_override_applied,
            extras=extras,
        )
        if self._outbox is None:
            # All at once, so a channel that is slow to fail delays no other.
            await asyncio.gather(*(self._send_once(c, message) for c in channels))
            return
        plan = None
        if self._incidents is not None and channels:
            plan = await self._incidents.plan(message, str(clip.get("timestamp") or ""))
        if plan is None:
            await self._outbox.submit(channels, message)
        else:
            await self._send_incident(self._outbox, channels, plan)

    async def _send_incident(
        self, outbox: AlertOutbox, channels: list[str], plan: Plan
    ) -> None:
        """Send one clip's alert as part of its incident.

        A channel alerts with a sound for a new incident, a more severe clip,
        and whenever it has not had such an alert yet. Otherwise the phone and
        Home Assistant notifications are updated quietly. Email and Discord,
        which cannot be updated, get nothing more for a clip rated no more
        severe, but are sent every clip that has no rating to go by.
        """
        loud: list[str] = []
        quiet: list[str] = []
        separate: list[str] = []
        for channel in channels:
            state = "none"
            if not plan.rise:
                state = await outbox.delivery_state(channel, list(plan.sounded))
            if state == "none":
                loud.append(channel)
            elif self._can_update(channel):
                if state == "delivered":
                    quiet.append(channel)
            elif not plan.rated:
                separate.append(channel)
        message = plan.message
        if loud:
            assert self._incidents is not None
            self._incidents.note_sounded(plan.incident_id, message.extras.clip_id)
            # A newer notification replaces one still waiting to be sent.
            replaced = [c for c in loud if self._can_update(c)]
            await outbox.submit(
                loud, message, replaces={c: list(plan.sounded) for c in replaced}
            )
        await asyncio.gather(
            self._update_quietly(quiet, message),
            outbox.submit(separate, plan.own),
        )

    async def _update_quietly(self, channels: list[str], message: AlertMessage) -> None:
        """Replace the notification on *channels* without a sound.

        One attempt: the incident's alert has already arrived.
        """
        silent = message.with_extras(quiet=True)
        outcomes = await asyncio.gather(*(self.deliver(c, silent) for c in channels))
        for channel, outcome in zip(channels, outcomes, strict=True):
            if not outcome.ok:
                _LOGGER.warning(
                    "Could not update the incident's %s notification: %s",
                    channel,
                    outcome.error,
                )

    def _can_update(self, channel: str) -> bool:
        """Whether *channel* can replace a notification it already showed."""
        return channel == "ha" or (channel == "mobile" and self._phone_is_companion_app)

    async def _held_back(
        self, result: AnalysisResult, clip: dict[str, Any], camera: str
    ) -> bool:
        """Whether the alert rules hold this one back."""
        if self._rules is None:
            return False
        # A score of 0 means the security layer assessed nothing, so there is
        # no severity to hold the alert to.
        severity = result.severity if result.risk_score > 0 else None
        clip_id = str(clip.get("id") or result.clip_id or "")
        return await self._rules.holds(camera, severity, clip_id)

    async def _send_once(self, channel: str, message: AlertMessage) -> None:
        if channel == "mobile":
            await self.send_mobile(message.title, message.body, extras=message.extras)
        elif channel == "email":
            await self.send_email(message.title, message.body, extras=message.extras)
        elif channel == "discord":
            await self.send_discord(
                message.title,
                message.summary,
                message.camera,
                message.confidence,
                risk=message.risk,
                severity=message.severity,
                risk_override=message.risk_override,
                extras=message.extras,
            )
        else:
            await self.send_ha_notification(message.title, message.body)

    async def deliver(self, channel: str, message: AlertMessage) -> Delivery:
        """One attempt to send *message* on *channel*, and what came of it."""
        unsendable = self._unsendable(channel)
        if unsendable is not None:
            return unsendable
        if channel == "mobile":
            return await self._deliver_mobile(
                message.title, message.body, message.extras
            )
        if channel == "email":
            return await self._deliver_email(
                message.title, message.body, message.extras
            )
        if channel == "discord":
            return await self._deliver_discord(
                message.title,
                message.summary,
                message.camera,
                message.confidence,
                message.risk,
                message.severity,
                message.risk_override,
                extras=message.extras,
            )
        return await self._deliver_ha_notification(
            message.title, message.body, message.extras.incident_id
        )

    def _unsendable(self, channel: str) -> Delivery | None:
        """Why *channel* cannot be tried at all, or None when it can."""
        enabled, ready, missing = {
            "mobile": (
                self._mobile_enabled,
                bool(self._mobile_target and self._token),
                "no mobile app target or Home Assistant token",
            ),
            "email": (
                self._smtp_enabled,
                self.smtp_configured,
                "no mail server or recipients",
            ),
            "discord": (
                self._discord_enabled,
                bool(self._discord_url),
                "no webhook URL",
            ),
            "ha": (
                self._ha_notify_enabled,
                bool(self._token),
                "no Home Assistant token",
            ),
        }[channel]
        if not enabled:
            return SWITCHED_OFF
        return None if ready else not_set_up(missing)

    @property
    def _phone_is_companion_app(self) -> bool:
        return bool(
            self._mobile_enabled
            and self._token
            and self._mobile_target.startswith(_COMPANION_APP_PREFIX)
        )

    async def _build_extras(
        self, result: AnalysisResult, clip: dict[str, Any]
    ) -> AlertExtras:
        """This alert's picture, links and button — whatever could be gathered.

        Never raises: the builder already guards each part, and this guards
        the builder, because an alert without its extras still has to go out.
        """
        fallback = AlertExtras(clip_id=str(clip.get("id") or result.clip_id or ""))
        if self._rich is None:
            return fallback
        external = self._smtp_enabled or self._discord_enabled
        try:
            return await self._rich.build(
                result,
                clip,
                attach_image=external,
                phone=self._phone_is_companion_app,
                external_link=external,
            )
        except Exception as exc:  # noqa: BLE001
            _LOGGER.warning("Sending a plain alert; its extras failed: %s", exc)
            return fallback

    @staticmethod
    def _time_line(result: AnalysisResult, extras: AlertExtras) -> str:
        """When it happened: the clip's local recorded time when known, saying
        so when the clip was only analyzed hours later."""
        if extras.recorded_local:
            line = f"Recorded: {extras.recorded_local}"
            recorded = parse_instant(extras.recorded_iso)
            analyzed = parse_instant(result.analyzed_at)
            if recorded is None or analyzed is None:
                return line
            hours = int((analyzed - recorded).total_seconds() // 3600)
            if hours < 1:
                return line
            unit = "hour" if hours == 1 else "hours"
            return f"{line} (analyzed {hours} {unit} later)"
        analyzed = parse_instant(result.analyzed_at)
        if analyzed is not None:
            return f"Analyzed: {format_local_time(analyzed)}"
        return f"Time: {result.analyzed_at}"

    async def dispatch_battery_alert(
        self, camera: str, battery_state: str, battery_voltage: int | None = None
    ) -> None:
        """Send a low-battery alert via every enabled channel.

        Deliberately reuses the exact same mobile/SMTP/Discord/HA-persistent
        channels (and their existing enabled flags) as :meth:`dispatch`
        above, rather than introducing separate battery-specific channel
        settings — so a Discord webhook already set up for suspicious-clip
        alerts is used for battery alerts too, with no extra configuration.
        Callers (battery_monitor.py) are expected to only call this for a
        genuine ok-to-low transition, gated on the separate
        battery_alerts_enabled master switch. battery_level is deliberately
        never included in the message — Blink's battery_state ("ok"/"low")
        is the one reliably meaningful signal; battery_level is a coarse,
        non-percentage number that would misleadingly read as more precise
        than it is.
        """
        title = f"Low Battery — {camera}"
        body = f"Camera: {camera}\nBattery: {battery_state.strip().capitalize()}"
        if battery_voltage is not None:
            body += f"\nVoltage: {battery_voltage / 100:.2f}V"
        body += f"\nTime: {format_local_time(datetime.now(UTC))}"

        if self._mobile_enabled:
            await self.send_mobile(title, body)
        if self._smtp_enabled:
            await self.send_email(title, body)
        if self._discord_enabled:
            await self.send_discord(
                title, f"{camera}'s battery is low.", camera, confidence=None
            )
        if self._ha_notify_enabled:
            await self.send_ha_notification(title, body)

    async def dispatch_system_alert(self, title: str, body: str) -> None:
        """Send a problem with the add-on itself on the phone, email and
        Discord channels that are turned on.

        No Home Assistant persistent notification here: the caller raises
        that one itself, under an id it can dismiss (problem_notices.py).
        """
        if self._mobile_enabled:
            await self.send_mobile(title, body)
        if self._smtp_enabled:
            await self.send_email(title, body)
        if self._discord_enabled:
            await self.send_discord(title, body, confidence=None)

    # ------------------------------------------------------------------
    # Mobile App (HA Companion)
    # ------------------------------------------------------------------

    async def send_mobile(
        self, title: str, message: str, *, extras: AlertExtras | None = None
    ) -> bool:
        """Send a push notification via HA's mobile_app integration.

        With *extras*, a companion-app target also gets the key frame, a tap
        that opens the clip and the "Not a threat" button. If Home Assistant
        refuses that richer message, the plain one is sent instead, so a
        push that worked before this existed still arrives.
        """
        if not self._mobile_enabled or not self._mobile_target or not self._token:
            return False
        return (await self._deliver_mobile(title, message, extras)).ok

    async def _deliver_mobile(
        self, title: str, message: str, extras: AlertExtras | None
    ) -> Delivery:
        data = self._companion_app_data(extras)
        if data:
            outcome = await self._post_mobile(title, message, data)
            # A quiet update is not resent as plain text, which would sound.
            if outcome.ok or outcome.status is None or data.get("alert_once"):
                return outcome
            _LOGGER.warning(
                "Mobile notify rejected the alert's picture/actions "
                "(HTTP %d); resending it as plain text",
                outcome.status,
            )
        return await self._send_mobile_now(title, message)

    def _companion_app_data(self, extras: AlertExtras | None) -> dict[str, Any]:
        """The companion app's ``data`` for an alert, or {} when there is none.

        ``url`` is the iOS app's tap target and ``clickAction`` Android's;
        both are paths into Home Assistant, which the app opens itself.
        ``authenticationRequired`` makes a locked phone ask to be unlocked
        before a button counts, since both lead to fewer alerts.
        """
        if extras is None or not self._mobile_target.startswith(_COMPANION_APP_PREFIX):
            return {}
        data: dict[str, Any] = {}
        if extras.image_url:
            data["image"] = extras.image_url
        if extras.open_path:
            data["url"] = extras.open_path
            data["clickAction"] = extras.open_path
        actions = [
            {"action": action, "title": title, "authenticationRequired": True}
            for action, title in (
                (extras.not_a_threat_action, _NOT_A_THREAT_TITLE),
                (extras.mute_action, _MUTE_TITLE),
            )
            if action
        ]
        if actions:
            data["actions"] = actions
        if extras.incident_id:
            # Later alerts of an incident replace its notification.
            data["tag"] = f"blink-incident-{extras.incident_id}"
        elif data and extras.clip_id:
            # A second alert about the same clip (Analyze now) replaces the
            # first on the phone rather than stacking beside it.
            data["tag"] = f"blink-clip-{extras.clip_id}"
        if extras.quiet:
            # alert_once is Android's, push is iOS's.
            data["alert_once"] = True
            data["push"] = {"sound": "none", "interruption-level": "passive"}
        return data

    async def send_test_mobile(self) -> tuple[bool, str]:
        """Send a one-off test push notification, ignoring mobile_app_enabled.

        Same rationale as :meth:`send_test_email` — verify the target/token
        work from the Automations tab before flipping the channel on.
        """
        if not self._mobile_target:
            return False, "Mobile app target is not configured."
        if not self._token:
            return False, "No Supervisor token available."
        outcome = await self._send_mobile_now(
            _TEST_NOTIFICATION_TITLE,
            "This is a test push notification from the Blink Clip Downloader "
            "add-on. If you received this, your mobile_app target is working "
            "correctly.",
        )
        if outcome.ok:
            return True, f"Test notification sent to {self._mobile_target}."
        return (
            False,
            "Failed to send test notification — check the add-on logs for details.",
        )

    async def _send_mobile_now(self, title: str, message: str) -> Delivery:
        outcome = await self._post_mobile(title, message)
        if not outcome.ok and outcome.status is not None:
            _LOGGER.warning("Mobile notify returned HTTP %d", outcome.status)
        return outcome

    async def _post_mobile(
        self, title: str, message: str, data: dict[str, Any] | None = None
    ) -> Delivery:
        """POST one push and say what Home Assistant made of it."""
        payload: dict[str, Any] = {"title": title, "message": message}
        if data:
            payload["data"] = data
        try:
            session = self._get_session()
            async with session.post(
                f"{_HA_API}/services/notify/{self._mobile_target}",
                json=payload,
                headers={"Authorization": f"Bearer {self._token}"},
                timeout=_TIMEOUT,
            ) as resp:
                if resp.status in (200, 201):
                    _LOGGER.info("Mobile notification sent to %s", self._mobile_target)
                return home_assistant_status(resp.status)
        except (aiohttp.ClientError, OSError) as exc:
            _LOGGER.warning("Mobile notification failed: %s", exc)
            return request_failure(exc)

    # ------------------------------------------------------------------
    # Email (SMTP)
    # ------------------------------------------------------------------

    async def send_email(
        self, subject: str, body: str, *, extras: AlertExtras | None = None
    ) -> bool:
        """Send an email via SMTP.

        With *extras* carrying a key frame or a clip link, the email gets an
        HTML part showing the picture inline and linking to the clip, beside
        the same plain text a text-only mail client shows.
        """
        if not self._smtp_enabled or not self._smtp_host or not self._smtp_recipients:
            return False
        return (await self._deliver_email(subject, body, extras)).ok

    async def send_test_email(self) -> tuple[bool, str]:
        """Send a one-off test email, ignoring smtp_enabled.

        Lets a user verify SMTP host/credentials from the web UI before
        flipping smtp_enabled on, since real alerts only fire when a clip
        is actually flagged suspicious.
        """
        if not self._smtp_host:
            return False, "SMTP host is not configured."
        if not self._smtp_recipients:
            return False, "No SMTP recipients configured."
        outcome = await self._deliver_email(
            "Blink Clip Downloader — Test Email",
            "This is a test email from the Blink Clip Downloader add-on. "
            "If you received this, your SMTP settings are working correctly.",
        )
        if outcome.ok:
            return True, f"Test email sent to {', '.join(self._smtp_recipients)}."
        return False, "Failed to send test email — check the add-on logs for details."

    async def _deliver_email(
        self, subject: str, body: str, extras: AlertExtras | None = None
    ) -> Delivery:
        try:
            import aiosmtplib

            msg = self._email_message(body, extras)
            msg["Subject"] = subject
            msg["From"] = self._smtp_sender or self._smtp_user
            msg["To"] = ", ".join(self._smtp_recipients)
            msg["Date"] = datetime.now(UTC).strftime("%a, %d %b %Y %H:%M:%S +0000")

            # Port 465 is implicit TLS (the connection is TLS from the first
            # byte); STARTTLS is a different, incompatible negotiation used
            # by port 587/25. Sending start_tls=True to a 465 server hangs
            # or fails the handshake, so branch on the configured port.
            implicit_tls = self._smtp_port == 465
            await aiosmtplib.send(
                msg,
                hostname=self._smtp_host,
                port=self._smtp_port,
                username=self._smtp_user or None,
                password=self._smtp_password or None,
                start_tls=not implicit_tls,
                use_tls=implicit_tls,
            )
            _LOGGER.info(
                "Email sent to %s via %s", self._smtp_recipients, self._smtp_host
            )
            return DELIVERED
        except Exception as exc:  # noqa: BLE001
            _LOGGER.warning("Email notification failed: %s", exc)
            return smtp_failure(exc)

    @staticmethod
    def _email_message(
        body: str, extras: AlertExtras | None
    ) -> MIMEText | EmailMessage:
        """The message itself, before its headers: plain unless it has extras."""
        image = extras.image if extras is not None else None
        link = extras.open_url if extras is not None else None
        if image is None and not link:
            return MIMEText(body, "plain", "utf-8")
        msg = EmailMessage()
        msg.set_content(f"{body}\nOpen clip: {link}" if link else body)
        lines = "<br>".join(html.escape(line) for line in body.splitlines())
        parts = [f"<p>{lines}</p>"]
        cid = make_msgid(domain="blink-clip-downloader.local")
        if image is not None:
            parts.append(
                f'<p><img src="cid:{cid[1:-1]}" alt="Key frame from the clip" '
                'style="max-width:100%;height:auto"></p>'
            )
        if link:
            parts.append(f'<p><a href="{html.escape(link)}">Open clip</a></p>')
        msg.add_alternative(
            f"<html><body>{''.join(parts)}</body></html>", subtype="html"
        )
        html_part = msg.get_body(preferencelist=("html",))
        if image is not None and html_part is not None:
            html_part.add_related(
                image,
                maintype="image",
                subtype="jpeg",
                cid=cid,
                disposition="inline",
                filename=_KEY_FRAME_FILENAME,
            )
        return msg

    # ------------------------------------------------------------------
    # Discord Webhook
    # ------------------------------------------------------------------

    async def send_discord(
        self,
        title: str,
        description: str,
        camera: str = "",
        confidence: float | None = 0.0,
        risk: float | None = None,
        severity: str = "",
        risk_override: bool = False,
        *,
        extras: AlertExtras | None = None,
    ) -> bool:
        """Post an embed to a Discord webhook.

        *risk*/*severity*/*risk_override* carry the deterministic
        assessment, matching what the mobile/email/HA bodies already say.
        An alert reporting only the model's own confidence hides half of why
        it fired — and in the override case, the half that fired it.

        *extras* adds the key frame as the embed's image (uploaded with the
        message, so Discord never needs to reach the add-on), makes the
        title a link to the clip, and stamps the embed with when the clip
        was recorded rather than when it was analyzed.
        """
        if not self._discord_enabled or not self._discord_url:
            return False
        outcome = await self._deliver_discord(
            title,
            description,
            camera,
            confidence,
            risk,
            severity,
            risk_override,
            extras=extras,
        )
        return outcome.ok

    async def send_test_discord(self) -> tuple[bool, str]:
        """Post a one-off test embed, ignoring discord_enabled.

        Same rationale as :meth:`send_test_email` — verify the webhook URL
        works from the Automations tab before flipping the channel on.
        """
        if not self._discord_url:
            return False, "Discord webhook URL is not configured."
        outcome = await self._deliver_discord(
            _TEST_NOTIFICATION_TITLE,
            "This is a test message from the Blink Clip Downloader add-on. "
            "If you received this, your Discord webhook is working correctly.",
            camera="Test",
            confidence=0.0,
        )
        if outcome.ok:
            return True, "Test message sent to Discord."
        return False, "Failed to send test message — check the add-on logs for details."

    async def _deliver_discord(
        self,
        title: str,
        description: str,
        camera: str,
        confidence: float | None,
        risk: float | None = None,
        severity: str = "",
        risk_override: bool = False,
        *,
        extras: AlertExtras | None = None,
    ) -> Delivery:
        # confidence=None (battery alerts — see dispatch_battery_alert) skips
        # the Confidence field entirely rather than showing a meaningless
        # "Confidence: 0%"/"100%" on an event that isn't a probabilistic AI
        # verdict; it still counts as "high urgency" for the embed color.
        color = 0xFF0000 if confidence is None or confidence > 0.7 else 0xFF8C00
        embed: dict[str, Any] = {
            "title": title,
            "description": description,
            "color": color,
            "fields": _discord_fields(
                camera, confidence, risk, severity, risk_override
            ),
            "timestamp": (extras.recorded_iso if extras else "")
            or datetime.now(UTC).isoformat(),
        }
        if extras is not None and extras.open_url:
            embed["url"] = extras.open_url
        image = extras.image if extras is not None else None
        outcome = await self._post_discord_embed(embed, image)
        if outcome.ok:
            _LOGGER.info("Discord notification sent")
        elif outcome.status is not None:
            _LOGGER.warning("Discord webhook returned HTTP %d", outcome.status)
        return outcome

    async def _post_discord_embed(
        self, embed: dict[str, Any], image: bytes | None
    ) -> Delivery:
        """Post *embed*, with *image* as its picture when there is one.

        Whatever Discord dislikes about an upload, the alert itself still
        has to arrive, so a rejected picture is resent without it.
        """
        payload = {"embeds": [embed]}
        if image is None:
            return await self._post_discord(payload)
        embed["image"] = {"url": f"attachment://{_KEY_FRAME_FILENAME}"}
        outcome = await self._post_discord(payload, image)
        if outcome.ok or outcome.status is None:
            return outcome
        _LOGGER.warning(
            "Discord rejected the alert's picture (HTTP %d); resending without it",
            outcome.status,
        )
        del embed["image"]
        return await self._post_discord(payload)

    async def _post_discord(
        self, payload: dict[str, Any], image: bytes | None = None
    ) -> Delivery:
        """POST one webhook message and say what came of it.

        With *image*, the message goes as multipart with the picture as its
        one file, which the embed refers to as ``attachment://``.
        """
        body: dict[str, Any]
        if image is None:
            body = {"json": payload}
        else:
            form = aiohttp.FormData()
            form.add_field(
                "payload_json", json.dumps(payload), content_type="application/json"
            )
            form.add_field(
                "files[0]",
                image,
                filename=_KEY_FRAME_FILENAME,
                content_type="image/jpeg",
            )
            body = {"data": form}
        try:
            session = self._get_session()
            async with session.post(
                self._discord_url, timeout=_TIMEOUT, **body
            ) as resp:
                return webhook_status(resp.status)
        # ValueError too: aiohttp raises it for a webhook URL it cannot parse.
        except (aiohttp.ClientError, OSError, ValueError) as exc:
            # Not the exception's text, which can hold the webhook URL.
            outcome = request_failure(exc)
            _LOGGER.warning("Discord notification failed: %s", outcome.error)
            return outcome

    # ------------------------------------------------------------------
    # Home Assistant persistent notification (suspicious activity only —
    # distinct from HANotifier/notify_ha, which covers new-clip-downloaded,
    # the daily digest, and system events like 2FA/auth/storage. A user who
    # wants an in-HA alert specifically for suspicious clips, without the
    # per-download noise notify_ha also produces, enables this instead.)
    # ------------------------------------------------------------------

    async def send_ha_notification(self, title: str, message: str) -> bool:
        """Create a persistent notification in Home Assistant."""
        if not self._ha_notify_enabled or not self._token:
            return False
        return (await self._deliver_ha_notification(title, message)).ok

    async def send_test_ha_notification(self) -> tuple[bool, str]:
        """Send a one-off test persistent notification, ignoring ha_notify_enabled.

        Same rationale as :meth:`send_test_email` — verify this works from
        the Automations tab before flipping the channel on.
        """
        if not self._token:
            return False, "No Supervisor token available."
        outcome = await self._deliver_ha_notification(
            _TEST_NOTIFICATION_TITLE,
            "This is a test notification from the Blink Clip Downloader "
            "add-on. If you received this, Home Assistant suspicious-activity "
            "notifications are working correctly.",
        )
        if outcome.ok:
            return True, "Test notification sent to Home Assistant."
        return (
            False,
            "Failed to send test notification — check the add-on logs for details.",
        )

    async def _deliver_ha_notification(
        self, title: str, message: str, incident_id: str = ""
    ) -> Delivery:
        payload = {"title": title, "message": message}
        if incident_id:
            payload["notification_id"] = f"blink_incident_{incident_id}"
        try:
            session = self._get_session()
            async with session.post(
                f"{_HA_API}/services/persistent_notification/create",
                json=payload,
                headers={"Authorization": f"Bearer {self._token}"},
                timeout=_TIMEOUT,
            ) as resp:
                if resp.status in (200, 201):
                    _LOGGER.info("HA persistent notification sent")
                else:
                    _LOGGER.warning("HA notify returned HTTP %d", resp.status)
                return home_assistant_status(resp.status)
        except (aiohttp.ClientError, OSError) as exc:
            _LOGGER.warning("HA persistent notification failed: %s", exc)
            return request_failure(exc)
