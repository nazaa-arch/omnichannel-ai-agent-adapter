"""WebSocket / HTTP Web chat widget channel adapter."""

from __future__ import annotations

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


class WebAdapter(ChannelAdapter):
    """Adapter for first-party WebSocket/HTTP web chat widgets and custom web frontends."""

    channel = ChannelType.WEB

    def __init__(self, webhook_secret: str | None = None, callback_url: str | None = None) -> None:
        self.webhook_secret = webhook_secret
        self.callback_url = callback_url

    def capabilities(self) -> ChannelCapabilities:
        return ChannelCapabilities(
            max_text_length=8000,
            max_quick_replies=10,
            supports_markdown=True,
            supports_attachments=True,
            supports_url_buttons=True,
            supports_threads=True,
            auth_scheme="x-web-signature",
        )

    def verify_signature(self, headers: Mapping[str, str] | None, raw_body: bytes) -> bool:
        if not self.webhook_secret:
            return True
        norm = normalize_headers(headers)
        sig = norm.get("x-web-signature") or norm.get("x-hub-signature-256") or ""
        return verify_hmac_sha256(self.webhook_secret, raw_body, sig)

    def parse_inbound(self, payload: dict[str, Any]) -> InboundMessage:
        if not isinstance(payload, dict):
            raise PayloadParseError("Web payload must be a JSON object.")

        user_id = str(payload.get("user_id") or payload.get("session_user_id") or "").strip()
        if not user_id:
            raise PayloadParseError("Web payload requires 'user_id'.")

        conversation_id = str(payload.get("conversation_id") or payload.get("session_id") or user_id).strip()
        text = str(payload.get("text") or payload.get("message") or "").strip()
        postback = payload.get("postback_payload") or payload.get("action")
        if not text and postback:
            text = str(postback)

        raw_attachments = payload.get("attachments") or []
        attachments: list[MediaAttachment] = []
        if isinstance(raw_attachments, list):
            for item in raw_attachments:
                if isinstance(item, dict):
                    attachments.append(
                        MediaAttachment(
                            kind=str(item.get("kind") or item.get("type") or "file"),
                            url=str(item.get("url") or ""),
                            file_id=str(item.get("file_id") or ""),
                            mime_type=str(item.get("mime_type") or ""),
                            filename=str(item.get("filename") or ""),
                            size_bytes=item.get("size_bytes"),
                            caption=str(item.get("caption") or ""),
                        )
                    )

        if not text and not attachments:
            raise PayloadParseError("Web payload must include 'text', 'postback_payload', or 'attachments'.")

        session_id = str(payload.get("session_id") or conversation_id)
        thread_id = str(payload["thread_id"]) if payload.get("thread_id") else None
        correlation_id = str(payload.get("correlation_id") or f"web_{conversation_id}")

        return InboundMessage(
            message_id=str(payload.get("message_id") or f"web_{conversation_id}"),
            channel=ChannelType.WEB,
            user_id=user_id,
            conversation_id=conversation_id,
            text=text,
            timestamp=str(payload.get("timestamp") or utc_now_iso()),
            attachments=attachments,
            postback_payload=str(postback) if postback is not None else None,
            thread_id=thread_id,
            session_id=session_id,
            correlation_id=correlation_id,
            metadata=dict(payload.get("metadata") or {}),
            raw_payload=dict(payload),
        )

    def format_outbound(self, message: OutboundMessage) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "channel": self.channel.value,
            "conversation_id": message.conversation_id,
            "text": message.text,
            "format": "markdown",
            "priority": message.priority,
            "quick_replies": [
                {
                    "label": qr.label,
                    "payload": qr.payload,
                    "action_type": qr.action_type,
                    **({"url": qr.url} if qr.url else {}),
                }
                for qr in message.quick_replies
            ],
            "attachments": [att.to_dict() for att in message.attachments],
        }
        if message.reply_to_message_id:
            payload["reply_to_message_id"] = message.reply_to_message_id
        if message.thread_id:
            payload["thread_id"] = message.thread_id
        if message.correlation_id:
            payload["correlation_id"] = message.correlation_id
        if message.metadata:
            payload["metadata"] = dict(message.metadata)
        return payload

    def delivery_endpoint(self, message: OutboundMessage) -> str | None:
        return self.callback_url
