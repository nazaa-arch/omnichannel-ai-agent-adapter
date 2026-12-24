"""Slack Events/Webhook and Generic Webhook channel adapters."""

from __future__ import annotations

import hashlib
import hmac
import time
from typing import Any, Mapping

from ..exceptions import PayloadParseError
from ..models import (
    ChannelCapabilities,
    ChannelType,
    InboundMessage,
    MediaAttachment,
    OutboundMessage,
    utc_now_iso,
)
from .base import ChannelAdapter, normalize_headers, verify_hmac_sha256


def compute_slack_signature(signing_secret: str, timestamp: str, raw_body: bytes) -> str:
    """Compute Slack v0 HMAC-SHA256 signature."""
    basestring = f"v0:{timestamp}:".encode("utf-8") + raw_body
    digest = hmac.new(signing_secret.encode("utf-8"), basestring, hashlib.sha256).hexdigest()
    return f"v0={digest}"


class SlackWebhookAdapter(ChannelAdapter):
    """Adapter for Slack Events API / Incoming Webhooks with v0 signing-secret verification."""

    channel = ChannelType.SLACK

    def __init__(
        self,
        signing_secret: str | None = None,
        webhook_url: str | None = None,
        bot_token: str | None = None,
        max_timestamp_skew_seconds: int = 300,
    ) -> None:
        self.signing_secret = signing_secret
        self.webhook_url = webhook_url
        self.bot_token = bot_token
        self.max_timestamp_skew_seconds = max_timestamp_skew_seconds

    def capabilities(self) -> ChannelCapabilities:
        return ChannelCapabilities(
            max_text_length=4000,
            max_quick_replies=5,
            supports_markdown=True,
            supports_attachments=True,
            supports_url_buttons=True,
            supports_threads=True,
            auth_scheme="x-slack-signature",
        )

    def verify_signature(self, headers: Mapping[str, str] | None, raw_body: bytes) -> bool:
        if not self.signing_secret:
            return True
        norm = normalize_headers(headers)
        slack_sig = norm.get("x-slack-signature", "")
        slack_ts = norm.get("x-slack-request-timestamp", "")
        if slack_sig and slack_ts:
            try:
                ts_int = int(slack_ts)
            except ValueError:
                return False
            if self.max_timestamp_skew_seconds > 0:
                if abs(time.time() - ts_int) > self.max_timestamp_skew_seconds:
                    return False
            expected = compute_slack_signature(self.signing_secret, slack_ts, raw_body)
            return hmac.compare_digest(expected, slack_sig.strip())

        fallback_sig = norm.get("x-webhook-signature") or norm.get("x-hub-signature-256") or ""
        return verify_hmac_sha256(self.signing_secret, raw_body, fallback_sig, prefix="sha256=")

    def parse_inbound(self, payload: dict[str, Any]) -> InboundMessage:
        if not isinstance(payload, dict):
            raise PayloadParseError("Slack payload must be a JSON object.")

        event = payload.get("event") if isinstance(payload.get("event"), dict) else payload
        user_id = str(event.get("user") or event.get("user_id") or "").strip()
        channel_id = str(event.get("channel") or event.get("channel_id") or "").strip()
        if not user_id or not channel_id:
            raise PayloadParseError("Slack event requires 'user' and 'channel'.")

        text = str(event.get("text") or "").strip()
        postback = event.get("action_value") or event.get("postback_payload")
        if not text and postback:
            text = str(postback)

        attachments: list[MediaAttachment] = []
        for file_item in event.get("files") or []:
            if isinstance(file_item, dict):
                mime = str(file_item.get("mimetype") or "")
                kind = "image" if mime.startswith("image/") else "file"
                attachments.append(
                    MediaAttachment(
                        kind=kind,
                        url=str(file_item.get("url_private") or file_item.get("permalink") or ""),
                        file_id=str(file_item.get("id") or ""),
                        mime_type=mime,
                        filename=str(file_item.get("name") or ""),
                        size_bytes=file_item.get("size"),
                    )
                )

        if not text and not attachments:
            raise PayloadParseError("Slack event must include 'text' or 'files'.")

        thread_ts = str(event.get("thread_ts") or "").strip() or None
        msg_ts = str(event.get("ts") or event.get("event_ts") or f"slack_{channel_id}")

        return InboundMessage(
            message_id=msg_ts,
            channel=ChannelType.SLACK,
            user_id=user_id,
            conversation_id=channel_id,
            text=text,
            timestamp=utc_now_iso(),
            attachments=attachments,
            postback_payload=str(postback) if postback is not None else None,
            thread_id=thread_ts,
            session_id=f"slack:{channel_id}:{thread_ts or user_id}",
            metadata={
                "team_id": payload.get("team_id"),
                "event_id": payload.get("event_id"),
                "event_type": event.get("type") or "message",
            },
            raw_payload=dict(payload),
        )

    def format_outbound(self, message: OutboundMessage) -> dict[str, Any]:
        blocks: list[dict[str, Any]] = [
            {
                "type": "section",
                "text": {"type": "mrkdwn", "text": message.text},
            }
        ]
        if message.quick_replies:
            elements: list[dict[str, Any]] = []
            for idx, qr in enumerate(message.quick_replies[:5]):
                btn: dict[str, Any] = {
                    "type": "button",
                    "text": {"type": "plain_text", "text": qr.label[:75]},
                    "action_id": f"action_{idx}_{qr.payload[:40]}",
                    "value": qr.payload,
                }
                if qr.action_type == "url" and qr.url:
                    btn["url"] = qr.url
                elements.append(btn)
            blocks.append({"type": "actions", "elements": elements})

        for att in message.attachments:
            if att.kind == "image" and att.url:
                blocks.append(
                    {
                        "type": "image",
                        "image_url": att.url,
                        "alt_text": att.caption or att.filename or "attachment",
                    }
                )

        payload: dict[str, Any] = {
            "channel": message.conversation_id,
            "text": message.text,
            "blocks": blocks,
        }
        if message.thread_id or message.reply_to_message_id:
            payload["thread_ts"] = message.thread_id or message.reply_to_message_id
        if message.correlation_id:
            payload["metadata"] = {
                "event_type": "omnichannel_message",
                "event_payload": {
                    "correlation_id": message.correlation_id,
                    "priority": message.priority,
                },
            }
        return payload

    def delivery_endpoint(self, message: OutboundMessage) -> str | None:
        if self.webhook_url:
            return self.webhook_url
        if self.bot_token:
            return "https://slack.com/api/chat.postMessage"
        return None

    def delivery_headers(self) -> dict[str, str]:
        headers = {"Content-Type": "application/json"}
        if self.bot_token and not self.webhook_url:
            headers["Authorization"] = f"Bearer {self.bot_token}"
        return headers


class GenericWebhookAdapter(ChannelAdapter):
    """Generic signed HTTP JSON webhook adapter for custom integrations & alert receivers."""

    channel = ChannelType.WEBHOOK

    def __init__(self, webhook_secret: str | None = None, target_url: str | None = None) -> None:
        self.webhook_secret = webhook_secret
        self.target_url = target_url

    def capabilities(self) -> ChannelCapabilities:
        return ChannelCapabilities(
            max_text_length=16000,
            max_quick_replies=10,
            supports_markdown=True,
            supports_attachments=True,
            supports_url_buttons=True,
            supports_threads=True,
            auth_scheme="x-webhook-signature",
        )

    def verify_signature(self, headers: Mapping[str, str] | None, raw_body: bytes) -> bool:
        if not self.webhook_secret:
            return True
        norm = normalize_headers(headers)
        sig = norm.get("x-webhook-signature") or norm.get("x-hub-signature-256") or ""
        return verify_hmac_sha256(self.webhook_secret, raw_body, sig, prefix="sha256=")

    def parse_inbound(self, payload: dict[str, Any]) -> InboundMessage:
        if not isinstance(payload, dict):
            raise PayloadParseError("Webhook payload must be a JSON object.")

        user_id = str(payload.get("user_id") or payload.get("source") or "").strip()
        if not user_id:
            raise PayloadParseError("Webhook payload requires 'user_id' or 'source'.")

        conversation_id = str(payload.get("conversation_id") or payload.get("channel_id") or user_id).strip()
        text = str(payload.get("text") or payload.get("message") or "").strip()
        attachments = [
            MediaAttachment.from_dict(item)
            for item in (payload.get("attachments") or [])
            if isinstance(item, dict)
        ]
        if not text and not attachments:
            raise PayloadParseError("Webhook payload must include 'text' or 'attachments'.")

        return InboundMessage(
            message_id=str(payload.get("message_id") or payload.get("event_id") or f"wh_{conversation_id}"),
            channel=ChannelType.WEBHOOK,
            user_id=user_id,
            conversation_id=conversation_id,
            text=text,
            timestamp=str(payload.get("timestamp") or utc_now_iso()),
            attachments=attachments,
            postback_payload=payload.get("postback_payload"),
            thread_id=payload.get("thread_id"),
            session_id=payload.get("session_id"),
            correlation_id=str(payload.get("correlation_id") or f"corr_{conversation_id}"),
            metadata=dict(payload.get("metadata") or {}),
            raw_payload=dict(payload),
        )

    def format_outbound(self, message: OutboundMessage) -> dict[str, Any]:
        return {
            "channel": self.channel.value,
            "conversation_id": message.conversation_id,
            "text": message.text,
            "priority": message.priority,
            "thread_id": message.thread_id,
            "correlation_id": message.correlation_id,
            "idempotency_key": message.idempotency_key,
            "quick_replies": [qr.to_dict() for qr in message.quick_replies],
            "attachments": [att.to_dict() for att in message.attachments],
            "metadata": dict(message.metadata),
        }

    def delivery_endpoint(self, message: OutboundMessage) -> str | None:
        return self.target_url
