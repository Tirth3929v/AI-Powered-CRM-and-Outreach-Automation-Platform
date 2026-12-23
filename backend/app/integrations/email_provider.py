
"""
Email Provider Integration Client (BE-47).

Wraps the SendGrid email API: adds standard List-Unsubscribe headers to
every outbound message, defaults to sandbox mode outside production so
sends never reach a real inbox by accident, and NEVER automatically
retries a send after a timeout.

A timeout always raises, leaving the decision to resend to the caller.
The client never sends a second request automatically.
"""

import ast
import enum
import json
import logging
import os
import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Any, Optional

import httpx

logger = logging.getLogger(__name__)

_SEND_URL = "https://api.sendgrid.com/v3/mail/send"
_ACTIVITY_URL = "https://api.sendgrid.com/v3/messages"
_REQUEST_TIMEOUT = 10.0
_STATUS_CHECK_TIMEOUT = 10.0
_STATUS_CHECK_LOOKBACK_SECONDS = 30
_STATUS_CHECK_CANDIDATE_LIMIT = 10


class EmailProviderError(Exception):
    """Base exception for email provider integration failures."""


class EmailProviderAPIError(EmailProviderError):
    """Raised when SendGrid returns an unhandled non-2xx response."""

    def __init__(self, message: str, status_code: int) -> None:
        super().__init__(message)
        self.status_code = status_code


class StatusCheckOutcome(enum.Enum):
    """
    Distinguishes confirmed message lookup results from inconclusive ones.

    None of these outcomes licenses an automatic retry.
    """

    CONFIRMED_FOUND = "confirmed_found"
    CONFIRMED_NOT_FOUND = "confirmed_not_found"
    INCONCLUSIVE = "inconclusive"


@dataclass
class StatusCheckResult:
    outcome: StatusCheckOutcome
    status: Optional[str] = None


class EmailProviderClient:
    """Thin client around the SendGrid v3 Mail Send API."""

    def __init__(
        self,
        api_key: Optional[str] = None,
        from_address: Optional[str] = None,
        sandbox_mode: Optional[bool] = None,
    ) -> None:
        self.api_key = api_key or os.environ.get(
            "EMAIL_PROVIDER_API_KEY", ""
        )

        self.from_address = from_address or os.environ.get(
            "EMAIL_FROM_ADDRESS",
            "outreach@company.example.com",
        )

        environment = os.environ.get(
            "ENVIRONMENT",
            "development",
        ).lower()

        is_non_production = environment != "production"

        if is_non_production:
            self.sandbox_mode = True
        elif sandbox_mode is not None:
            self.sandbox_mode = sandbox_mode
        else:
            self.sandbox_mode = os.environ.get(
                "EMAIL_SANDBOX_MODE",
                "false",
            ).strip().lower() in {"1", "true", "yes"}

    def _auth_headers(self) -> dict[str, str]:
        return {
            "Authorization": f"Bearer {self.api_key}",
            "Content-Type": "application/json",
        }

    def check_status(
        self,
        to: str,
        sent_after: datetime,
        tracking_id: Optional[str] = None,
    ) -> StatusCheckResult:
        """
        Query SendGrid Email Activity for a recipient and time window.

        Returns CONFIRMED_FOUND, CONFIRMED_NOT_FOUND, or INCONCLUSIVE.

        A missing activity result is not proof that a message was never
        sent because SendGrid's activity index can lag.
        """
        timestamp = sent_after.astimezone(timezone.utc).strftime(
            "%Y-%m-%dT%H:%M:%SZ"
        )

        escaped_to = to.replace("\\", "\\\\").replace('"', '\\"')

        query = (
            f'to_email="{escaped_to}" AND '
            f'last_event_time > TIMESTAMP "{timestamp}"'
        )

        try:
            response = httpx.get(
                _ACTIVITY_URL,
                params={
                    "query": query,
                    "limit": _STATUS_CHECK_CANDIDATE_LIMIT,
                },
                headers=self._auth_headers(),
                timeout=_STATUS_CHECK_TIMEOUT,
            )
        except httpx.HTTPError as exc:
            logger.warning(
                "Status check failed for recipient=%s: %s",
                to,
                exc,
            )
            return StatusCheckResult(
                StatusCheckOutcome.INCONCLUSIVE
            )

        if response.status_code != 200:
            logger.warning(
                "Status check for recipient=%s returned HTTP %s",
                to,
                response.status_code,
            )
            return StatusCheckResult(
                StatusCheckOutcome.INCONCLUSIVE
            )

        try:
            body = response.json()
        except ValueError as exc:
            logger.warning(
                "Status check for recipient=%s returned an "
                "unparseable body: %s",
                to,
                exc,
            )
            return StatusCheckResult(
                StatusCheckOutcome.INCONCLUSIVE
            )

        messages = body.get("messages") or []

        if not messages:
            return StatusCheckResult(
                StatusCheckOutcome.CONFIRMED_NOT_FOUND
            )

        if tracking_id is None:
            return StatusCheckResult(
                StatusCheckOutcome.CONFIRMED_FOUND,
                status=messages[0].get("status"),
            )

        saw_inconclusive_candidate = False

        for message in messages:
            msg_id = message.get("msg_id")

            if not msg_id:
                logger.warning(
                    "A time-filtered candidate for recipient=%s "
                    "had no msg_id; cannot verify it.",
                    to,
                )
                saw_inconclusive_candidate = True
                continue

            verified = self._message_matches_tracking_id(
                msg_id,
                tracking_id,
            )

            if verified is True:
                return StatusCheckResult(
                    StatusCheckOutcome.CONFIRMED_FOUND,
                    status=message.get("status"),
                )

            if verified is None:
                saw_inconclusive_candidate = True

        if saw_inconclusive_candidate:
            return StatusCheckResult(
                StatusCheckOutcome.INCONCLUSIVE
            )

        return StatusCheckResult(
            StatusCheckOutcome.CONFIRMED_NOT_FOUND
        )

    def _message_matches_tracking_id(
        self,
        msg_id: str,
        tracking_id: str,
    ) -> Optional[bool]:
        """
        Fetch one message and verify its exact tracking ID.

        Returns True for a match, False for a verified non-match,
        or None when verification is inconclusive.
        """
        try:
            response = httpx.get(
                f"{_ACTIVITY_URL}/{msg_id}",
                headers=self._auth_headers(),
                timeout=_STATUS_CHECK_TIMEOUT,
            )
        except httpx.HTTPError as exc:
            logger.warning(
                "Could not verify tracking_id for msg_id=%s: %s",
                msg_id,
                exc,
            )
            return None

        if response.status_code != 200:
            logger.warning(
                "Verification lookup for msg_id=%s returned HTTP %s",
                msg_id,
                response.status_code,
            )
            return None

        try:
            body = response.json()
        except ValueError as exc:
            logger.warning(
                "Verification lookup for msg_id=%s returned "
                "an unparseable body: %s",
                msg_id,
                exc,
            )
            return None

        raw_unique_args = body.get("unique_args")
        parsed = self._parse_unique_args(raw_unique_args)

        if parsed is None:
            logger.warning(
                "Could not parse unique_args for msg_id=%s; "
                "treating this candidate as unverifiable.",
                msg_id,
            )
            return None

        return parsed.get("tracking_id") == tracking_id

    @staticmethod
    def _parse_unique_args(
        raw_unique_args: Any,
    ) -> Optional[dict]:
        """
        Parse SendGrid unique_args as JSON or a Python literal dictionary.
        Never execute arbitrary external text.
        """
        if raw_unique_args is None:
            return None

        if isinstance(raw_unique_args, dict):
            return raw_unique_args

        if (
            not isinstance(raw_unique_args, str)
            or not raw_unique_args.strip()
        ):
            return None

        try:
            parsed = json.loads(raw_unique_args)

            if isinstance(parsed, dict):
                return parsed

        except (json.JSONDecodeError, ValueError):
            pass

        try:
            parsed = ast.literal_eval(raw_unique_args)

            if isinstance(parsed, dict):
                return parsed

        except (
            ValueError,
            SyntaxError,
            TypeError,
            MemoryError,
            RecursionError,
        ):
            pass

        return None

    def send(
        self,
        to: str,
        subject: str,
        html: str,
        unsubscribe_url: str,
        tracking_id: Optional[str] = None,
    ) -> dict[str, Any]:
        """
        Send exactly one email.

        A transport failure triggers one diagnostic status check.
        It never triggers an automatic resend.
        """
        if not self.api_key:
            raise ValueError(
                "EMAIL_PROVIDER_API_KEY is not configured."
            )

        key = tracking_id or str(uuid.uuid4())

        payload = {
            "personalizations": [
                {
                    "to": [{"email": to}],
                    "custom_args": {
                        "tracking_id": key,
                    },
                }
            ],
            "from": {
                "email": self.from_address,
            },
            "subject": subject,
            "content": [
                {
                    "type": "text/html",
                    "value": html,
                }
            ],
            "headers": {
                "List-Unsubscribe": f"<{unsubscribe_url}>",
                "List-Unsubscribe-Post": "List-Unsubscribe=One-Click",
            },
            "mail_settings": {
                "sandbox_mode": {
                    "enable": self.sandbox_mode,
                }
            },
        }

        send_attempted_at = datetime.now(timezone.utc)

        try:
            response = httpx.post(
                _SEND_URL,
                json=payload,
                headers=self._auth_headers(),
                timeout=_REQUEST_TIMEOUT,
            )

        except httpx.TransportError as exc:
            logger.warning(
                "Transport failure sending email (tracking_id=%s). "
                "Running a diagnostic status check for recipient=%s "
                "for logging purposes only. This send will NOT be "
                "retried automatically.",
                key,
                to,
            )

            lookback = send_attempted_at - timedelta(
                seconds=_STATUS_CHECK_LOOKBACK_SECONDS
            )

            diagnostic = self.check_status(
                to,
                lookback,
                tracking_id=key,
            )

            logger.error(
                "Email send transport failed (tracking_id=%s). "
                "Diagnostic status check result: %s%s. "
                "This send was NOT retried.",
                key,
                diagnostic.outcome,
                (
                    f" (status={diagnostic.status})"
                    if diagnostic.status
                    else ""
                ),
            )

            raise EmailProviderError(
                f"Email send transport failed (tracking_id={key}); "
                f"outcome is unknown. "
                f"Diagnostic status check: "
                f"{diagnostic.outcome.value}"
                f"{f' (status={diagnostic.status})' if diagnostic.status else ''}. "
                "This was not retried automatically. "
                "Resolve via a separate reconciliation check "
                "before deciding whether to resend."
            ) from exc

        # SendGrid can return 202 for a real send and 200 for sandbox mode.
        if response.status_code in (200, 202):
            logger.info(
                "Email sent (tracking_id=%s, sandbox=%s, http_status=%s)",
                key,
                self.sandbox_mode,
                response.status_code,
            )

            return {
                "tracking_id": key,
                "provider_message_id": response.headers.get(
                    "X-Message-Id"
                ),
                "sandbox": self.sandbox_mode,
                "status": None,
            }

        logger.error(
            "SendGrid API error: HTTP %s - %s (tracking_id=%s)",
            response.status_code,
            response.text,
            key,
        )

        raise EmailProviderAPIError(
            (
                f"SendGrid API failed with HTTP "
                f"{response.status_code}: {response.text}"
            ),
            status_code=response.status_code,
        )
