"""Unit tests for Web, Telegram, and RCS channel adapters."""

import json
import unittest

from omnichannel_adapter.adapters import RCSAdapter, TelegramAdapter, WebAdapter, compute_hmac_sha256, split_text
from omnichannel_adapter.exceptions import DeliveryError, PayloadParseError
from omnichannel_adapter.models import ChannelType, MediaAttachment, OutboundMessage, QuickReply


class TestWebAdapter(unittest.TestCase):
    def test_signature_verification(self) -> None:
        adapter = WebAdapter(webhook_secret="super-secret")
        body = json.dumps({"user_id": "u1", "text": "hi"}).encode("utf-8")
        sig = "sha256=" + compute_hmac_sha256("super-secret", body)
        self.assertTrue(adapter.verify_signature({"X-Web-Signature": sig}, body))
        self.assertFalse(adapter.verify_signature({"X-Web-Signature": "sha256=bad"}, body))

    def test_parse_and_format_with_attachments(self) -> None:
        adapter = WebAdapter()
        inbound = adapter.parse_inbound(
            {
                "user_id": "u_web",
                "conversation_id": "conv_99",
                "text": "Lihat invoice ini",
                "attachments": [{"kind": "file", "url": "https://cdn.example.com/inv.pdf", "filename": "inv.pdf"}],
            }
        )
        self.assertEqual(inbound.channel, ChannelType.WEB)
        self.assertEqual(inbound.conversation_id, "conv_99")
        self.assertEqual(inbound.attachments[0].filename, "inv.pdf")

        formatted = adapter.format_outbound(
            OutboundMessage(
                conversation_id="conv_99",
                text="Siap!",
                quick_replies=[QuickReply(label="Bantuan", payload="HELP")],
            )
        )
        self.assertEqual(formatted["channel"], "web")
        self.assertEqual(formatted["quick_replies"][0]["payload"], "HELP")

    def test_parse_missing_fields_raises(self) -> None:
        adapter = WebAdapter()
        with self.assertRaises(PayloadParseError):
            adapter.parse_inbound({"text": "no user"})
        with self.assertRaises(PayloadParseError):
            adapter.parse_inbound({"user_id": "u1"})


class TestTelegramAdapter(unittest.TestCase):
    def test_secret_token_verification(self) -> None:
        adapter = TelegramAdapter(secret_token="tg-secret-123")
        self.assertTrue(adapter.verify_signature({"X-Telegram-Bot-Api-Secret-Token": "tg-secret-123"}, b"{}"))
        self.assertFalse(adapter.verify_signature({"X-Telegram-Bot-Api-Secret-Token": "wrong"}, b"{}"))

    def test_parse_message_with_photo_and_callback_query(self) -> None:
        adapter = TelegramAdapter()
        msg_inbound = adapter.parse_inbound(
            {
                "update_id": 10,
                "message": {
                    "message_id": 77,
                    "from": {"id": 12345, "username": "naza"},
                    "chat": {"id": 12345, "type": "private"},
                    "date": 1797440000,
                    "caption": "Bukti transfer",
                    "photo": [{"file_id": "small"}, {"file_id": "large"}],
                },
            }
        )
        self.assertEqual(msg_inbound.text, "Bukti transfer")
        self.assertEqual(msg_inbound.attachments[0].file_id, "large")

        cb_inbound = adapter.parse_inbound(
            {
                "update_id": 11,
                "callback_query": {
                    "id": "cb_1",
                    "from": {"id": 12345, "username": "naza"},
                    "message": {"chat": {"id": 12345}},
                    "data": "CHECK_ORDER",
                },
            }
        )
        self.assertEqual(cb_inbound.postback_payload, "CHECK_ORDER")
        self.assertEqual(cb_inbound.text, "CHECK_ORDER")

    def test_format_outbound_inline_keyboard(self) -> None:
        adapter = TelegramAdapter()
        payload = adapter.format_outbound(
            OutboundMessage(
                conversation_id="12345",
                text="Pilih aksi:",
                reply_to_message_id="77",
                quick_replies=[
                    QuickReply(label="Order", payload="CHECK_ORDER"),
                    QuickReply(label="Docs", payload="DOCS", action_type="url", url="https://example.com"),
                    QuickReply(label="Help", payload="HELP"),
                ],
            )
        )
        self.assertEqual(payload["chat_id"], "12345")
        self.assertEqual(payload["reply_parameters"], {"message_id": 77})
        rows = payload["reply_markup"]["inline_keyboard"]
        self.assertEqual(len(rows), 2)
        self.assertEqual(rows[0][1]["url"], "https://example.com")

    def test_live_send_requires_bot_token(self) -> None:
        adapter = TelegramAdapter(bot_token=None)
        with self.assertRaises(DeliveryError):
            adapter.send(OutboundMessage(conversation_id="1", text="hi"), dry_run=False)


class TestRCSAdapter(unittest.TestCase):
    def test_hmac_verification_with_and_without_prefix(self) -> None:
        adapter = RCSAdapter(webhook_secret="rcs-secret")
        body = b'{"senderPhoneNumber":"+628111","text":"hi"}'
        digest = compute_hmac_sha256("rcs-secret", body)
        self.assertTrue(adapter.verify_signature({"X-Goog-Signature": digest}, body))
        self.assertTrue(adapter.verify_signature({"X-RCS-Signature": f"sha256={digest}"}, body))
        self.assertFalse(adapter.verify_signature({"X-Goog-Signature": "bad"}, body))

    def test_parse_suggestion_and_file_and_format_outbound(self) -> None:
        adapter = RCSAdapter(agent_id="brand-bot")
        inbound = adapter.parse_inbound(
            {
                "senderPhoneNumber": "+6281234567890",
                "messageId": "m1",
                "suggestionResponse": {"text": "Cek Order", "postbackData": "CHECK_ORDER"},
                "userFile": {"payload": {"fileUri": "https://rcs.example/img.jpg", "mimeType": "image/jpeg"}},
            }
        )
        self.assertEqual(inbound.user_id, "+6281234567890")
        self.assertEqual(inbound.postback_payload, "CHECK_ORDER")
        self.assertEqual(inbound.attachments[0].kind, "image")

        formatted = adapter.format_outbound(
            OutboundMessage(
                conversation_id="+6281234567890",
                text="Silakan pilih:",
                quick_replies=[
                    QuickReply(label="Label Yang Sangat Panjang Sekali", payload="LONG_BTN"),
                    QuickReply(label="Web", payload="OPEN_WEB", action_type="url", url="https://example.com"),
                ],
                attachments=[MediaAttachment(kind="image", url="https://cdn.example/card.png")],
            )
        )
        self.assertEqual(formatted["agentId"], "brand-bot")
        suggestions = formatted["contentMessage"]["suggestions"]
        self.assertEqual(len(suggestions[0]["reply"]["text"]), 25)
        self.assertEqual(suggestions[1]["action"]["openUrlAction"]["url"], "https://example.com")
        self.assertEqual(formatted["contentMessage"]["contentInfo"]["fileUrl"], "https://cdn.example/card.png")


class TestChunking(unittest.TestCase):
    def test_split_text_respects_boundaries(self) -> None:
        text = "alpha beta gamma delta epsilon"
        parts = split_text(text, 12)
        self.assertTrue(all(len(p) <= 12 for p in parts))
        self.assertEqual(" ".join(parts), text)

    def test_prepare_outbound_chunks_keeps_quick_replies_on_last(self) -> None:
        adapter = RCSAdapter()
        long_text = ("halo " * 700).strip()
        msg = OutboundMessage(
            conversation_id="+628111",
            text=long_text,
            quick_replies=[QuickReply(label="Menu", payload="/start")],
        )
        chunks = adapter.prepare_outbound_chunks(msg)
        self.assertGreater(len(chunks), 1)
        self.assertEqual(chunks[0].quick_replies, [])
        self.assertEqual(len(chunks[-1].quick_replies), 1)


if __name__ == "__main__":
    unittest.main()
