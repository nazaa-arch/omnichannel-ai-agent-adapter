"""Unit tests for OmnichannelRouter: webhooks, identity linking, failover, and fan-out policies."""

import json

import pytest

from omnichannel_adapter import (
    ChannelType,
    DeliveryError,
    OmnichannelRouter,
    OutboundMessage,
    PayloadParseError,
    RetryPolicy,
    RoutingPolicy,
    SignatureVerificationError,
    SlackWebhookAdapter,
    TelegramAdapter,
    UnsupportedChannelError,
    WebAdapter,
    WhatsAppAdapter,
    compute_hmac_sha256,
)


def test_end_to_end_webhooks_across_all_channels() -> None:
    router = OmnichannelRouter()

    web_res = router.handle_webhook("web", headers={}, raw_body={"user_id": "u1", "text": "Halo"})
    assert web_res.inbound.channel == ChannelType.WEB
    assert web_res.delivery.status == "dry_run"

    wa_res = router.handle_webhook(
        "whatsapp",
        headers={},
        raw_body={
            "messages": [
                {"from": "628123", "id": "wamid.1", "type": "text", "text": {"body": "cek order"}}
            ]
        },
    )
    assert wa_res.inbound.channel == ChannelType.WHATSAPP
    assert wa_res.delivery.formatted_payload["messaging_product"] == "whatsapp"

    tg_res = router.handle_webhook(
        "telegram",
        headers={},
        raw_body={
            "update_id": 1,
            "message": {"message_id": 2, "from": {"id": 99}, "chat": {"id": 99}, "text": "cek order"},
        },
    )
    assert tg_res.inbound.channel == ChannelType.TELEGRAM
    assert "inline_keyboard" in tg_res.delivery.formatted_payload["reply_markup"]

    slack_res = router.handle_webhook(
        "slack",
        headers={},
        raw_body={"event": {"user": "U1", "channel": "C1", "text": "Halo", "thread_ts": "1700.1"}},
    )
    assert slack_res.inbound.channel == ChannelType.SLACK
    assert slack_res.delivery.formatted_payload["thread_ts"] == "1700.1"

    rcs_res = router.handle_webhook(
        "rcs",
        headers={},
        raw_body={"senderPhoneNumber": "+628111111", "text": "human"},
    )
    assert rcs_res.inbound.channel == ChannelType.RCS
    assert "suggestions" in rcs_res.delivery.formatted_payload["contentMessage"]


def test_ordered_failover_whatsapp_to_telegram() -> None:
    class FailingWhatsApp(WhatsAppAdapter):
        def send(self, message: OutboundMessage, dry_run: bool = True, timeout_seconds: float = 10.0):
            raise DeliveryError("WhatsApp Cloud API outage", status_code=503)

    router = OmnichannelRouter(
        adapters=[FailingWhatsApp(), TelegramAdapter(), WebAdapter()],
        retry_policy=RetryPolicy(max_attempts=2, base_delay_seconds=0.0, jitter_ratio=0.0),
        sleep_fn=lambda _: None,
    )
    router.sessions.link_identity("oncall_1", ChannelType.WHATSAPP, "628111", "628111")
    router.sessions.link_identity("oncall_1", ChannelType.TELEGRAM, "777001", "777001")

    delivery = router.failover_send(
        "oncall_1",
        "P1 Alert: Payment gateway timeout",
        preferred_order=[ChannelType.WHATSAPP, ChannelType.TELEGRAM],
        dry_run=True,
    )
    assert delivery.ok is True
    assert delivery.channel == ChannelType.TELEGRAM
    assert delivery.conversation_id == "777001"
    # Failover succeeded on Telegram, so nothing was dead-lettered
    assert router.ledger.dlq_count(status="queued") == 0


def test_fan_out_broadcast_and_partial_failure_dlq_isolation() -> None:
    class FailingSlack(SlackWebhookAdapter):
        def send(self, message: OutboundMessage, dry_run: bool = True, timeout_seconds: float = 10.0):
            raise DeliveryError("Slack 500 internal error", status_code=500)

    router = OmnichannelRouter(
        adapters=[WhatsAppAdapter(), TelegramAdapter(), FailingSlack()],
        retry_policy=RetryPolicy(max_attempts=2, base_delay_seconds=0.0, jitter_ratio=0.0),
        sleep_fn=lambda _: None,
    )

    report = router.fan_out_send(
        channels=[ChannelType.TELEGRAM, ChannelType.WHATSAPP, ChannelType.SLACK],
        text="CRITICAL: Database primary failover triggered",
        targets={
            ChannelType.TELEGRAM: "99001",
            ChannelType.WHATSAPP: "628123456",
            ChannelType.SLACK: "C_INCIDENTS",
        },
        idempotency_key="inc-2026-001",
        priority="critical",
        dry_run=True,
    )
    assert report.policy == RoutingPolicy.FAN_OUT
    assert report.ok is False  # Slack failed
    assert set(report.succeeded_channels) == {"telegram", "whatsapp"}
    assert report.failed_channels == ["slack"]
    assert len(report.dlq_ids) == 1
    assert router.ledger.dlq_count(status="queued") == 1

    # Re-sending same fan-out idempotency key deduplicates Telegram & WhatsApp
    second = router.fan_out_send(
        channels=[ChannelType.TELEGRAM, ChannelType.WHATSAPP],
        text="CRITICAL: Database primary failover triggered",
        targets={ChannelType.TELEGRAM: "99001", ChannelType.WHATSAPP: "628123456"},
        idempotency_key="inc-2026-001",
        dry_run=True,
    )
    assert second.ok is True
    assert all(r.deduplicated for r in second.results)


async def test_async_concurrent_fan_out() -> None:
    router = OmnichannelRouter()
    report = await router.async_send_message(
        channels=[ChannelType.WHATSAPP, ChannelType.TELEGRAM, ChannelType.SLACK],
        policy=RoutingPolicy.FAN_OUT,
        text="Release v1.0.0 deployed",
        targets={"whatsapp": "628123", "telegram": "1001", "slack": "C_DEPLOY"},
        idempotency_key="deploy-v1",
    )
    assert report.ok is True
    assert len(report.results) == 3
    assert set(report.succeeded_channels) == {"whatsapp", "telegram", "slack"}


def test_webhook_error_paths() -> None:
    secret = "top-secret"
    router = OmnichannelRouter(adapters=[WebAdapter(webhook_secret=secret)])
    body = json.dumps({"user_id": "u1", "text": "hi"}).encode("utf-8")

    with pytest.raises(SignatureVerificationError):
        router.handle_webhook("web", headers={"X-Web-Signature": "sha256=invalid"}, raw_body=body)

    valid_sig = "sha256=" + compute_hmac_sha256(secret, body)
    res = router.handle_webhook("web", headers={"X-Web-Signature": valid_sig}, raw_body=body)
    assert res.delivery.ok is True

    with pytest.raises(UnsupportedChannelError):
        router.handle_webhook("fax", headers={}, raw_body=body)

    with pytest.raises(PayloadParseError):
        router.handle_webhook(
            "web",
            headers={"X-Web-Signature": "sha256=" + compute_hmac_sha256(secret, b"not-json")},
            raw_body=b"not-json",
        )
