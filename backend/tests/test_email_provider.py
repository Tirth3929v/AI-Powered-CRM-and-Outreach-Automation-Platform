
from datetime import datetime, timezone
from unittest.mock import MagicMock, patch

import httpx
import pytest

from backend.app.integrations.email_provider import (
    EmailProviderClient,
    EmailProviderAPIError,
    EmailProviderError,
    StatusCheckOutcome,
)


def _make_client(sandbox_mode=None, environment="development"):
    with patch.dict(
        "os.environ",
        {
            "ENVIRONMENT": environment,
            "EMAIL_PROVIDER_API_KEY": "test-key",
            "EMAIL_SANDBOX_MODE": "false",
        },
        clear=False,
    ):
        return EmailProviderClient(sandbox_mode=sandbox_mode)


def _accepted_response():
    response = MagicMock()
    response.status_code = 202
    return response


def _sandbox_accepted_response():
    """
    SendGrid's real API returns HTTP 200 (not 202) for a sandbox-mode send.
    This caught a bug where the client only recognized 202 as success.
    """
    response = MagicMock()
    response.status_code = 200
    return response


def _activity_response(status_code=200, messages=None):
    response = MagicMock()
    response.status_code = status_code
    response.json.return_value = {
        "messages": messages if messages is not None else []
    }
    return response


def _single_message_response(status_code=200, unique_args=""):
    response = MagicMock()
    response.status_code = status_code
    response.json.return_value = {"unique_args": unique_args}
    return response


def test_sandbox_mode_defaults_true_outside_production():
    client = _make_client(environment="development")
    assert client.sandbox_mode is True


def test_sandbox_mode_defaults_false_in_production():
    client = _make_client(environment="production")
    assert client.sandbox_mode is False


def test_sandbox_mode_can_be_enabled_in_production_from_environment():
    with patch.dict(
        "os.environ",
        {
            "ENVIRONMENT": "production",
            "EMAIL_PROVIDER_API_KEY": "test-key",
            "EMAIL_SANDBOX_MODE": "true",
        },
        clear=False,
    ):
        client = EmailProviderClient()
    assert client.sandbox_mode is True


def test_sandbox_override_cannot_disable_sandbox_outside_production():
    client = _make_client(sandbox_mode=False, environment="development")
    assert client.sandbox_mode is True


def test_sandbox_override_can_force_sandbox_on_in_production():
    client = _make_client(sandbox_mode=True, environment="production")
    assert client.sandbox_mode is True


def test_non_production_send_enables_sendgrid_sandbox_mode():
    """
    SendGrid sandbox mode tells the provider not to deliver the message.
    The recipient remains unchanged; the sandbox flag prevents delivery.
    """
    client = _make_client()
    with patch(
        "backend.app.integrations.email_provider.httpx.post",
        return_value=_accepted_response(),
    ) as mock_post:
        client.send(
            to="real-user@example.com",
            subject="Subject",
            html="<p>Hi</p>",
            unsubscribe_url="https://example.com/unsubscribe",
        )

    payload = mock_post.call_args.kwargs["json"]
    assert payload["personalizations"][0]["to"] == [
        {"email": "real-user@example.com"}
    ]
    assert payload["mail_settings"]["sandbox_mode"]["enable"] is True


def test_production_send_disables_sendgrid_sandbox_mode():
    client = _make_client(environment="production")
    with patch(
        "backend.app.integrations.email_provider.httpx.post",
        return_value=_accepted_response(),
    ) as mock_post:
        client.send(
            to="real-user@example.com",
            subject="Subject",
            html="<p>Hi</p>",
            unsubscribe_url="https://example.com/unsubscribe",
        )

    payload = mock_post.call_args.kwargs["json"]
    assert payload["mail_settings"]["sandbox_mode"]["enable"] is False


def test_list_unsubscribe_headers_are_set():
    client = _make_client()
    with patch(
        "backend.app.integrations.email_provider.httpx.post",
        return_value=_accepted_response(),
    ) as mock_post:
        client.send(
            to="real-user@example.com",
            subject="Subject",
            html="<p>Hi</p>",
            unsubscribe_url="https://example.com/unsubscribe?id=abc",
        )

    headers = mock_post.call_args.kwargs["json"]["headers"]
    assert headers["List-Unsubscribe"] == (
        "<https://example.com/unsubscribe?id=abc>"
    )
    assert headers["List-Unsubscribe-Post"] == "List-Unsubscribe=One-Click"


def test_tracking_id_is_attached_via_custom_args():
    client = _make_client()
    with patch(
        "backend.app.integrations.email_provider.httpx.post",
        return_value=_accepted_response(),
    ) as mock_post:
        result = client.send(
            to="real-user@example.com",
            subject="Subject",
            html="<p>Hi</p>",
            unsubscribe_url="https://example.com/unsubscribe",
            tracking_id="fixed-id",
        )

    custom_args = mock_post.call_args.kwargs["json"]["personalizations"][0][
        "custom_args"
    ]
    assert custom_args == {"tracking_id": "fixed-id"}
    assert result["tracking_id"] == "fixed-id"


def test_successful_send_returns_202_acceptance():
    client = _make_client()
    with patch(
        "backend.app.integrations.email_provider.httpx.post",
        return_value=_accepted_response(),
    ):
        result = client.send(
            to="real-user@example.com",
            subject="Subject",
            html="<p>Hi</p>",
            unsubscribe_url="https://example.com/unsubscribe",
        )

    assert result["sandbox"] is True
    assert result["status"] is None


def test_sandbox_mode_200_response_is_also_treated_as_success():
    """
    SendGrid can return HTTP 200 for sandbox-mode sends.
    The client must accept this as success, not only HTTP 202.
    """
    client = _make_client()
    with patch(
        "backend.app.integrations.email_provider.httpx.post",
        return_value=_sandbox_accepted_response(),
    ):
        result = client.send(
            to="real-user@example.com",
            subject="Subject",
            html="<p>Hi</p>",
            unsubscribe_url="https://example.com/unsubscribe",
        )

    assert result["sandbox"] is True
    assert result["status"] is None


def test_missing_api_key_raises_before_any_network_call():
    client = EmailProviderClient(api_key="")
    with patch(
        "backend.app.integrations.email_provider.httpx.post"
    ) as mock_post:
        with pytest.raises(ValueError):
            client.send(
                to="real-user@example.com",
                subject="Subject",
                html="<p>Hi</p>",
                unsubscribe_url="https://example.com/unsubscribe",
            )

    mock_post.assert_not_called()


def test_provider_error_response_raises_without_retrying():
    client = _make_client()
    error_response = MagicMock()
    error_response.status_code = 400
    error_response.text = "Invalid recipient"

    with patch(
        "backend.app.integrations.email_provider.httpx.post",
        return_value=error_response,
    ) as mock_post:
        with pytest.raises(EmailProviderAPIError) as exc_info:
            client.send(
                to="real-user@example.com",
                subject="Subject",
                html="<p>Hi</p>",
                unsubscribe_url="https://example.com/unsubscribe",
            )

    assert mock_post.call_count == 1
    assert exc_info.value.status_code == 400


def test_non_timeout_transport_error_is_unknown_and_never_retried():
    client = _make_client()
    with patch(
        "backend.app.integrations.email_provider.httpx.post",
        side_effect=httpx.ConnectError("simulated connection failure"),
    ) as mock_post, patch(
        "backend.app.integrations.email_provider.httpx.get",
        return_value=_activity_response(messages=[]),
    ) as mock_get:
        with pytest.raises(
            EmailProviderError, match="outcome is unknown"
        ):
            client.send(
                to="real-user@example.com",
                subject="Subject",
                html="<p>Hi</p>",
                unsubscribe_url="https://example.com/unsubscribe",
            )

    assert mock_post.call_count == 1
    assert mock_get.call_count == 1


# ---------------------------------------------------------------------------
# check_status() — without a tracking_id: best-effort, recipient+time only
# ---------------------------------------------------------------------------

def test_check_status_without_tracking_id_confirms_found():
    client = _make_client()
    with patch(
        "backend.app.integrations.email_provider.httpx.get",
        return_value=_activity_response(
            messages=[{"status": "delivered", "msg_id": "m1"}]
        ),
    ):
        result = client.check_status(
            "real-user@example.com", datetime.now(timezone.utc)
        )

    assert result.outcome is StatusCheckOutcome.CONFIRMED_FOUND
    assert result.status == "delivered"


def test_check_status_confirms_not_found_when_no_message_matches():
    client = _make_client()
    with patch(
        "backend.app.integrations.email_provider.httpx.get",
        return_value=_activity_response(messages=[]),
    ):
        result = client.check_status(
            "real-user@example.com", datetime.now(timezone.utc)
        )

    assert result.outcome is StatusCheckOutcome.CONFIRMED_NOT_FOUND


def test_check_status_is_inconclusive_on_non_200():
    """A non-200 response means the lookup failed, not that no record exists."""
    client = _make_client()
    with patch(
        "backend.app.integrations.email_provider.httpx.get",
        return_value=_activity_response(status_code=500),
    ):
        result = client.check_status(
            "real-user@example.com", datetime.now(timezone.utc)
        )

    assert result.outcome is StatusCheckOutcome.INCONCLUSIVE


def test_check_status_is_inconclusive_on_network_error():
    """A network error means the result is unknown."""
    client = _make_client()
    with patch(
        "backend.app.integrations.email_provider.httpx.get",
        side_effect=httpx.ConnectError("boom"),
    ):
        result = client.check_status(
            "real-user@example.com", datetime.now(timezone.utc)
        )

    assert result.outcome is StatusCheckOutcome.INCONCLUSIVE


def test_check_status_queries_the_real_recipient_and_a_time_filter():
    client = _make_client()
    with patch(
        "backend.app.integrations.email_provider.httpx.get",
        return_value=_activity_response(messages=[]),
    ) as mock_get:
        client.check_status(
            "specific-user@example.com", datetime.now(timezone.utc)
        )

    query = mock_get.call_args.kwargs["params"]["query"]
    assert "specific-user@example.com" in query
    assert "last_event_time" in query


def test_check_status_escapes_quotes_in_the_recipient_address():
    """
    A recipient address containing a double quote must not break the query.
    """
    client = _make_client()
    with patch(
        "backend.app.integrations.email_provider.httpx.get",
        return_value=_activity_response(messages=[]),
    ) as mock_get:
        client.check_status(
            'weird"user@example.com', datetime.now(timezone.utc)
        )

    query = mock_get.call_args.kwargs["params"]["query"]
    assert 'weird\\"user@example.com' in query
    assert 'to_email="weird"user@example.com"' not in query


def test_check_status_is_inconclusive_when_a_candidate_has_no_msg_id():
    """
    A candidate without msg_id cannot be verified and must not be silently
    treated as a non-match.
    """
    client = _make_client()
    with patch(
        "backend.app.integrations.email_provider.httpx.get",
        return_value=_activity_response(
            messages=[{"status": "delivered"}]
        ),
    ):
        result = client.check_status(
            "real-user@example.com",
            datetime.now(timezone.utc),
            tracking_id="our-actual-id",
        )

    assert result.outcome is StatusCheckOutcome.INCONCLUSIVE


# ---------------------------------------------------------------------------
# check_status() — WITH a tracking_id: verify the exact value
# ---------------------------------------------------------------------------

def test_check_status_with_tracking_id_rejects_a_coincidental_same_recipient_match():
    client = _make_client()

    def get_side_effect(url, headers, timeout, params=None):
        if params is not None:
            return _activity_response(
                messages=[{"status": "delivered", "msg_id": "m1"}]
            )
        return _single_message_response(
            unique_args='{"tracking_id": "some-other-send"}'
        )

    with patch(
        "backend.app.integrations.email_provider.httpx.get",
        side_effect=get_side_effect,
    ):
        result = client.check_status(
            "real-user@example.com",
            datetime.now(timezone.utc),
            tracking_id="our-actual-id",
        )

    assert result.outcome is StatusCheckOutcome.CONFIRMED_NOT_FOUND


def test_check_status_with_tracking_id_rejects_a_substring_match():
    """
    A tracking ID that is only a substring of another value must not match.
    """
    client = _make_client()

    def get_side_effect(url, headers, timeout, params=None):
        if params is not None:
            return _activity_response(
                messages=[{"status": "delivered", "msg_id": "m1"}]
            )
        return _single_message_response(
            unique_args='{"tracking_id": "abc-unrelated-send"}'
        )

    with patch(
        "backend.app.integrations.email_provider.httpx.get",
        side_effect=get_side_effect,
    ):
        result = client.check_status(
            "real-user@example.com",
            datetime.now(timezone.utc),
            tracking_id="abc",
        )

    assert result.outcome is StatusCheckOutcome.CONFIRMED_NOT_FOUND


def test_check_status_with_tracking_id_accepts_a_genuine_exact_match():
    client = _make_client()

    def get_side_effect(url, headers, timeout, params=None):
        if params is not None:
            return _activity_response(
                messages=[{"status": "delivered", "msg_id": "m1"}]
            )
        return _single_message_response(
            unique_args='{"tracking_id": "our-actual-id"}'
        )

    with patch(
        "backend.app.integrations.email_provider.httpx.get",
        side_effect=get_side_effect,
    ):
        result = client.check_status(
            "real-user@example.com",
            datetime.now(timezone.utc),
            tracking_id="our-actual-id",
        )

    assert result.outcome is StatusCheckOutcome.CONFIRMED_FOUND
    assert result.status == "delivered"


def test_check_status_parses_sendgrids_documented_single_quote_style():
    """
    The parser must handle SendGrid unique_args represented using
    single-quoted Python-literal syntax as well as JSON.
    """
    client = _make_client()

    def get_side_effect(url, headers, timeout, params=None):
        if params is not None:
            return _activity_response(
                messages=[{"status": "delivered", "msg_id": "m1"}]
            )
        return _single_message_response(
            unique_args="{'tracking_id': 'our-actual-id'}"
        )

    with patch(
        "backend.app.integrations.email_provider.httpx.get",
        side_effect=get_side_effect,
    ):
        result = client.check_status(
            "real-user@example.com",
            datetime.now(timezone.utc),
            tracking_id="our-actual-id",
        )

    assert result.outcome is StatusCheckOutcome.CONFIRMED_FOUND


def test_check_status_with_tracking_id_checks_multiple_candidates_until_a_match_is_found():
    client = _make_client()

    def get_side_effect(url, headers, timeout, params=None):
        if params is not None:
            return _activity_response(
                messages=[
                    {"status": "bounced", "msg_id": "m1"},
                    {"status": "delivered", "msg_id": "m2"},
                ]
            )
        if url.endswith("/m1"):
            return _single_message_response(
                unique_args='{"tracking_id": "someone-elses-send"}'
            )
        return _single_message_response(
            unique_args='{"tracking_id": "our-actual-id"}'
        )

    with patch(
        "backend.app.integrations.email_provider.httpx.get",
        side_effect=get_side_effect,
    ):
        result = client.check_status(
            "real-user@example.com",
            datetime.now(timezone.utc),
            tracking_id="our-actual-id",
        )

    assert result.outcome is StatusCheckOutcome.CONFIRMED_FOUND
    assert result.status == "delivered"


def test_check_status_with_tracking_id_is_inconclusive_if_verification_lookup_fails():
    client = _make_client()

    def get_side_effect(url, headers, timeout, params=None):
        if params is not None:
            return _activity_response(
                messages=[{"status": "delivered", "msg_id": "m1"}]
            )
        raise httpx.ConnectError("boom")

    with patch(
        "backend.app.integrations.email_provider.httpx.get",
        side_effect=get_side_effect,
    ):
        result = client.check_status(
            "real-user@example.com",
            datetime.now(timezone.utc),
            tracking_id="our-actual-id",
        )

    assert result.outcome is StatusCheckOutcome.INCONCLUSIVE


def test_check_status_with_tracking_id_is_inconclusive_if_unique_args_is_unparseable():
    """Unparseable unique_args must result in an inconclusive status."""
    client = _make_client()

    def get_side_effect(url, headers, timeout, params=None):
        if params is not None:
            return _activity_response(
                messages=[{"status": "delivered", "msg_id": "m1"}]
            )
        return _single_message_response(
            unique_args="not valid json or python at all {{{"
        )

    with patch(
        "backend.app.integrations.email_provider.httpx.get",
        side_effect=get_side_effect,
    ):
        result = client.check_status(
            "real-user@example.com",
            datetime.now(timezone.utc),
            tracking_id="our-actual-id",
        )

    assert result.outcome is StatusCheckOutcome.INCONCLUSIVE


def test_check_status_with_tracking_id_still_finds_a_match_despite_one_failed_candidate():
    client = _make_client()

    def get_side_effect(url, headers, timeout, params=None):
        if params is not None:
            return _activity_response(
                messages=[
                    {"status": "bounced", "msg_id": "m1"},
                    {"status": "delivered", "msg_id": "m2"},
                ]
            )
        if url.endswith("/m1"):
            raise httpx.ConnectError("boom")
        return _single_message_response(
            unique_args='{"tracking_id": "our-actual-id"}'
        )

    with patch(
        "backend.app.integrations.email_provider.httpx.get",
        side_effect=get_side_effect,
    ):
        result = client.check_status(
            "real-user@example.com",
            datetime.now(timezone.utc),
            tracking_id="our-actual-id",
        )

    assert result.outcome is StatusCheckOutcome.CONFIRMED_FOUND
    assert result.status == "delivered"


# ---------------------------------------------------------------------------
# Timeout handling: send() NEVER retries automatically.
# ---------------------------------------------------------------------------

def test_timeout_makes_exactly_one_real_send_attempt_never_more():
    """
    A timeout must never cause a second real POST to the send endpoint.
    """
    client = _make_client()
    send_calls = {"n": 0}

    def post_side_effect(url, json, headers, timeout):
        if url.endswith("/mail/send"):
            send_calls["n"] += 1
            raise httpx.TimeoutException("simulated timeout")
        raise AssertionError(f"Unexpected POST to {url}")

    with patch(
        "backend.app.integrations.email_provider.httpx.post",
        side_effect=post_side_effect,
    ):
        with patch(
            "backend.app.integrations.email_provider.httpx.get",
            return_value=_activity_response(messages=[]),
        ):
            with pytest.raises(EmailProviderError):
                client.send(
                    to="real-user@example.com",
                    subject="Subject",
                    html="<p>Hi</p>",
                    unsubscribe_url="https://example.com/unsubscribe",
                )

    assert send_calls["n"] == 1


def test_timeout_always_raises_even_when_diagnostic_check_confirms_not_found():
    """
    A confirmed-not-found diagnostic result must not authorize a retry.
    """
    client = _make_client()
    send_calls = {"n": 0}

    def post_side_effect(url, json, headers, timeout):
        if url.endswith("/mail/send"):
            send_calls["n"] += 1
            raise httpx.TimeoutException("simulated timeout")
        raise AssertionError(f"Unexpected POST to {url}")

    with patch(
        "backend.app.integrations.email_provider.httpx.post",
        side_effect=post_side_effect,
    ):
        with patch(
            "backend.app.integrations.email_provider.httpx.get",
            return_value=_activity_response(messages=[]),
        ):
            with pytest.raises(EmailProviderError):
                client.send(
                    to="real-user@example.com",
                    subject="Subject",
                    html="<p>Hi</p>",
                    unsubscribe_url="https://example.com/unsubscribe",
                )

    assert send_calls["n"] == 1


def test_timeout_always_raises_even_when_diagnostic_check_confirms_found():
    """
    Even if the diagnostic lookup finds the send, send() must raise.
    """
    client = _make_client()
    send_calls = {"n": 0}

    def post_side_effect(url, json, headers, timeout):
        if url.endswith("/mail/send"):
            send_calls["n"] += 1
            raise httpx.TimeoutException("simulated timeout")
        raise AssertionError(f"Unexpected POST to {url}")

    def get_side_effect(url, headers, timeout, params=None):
        if params is not None:
            return _activity_response(
                messages=[{"status": "delivered", "msg_id": "m1"}]
            )
        return _single_message_response(
            unique_args='{"tracking_id": "our-actual-id"}'
        )

    with patch(
        "backend.app.integrations.email_provider.httpx.post",
        side_effect=post_side_effect,
    ):
        with patch(
            "backend.app.integrations.email_provider.httpx.get",
            side_effect=get_side_effect,
        ):
            with pytest.raises(EmailProviderError) as exc_info:
                client.send(
                    to="real-user@example.com",
                    subject="Subject",
                    html="<p>Hi</p>",
                    unsubscribe_url="https://example.com/unsubscribe",
                    tracking_id="our-actual-id",
                )

    assert send_calls["n"] == 1
    assert "confirmed_found" in str(exc_info.value)
    assert "status=delivered" in str(exc_info.value)


def test_timeout_always_raises_even_when_diagnostic_check_itself_fails():
    """A failed diagnostic check must still result in one attempt and a raise."""
    client = _make_client()
    send_calls = {"n": 0}

    def post_side_effect(url, json, headers, timeout):
        if url.endswith("/mail/send"):
            send_calls["n"] += 1
            raise httpx.TimeoutException("simulated timeout")
        raise AssertionError(f"Unexpected POST to {url}")

    with patch(
        "backend.app.integrations.email_provider.httpx.post",
        side_effect=post_side_effect,
    ):
        with patch(
            "backend.app.integrations.email_provider.httpx.get",
            return_value=_activity_response(status_code=500),
        ):
            with pytest.raises(EmailProviderError) as exc_info:
                client.send(
                    to="real-user@example.com",
                    subject="Subject",
                    html="<p>Hi</p>",
                    unsubscribe_url="https://example.com/unsubscribe",
                )

    assert send_calls["n"] == 1
    assert "inconclusive" in str(exc_info.value)


def test_timeout_performs_a_diagnostic_status_check_for_logging_purposes():
    """
    send() runs one diagnostic check on timeout for investigation purposes,
    not to decide whether it should retry.
    """
    client = _make_client()
    calls = []

    def post_side_effect(url, json, headers, timeout):
        if url.endswith("/mail/send"):
            calls.append(url)
            raise httpx.TimeoutException("simulated timeout")
        raise AssertionError(f"Unexpected POST to {url}")

    def get_side_effect(url, headers, timeout, params=None):
        calls.append(url)
        return _activity_response(messages=[])

    with patch(
        "backend.app.integrations.email_provider.httpx.post",
        side_effect=post_side_effect,
    ):
        with patch(
            "backend.app.integrations.email_provider.httpx.get",
            side_effect=get_side_effect,
        ):
            with pytest.raises(EmailProviderError):
                client.send(
                    to="real-user@example.com",
                    subject="Subject",
                    html="<p>Hi</p>",
                    unsubscribe_url="https://example.com/unsubscribe",
                )

    activity_calls = [
        url for url in calls if url.endswith("/v3/messages")
    ]
    assert len(activity_calls) == 1


def test_timeout_error_includes_the_tracking_id_for_later_reconciliation():
    client = _make_client()

    def post_side_effect(url, json, headers, timeout):
        if url.endswith("/mail/send"):
            raise httpx.TimeoutException("simulated timeout")
        raise AssertionError(f"Unexpected POST to {url}")

    with patch(
        "backend.app.integrations.email_provider.httpx.post",
        side_effect=post_side_effect,
    ):
        with patch(
            "backend.app.integrations.email_provider.httpx.get",
            return_value=_activity_response(messages=[]),
        ):
            with pytest.raises(EmailProviderError) as exc_info:
                client.send(
                    to="real-user@example.com",
                    subject="Subject",
                    html="<p>Hi</p>",
                    unsubscribe_url="https://example.com/unsubscribe",
                    tracking_id="my-fixed-tracking-id",
                )

    assert "my-fixed-tracking-id" in str(exc_info.value)


def test_provider_error_is_still_never_retried_and_is_distinct_from_a_timeout():
    """
    A genuine provider error response raises EmailProviderAPIError directly.
    It does not trigger a diagnostic status lookup or a retry.
    """
    client = _make_client()
    error_response = MagicMock()
    error_response.status_code = 400
    error_response.text = "Invalid recipient"

    with patch(
        "backend.app.integrations.email_provider.httpx.post",
        return_value=error_response,
    ) as mock_post:
        with pytest.raises(EmailProviderAPIError):
            client.send(
                to="real-user@example.com",
                subject="Subject",
                html="<p>Hi</p>",
                unsubscribe_url="https://example.com/unsubscribe",
            )

    assert mock_post.call_count == 1
