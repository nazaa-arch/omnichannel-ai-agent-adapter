"""Unit tests for canonical data models and envelopes."""

import pytest

from omnichannel_adapter.models import (
    ChannelType,
    DeliveryResult,
    DispatchReport,
    InboundMessage,
    MediaAttachment,
    OutboundMessage,
    QuickReply,
    RoutingPolicy,
)


def test_channel_type_and_routing_policy_coerce() -> None:
    assert ChannelType.coerce("WEB") == ChannelType.WEB
    assert ChannelType.coerce(" whatsapp ") == ChannelType.WHATSAPP
    assert ChannelType.coerce("telegram") == ChannelType.TELEGRAM
    assert ChannelType.coerce("slack") == ChannelType.SLACK
    assert ChannelType.coerce("webhook") == ChannelType.WEBHOOK
    assert ChannelType.coerce(ChannelType.RCS) == ChannelType.RCS
    with pytest.raises(ValueError):
        ChannelType.coerce("fax")

    assert RoutingPolicy.coerce("direct") == RoutingPolicy.DIRECT
    assert RoutingPolicy.coerce("FAILOVER") == RoutingPolicy.FAILOVER
    assert RoutingPolicy.coerce("fan-out") == RoutingPolicy.FAN_OUT
    with pytest.raises(ValueError):
        RoutingPolicy.coerce("broadcast_unknown")


def test_inbound_outbound_and_delivery_roundtrip() -> None:
    att = MediaAttachment(
        kind="image",
        url="https://example.com/a.png",
        mime_type="image/png",
        size_bytes=2048,
        caption="Alert screenshot",
    )
    inbound = InboundMessage(
        channel=ChannelType.WHATSAPP,
        user_id="6281234567890",
        conversation_id="6281234567890",
        text="hello",
        attachments=[att],
        thread_id="wamid.parent",
        session_id="wa:6281234567890",
        correlation_id="corr_abc123",
    )
    inbound_dict = inbound.to_dict()
    assert inbound_dict["channel"] == "whatsapp"
    assert inbound_dict["thread_id"] == "wamid.parent"
    assert inbound_dict["correlation_id"] == "corr_abc123"
    assert inbound_dict["attachments"][0]["size_bytes"] == 2048

    outbound = OutboundMessage(
        conversation_id="c1",
        text="hi there",
        quick_replies=[QuickReply(label="Docs", payload="DOCS", action_type="url", url="https://example.com")],
        attachments=[att],
        thread_id="th_1",
        correlation_id="corr_abc123",
        idempotency_key="idem_001",
        priority="critical",
    )
    restored = OutboundMessage.from_dict(outbound.to_dict())
    assert restored.idempotency_key == "idem_001"
    assert restored.priority == "critical"
    assert restored.quick_replies[0].url == "https://example.com"
    assert restored.attachments[0].caption == "Alert screenshot"

    delivery = DeliveryResult(
        ok=True,
        channel=ChannelType.TELEGRAM,
        conversation_id="c1",
        status="sent",
        formatted_payload={"text": "hi there"},
        attempts=2,
        idempotency_key="idem_001",
        correlation_id="corr_abc123",
    )
    restored_delivery = DeliveryResult.from_dict(delivery.to_dict())
    assert restored_delivery.attempts == 2
    assert restored_delivery.channel == ChannelType.TELEGRAM

    report = DispatchReport(policy=RoutingPolicy.FAN_OUT, ok=True, results=[delivery], correlation_id="corr_abc123")
    report_dict = report.to_dict()
    assert report_dict["succeeded_channels"] == ["telegram"]
    assert report_dict["failed_channels"] == []
    assert report_dict["dlq_ids"] == []
