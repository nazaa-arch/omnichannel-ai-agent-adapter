"""Unit tests for WhatsApp, Telegram, Slack, Generic Webhook, Web, and RCS adapters."""

import json
import time

import pytest

from omnichannel_adapter.adapters import (
    GenericWebhookAdapter,
    RCSAdapter,
    SlackWebhookAdapter,
    TelegramAdapter,
    WebAdapter,
    WhatsAppAdapter,
    compute_hmac_sha256,
    compute_slack_signature,
    split_text,
)
from omnichannel_adapter.exceptions import DeliveryError, PayloadParseError
from omnichannel_adapter.models import ChannelType, MediaAttachment, OutboundMessage, QuickReply


class TestWhatsAppAdapter:
    def test_hmac_sha256_signature_verification(self) -> None:
        adapter = WhatsAppAdapter(app_secret="wa-app-secret")
        body = b'{"object":"whatsapp_business_account","entry":[]}'
        sig = "sha256=" + compute_hmac_sha256("wa-app-secret", body)
        assert adapter.verify_signature({"X-Hub-Signature-256": sig}, body)
        assert not adapter.verify_signature({"X-Hub-Signature-256": "sha256=invalid"}, body)
        assert not adapter.verify_signature({}, body)

    def test_parse_text_interactive_and_media_inbound(self) -> None:
        adapter = WhatsAppAdapter()
        text_payload = {
            "object": "whatsapp_business_account",
            "entry": [
                {
                    "changes": [
                        {
                            "value": {
                                "metadata": {"phone_number_id": "1001", "display_phone_number": "15550001"},
                                "contacts": [{"profile": {"name": "Naza"}}],
                                "messages": [
                                    {
                                        "from": "6281234567890",
                                        "id": "wamid.100",
                                        "timestamp": "1797440000",
                                        "type": "text",
                                        "context": {"id": "wamid.root"},
                                        "text": {"body": "Server CPU 98%"},
                                    }
                                ],
                            }
                        }
                    ]
                }
            ],
        }
        inbound = adapter.parse_inbound(text_payload)
        assert inbound.channel == ChannelType.WHATSAPP
        assert inbound.user_id == "6281234567890"
        assert inbound.text == "Server CPU 98%"
        assert inbound.thread_id == "wamid.root"
        assert inbound.metadata["profile_name"] == "Naza"

        interactive_payload = {
            "messages": [
                {
                    "from": "6281234567890",
                    "id": "wamid.101",
                    "type": "interactive",
                    "interactive": {"button_reply": {"id": "ACK_INCIDENT", "title": "Acknowledge"}},
                }
            ]
        }
        cb = adapter.parse_inbound(interactive_payload)
        assert cb.postback_payload == "ACK_INCIDENT"
        assert cb.text == "Acknowledge"

        media_payload = {
            "messages": [
                {
                    "from": "6281234567890",
                    "id": "wamid.102",
                    "type": "document",
                    "document": {
                        "id": "media_99",
                        "mime_type": "application/pdf",
                        "filename": "report.pdf",
                        "caption": "Incident PDF",
                    },
                }
            ]
        }
        doc_in = adapter.parse_inbound(media_payload)
        assert doc_in.attachments[0].kind == "file"
        assert doc_in.attachments[0].filename == "report.pdf"
        assert doc_in.text == "Incident PDF"

    def test_format_outbound_text_interactive_and_media(self) -> None:
        adapter = WhatsAppAdapter(access_token="tok", phone_number_id="1001")
        assert adapter.delivery_endpoint(OutboundMessage(conversation_id="6281", text="hi")) == (
            "https://graph.facebook.com/v21.0/1001/messages"
        )

        text_out = adapter.format_outbound(
            OutboundMessage(conversation_id="6281", text="Alert!", thread_id="wamid.root")
        )
        assert text_out["type"] == "text"
        assert text_out["context"] == {"message_id": "wamid.root"}

        interactive_out = adapter.format_outbound(
            OutboundMessage(
                conversation_id="6281",
                text="Choose action",
                quick_replies=[
                    QuickReply(label="Acknowledge", payload="ACK"),
                    QuickReply(label="Escalate", payload="ESC"),
                ],
            )
        )
        assert interactive_out["type"] == "interactive"
        assert len(interactive_out["interactive"]["action"]["buttons"]) == 2

        media_out = adapter.format_outbound(
            OutboundMessage(
                conversation_id="6281",
                text="Graph attached",
                attachments=[MediaAttachment(kind="image", url="https://cdn.example/cpu.png")],
            )
        )
        assert media_out["type"] == "image"
        assert media_out["image"]["link"] == "https://cdn.example/cpu.png"
        assert media_out["image"]["caption"] == "Graph attached"


class TestSlackAndGenericWebhookAdapters:
    def test_slack_v0_signature_and_replay_window(self) -> None:
        adapter = SlackWebhookAdapter(signing_secret="slack-sec", max_timestamp_skew_seconds=300)
        body = b'{"event":{"user":"U1","channel":"C1","text":"hi"}}'
        now_ts = str(int(time.time()))
        valid_sig = compute_slack_signature("slack-sec", now_ts, body)
        assert adapter.verify_signature(
            {"X-Slack-Signature": valid_sig, "X-Slack-Request-Timestamp": now_ts}, body
        )
        assert not adapter.verify_signature(
            {"X-Slack-Signature": "v0=wrong", "X-Slack-Request-Timestamp": now_ts}, body
        )
        # Expired timestamp rejected
        old_ts = str(int(time.time()) - 600)
        old_sig = compute_slack_signature("slack-sec", old_ts, body)
        assert not adapter.verify_signature(
            {"X-Slack-Signature": old_sig, "X-Slack-Request-Timestamp": old_ts}, body
        )

    def test_slack_parse_and_format_with_thread_and_blocks(self) -> None:
        adapter = SlackWebhookAdapter(webhook_url="https://hooks.slack.com/services/T/B/X")
        inbound = adapter.parse_inbound(
            {
                "team_id": "T1",
                "event_id": "Ev1",
                "event": {
                    "type": "message",
                    "user": "U123",
                    "channel": "C999",
                    "text": "Deploy failed",
                    "ts": "1700000001.000100",
                    "thread_ts": "1700000000.000050",
                    "files": [
                        {"id": "F1", "name": "trace.png", "mimetype": "image/png", "url_private": "https://files.slack.com/1", "size": 512}
                    ],
                },
            }
        )
        assert inbound.channel == ChannelType.SLACK
        assert inbound.thread_id == "1700000000.000050"
        assert inbound.attachments[0].kind == "image"

        out = adapter.format_outbound(
            OutboundMessage(
                conversation_id="C999",
                text="*CRITICAL*: API latency > 2s",
                thread_id="1700000000.000050",
                correlation_id="corr_99",
                priority="critical",
                quick_replies=[QuickReply(label="Runbook", payload="RUNBOOK", action_type="url", url="https://ops.example/rb")],
                attachments=[MediaAttachment(kind="image", url="https://cdn.example/graph.png", caption="Latency")],
            )
        )
        assert out["thread_ts"] == "1700000000.000050"
        assert len(out["blocks"]) == 3
        assert out["metadata"]["event_payload"]["correlation_id"] == "corr_99"

    def test_generic_webhook_signature_and_roundtrip(self) -> None:
        adapter = GenericWebhookAdapter(webhook_secret="wh-sec", target_url="https://receiver.example/hook")
        body = json.dumps({"user_id": "svc-monitor", "text": "Disk full"}).encode("utf-8")
        sig = "sha256=" + compute_hmac_sha256("wh-sec", body)
        assert adapter.verify_signature({"X-Webhook-Signature": sig}, body)
        assert not adapter.verify_signature({"X-Webhook-Signature": "sha256=bad"}, body)

        inbound = adapter.parse_inbound({"source": "prometheus", "conversation_id": "ops-1", "text": "High memory"})
        assert inbound.channel == ChannelType.WEBHOOK
        assert inbound.user_id == "prometheus"

        formatted = adapter.format_outbound(
            OutboundMessage(conversation_id="ops-1", text="Acknowledged", idempotency_key="k1", priority="high")
        )
        assert formatted["idempotency_key"] == "k1"
        assert formatted["priority"] == "high"


class TestWebTelegramRCSAdapters:
    def test_web_signature_parse_and_format(self) -> None:
        adapter = WebAdapter(webhook_secret="super-secret")
        body = json.dumps({"user_id": "u1", "text": "hi"}).encode("utf-8")
        sig = "sha256=" + compute_hmac_sha256("super-secret", body)
        assert adapter.verify_signature({"X-Web-Signature": sig}, body)
        assert not adapter.verify_signature({"X-Web-Signature": "sha256=bad"}, body)

        inbound = adapter.parse_inbound(
            {
                "user_id": "u_web",
                "conversation_id": "conv_99",
                "thread_id": "th_web_1",
                "correlation_id": "corr_web_1",
                "text": "Lihat invoice ini",
                "attachments": [{"kind": "file", "url": "https://cdn.example.com/inv.pdf", "filename": "inv.pdf"}],
            }
        )
        assert inbound.thread_id == "th_web_1"
        assert inbound.correlation_id == "corr_web_1"
        assert inbound.attachments[0].filename == "inv.pdf"

        with pytest.raises(PayloadParseError):
            adapter.parse_inbound({"text": "no user"})

    def test_telegram_secret_token_threads_and_keyboard(self) -> None:
        adapter = TelegramAdapter(secret_token="tg-secret-123")
        assert adapter.verify_signature({"X-Telegram-Bot-Api-Secret-Token": "tg-secret-123"}, b"{}")
        assert not adapter.verify_signature({"X-Telegram-Bot-Api-Secret-Token": "wrong"}, b"{}")

        msg_inbound = adapter.parse_inbound(
            {
                "update_id": 10,
                "message": {
                    "message_id": 77,
                    "message_thread_id": 555,
                    "from": {"id": 12345, "username": "naza"},
                    "chat": {"id": 12345, "type": "supergroup"},
                    "date": 1797440000,
                    "caption": "Bukti transfer",
                    "photo": [{"file_id": "small"}, {"file_id": "large", "file_size": 4096}],
                },
            }
        )
        assert msg_inbound.thread_id == "555"
        assert msg_inbound.attachments[0].file_id == "large"

        payload = adapter.format_outbound(
            OutboundMessage(
                conversation_id="12345",
                text="Pilih aksi:",
                thread_id="555",
                reply_to_message_id="77",
                quick_replies=[
                    QuickReply(label="Order", payload="CHECK_ORDER"),
                    QuickReply(label="Docs", payload="DOCS", action_type="url", url="https://example.com"),
                ],
            )
        )
        assert payload["message_thread_id"] == 555
        assert payload["reply_parameters"] == {"message_id": 77}
        assert payload["reply_markup"]["inline_keyboard"][0][1]["url"] == "https://example.com"

        with pytest.raises(DeliveryError):
            TelegramAdapter(bot_token=None).send(OutboundMessage(conversation_id="1", text="hi"), dry_run=False)

    def test_rcs_and_chunking(self) -> None:
        adapter = RCSAdapter(webhook_secret="rcs-secret", agent_id="brand-bot")
        body = b'{"senderPhoneNumber":"+628111","text":"hi"}'
        digest = compute_hmac_sha256("rcs-secret", body)
        assert adapter.verify_signature({"X-Goog-Signature": digest}, body)
        assert adapter.verify_signature({"X-RCS-Signature": f"sha256={digest}"}, body)

        parts = split_text("alpha beta gamma delta epsilon", 12)
        assert all(len(p) <= 12 for p in parts)
        assert " ".join(parts) == "alpha beta gamma delta epsilon"

        long_msg = OutboundMessage(
            conversation_id="+628111",
            text=("halo " * 700).strip(),
            quick_replies=[QuickReply(label="Menu", payload="/start")],
        )
        chunks = adapter.prepare_outbound_chunks(long_msg)
        assert len(chunks) > 1
        assert chunks[0].quick_replies == []
        assert len(chunks[-1].quick_replies) == 1
