"""Unit tests for canonical data models."""

import unittest

from omnichannel_adapter.models import (
    ChannelType,
    DeliveryResult,
    InboundMessage,
    MediaAttachment,
    OutboundMessage,
    QuickReply,
)


class TestModels(unittest.TestCase):
    def test_channel_type_coerce(self) -> None:
        self.assertEqual(ChannelType.coerce("WEB"), ChannelType.WEB)
        self.assertEqual(ChannelType.coerce(" telegram "), ChannelType.TELEGRAM)
        self.assertEqual(ChannelType.coerce(ChannelType.RCS), ChannelType.RCS)
        with self.assertRaises(ValueError):
            ChannelType.coerce("whatsapp")

    def test_inbound_and_outbound_serialization(self) -> None:
        att = MediaAttachment(kind="image", url="https://example.com/a.png", mime_type="image/png")
        inbound = InboundMessage(
            channel=ChannelType.WEB,
            user_id="u1",
            conversation_id="c1",
            text="hello",
            attachments=[att],
        )
        inbound_dict = inbound.to_dict()
        self.assertEqual(inbound_dict["channel"], "web")
        self.assertEqual(inbound_dict["attachments"][0]["kind"], "image")

        outbound = OutboundMessage(
            conversation_id="c1",
            text="hi there",
            quick_replies=[QuickReply(label="Docs", payload="DOCS", action_type="url", url="https://example.com")],
        )
        out_dict = outbound.to_dict()
        self.assertEqual(out_dict["quick_replies"][0]["url"], "https://example.com")

        delivery = DeliveryResult(
            ok=True,
            channel=ChannelType.WEB,
            conversation_id="c1",
            status="dry_run",
            formatted_payload={"text": "hi there"},
        )
        self.assertEqual(delivery.to_dict()["status"], "dry_run")


if __name__ == "__main__":
    unittest.main()
