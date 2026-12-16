"""RCS Business Messaging (Google RBM / GSMA RCS) channel adapter."""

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


class RCSAdapter(ChannelAdapter):
    """Adapter for Google RBM / GSMA RCS Business Messaging webhooks and contentMessage payloads."""

    channel = ChannelType.RCS

    def __init__(
        self,
        webhook_secret: str | None = None,
        agent_id: str = "omnichannel-agent",
        api_endpoint: str | None = None,
        bearer_token: str | None = None,
    ) -> None:
        self.webhook_secret = webhook_secret
        self.agent_id = agent_id
        self.api_endpoint = api_endpoint
        self.bearer_token = bearer_token

    def capabilities(self) -> ChannelCapabilities:
        return ChannelCapabilities(
            max_text_length=3072,
            max_quick_replies=11,
            supports_markdown=False,
            supports_attachments=True,
            supports_url_buttons=True,
        )

    def verify_signature(self, headers: Mapping[str, str] | None, raw_body: bytes) -> bool:
        if not self.webhook_secret:
            return True
        norm = normalize_headers(headers)
        sig = norm.get("x-goog-signature") or norm.get("x-rcs-signature") or ""
        return verify_hmac_sha256(self.webhook_secret, raw_body, sig, prefix="") or verify_hmac_sha256(
            self.webhook_secret, raw_body, sig, prefix="sha256="
        )

    def parse_inbound(self, payload: dict[str, Any]) -> InboundMessage:
        if not isinstance(payload, dict):
            raise PayloadParseError("RCS payload must be a JSON object.")

        sender = str(payload.get("senderPhoneNumber") or payload.get("msisdn") or "").strip()
        if not sender:
            raise PayloadParseError("RCS payload requires 'senderPhoneNumber' or 'msisdn'.")

        conversation_id = str(payload.get("conversationId") or sender).strip()
        message_id = str(payload.get("messageId") or f"rcs_{conversation_id}")
        timestamp = str(payload.get("sendTime") or utc_now_iso())

        text = ""
        postback_payload: str | None = None
        attachments: list[MediaAttachment] = []

        if "text" in payload and payload["text"]:
            text = str(payload["text"]).strip()

        suggestion = payload.get("suggestionResponse")
        if isinstance(suggestion, dict):
            postback_payload = str(suggestion.get("postbackData") or "").strip() or None
            if not text:
                text = str(suggestion.get("text") or postback_payload or "").strip()

        user_file = payload.get("userFile")
        if isinstance(user_file, dict):
            file_payload = user_file.get("payload") or user_file
            if isinstance(file_payload, dict):
                mime = str(file_payload.get("mimeType") or "")
                kind = "image" if mime.startswith("image/") else "file"
                attachments.append(
                    MediaAttachment(
                        kind=kind,
                        url=str(file_payload.get("fileUri") or ""),
                        mime_type=mime,
                        filename=str(file_payload.get("fileName") or ""),
                    )
                )

        if not text and not attachments:
            raise PayloadParseError("RCS payload must contain 'text', 'suggestionResponse', or 'userFile'.")

        return InboundMessage(
            message_id=message_id,
            channel=ChannelType.RCS,
            user_id=sender,
            conversation_id=conversation_id,
            text=text,
            timestamp=timestamp,
            attachments=attachments,
            postback_payload=postback_payload,
            metadata={
                "agent_id": payload.get("agentId") or self.agent_id,
                "event_type": payload.get("eventType") or "TEXT",
            },
            raw_payload=dict(payload),
        )

    def format_outbound(self, message: OutboundMessage) -> dict[str, Any]:
        content_message: dict[str, Any] = {
            "text": message.text,
        }

        if message.quick_replies:
            suggestions: list[dict[str, Any]] = []
            for qr in message.quick_replies:
                if qr.action_type == "url" and qr.url:
                    suggestions.append(
                        {
                            "action": {
                                "text": qr.label[:25],
                                "postbackData": qr.payload,
                                "openUrlAction": {"url": qr.url},
                            }
                        }
                    )
                else:
                    suggestions.append(
                        {
                            "reply": {
                                "text": qr.label[:25],
                                "postbackData": qr.payload,
                            }
                        }
                    )
            content_message["suggestions"] = suggestions

        if message.attachments:
            first = message.attachments[0]
            if first.url:
                content_message["contentInfo"] = {
                    "fileUrl": first.url,
                    "forceRefresh": False,
                }

        return {
            "msisdn": message.conversation_id,
            "agentId": self.agent_id,
            "contentMessage": content_message,
        }

    def delivery_endpoint(self, message: OutboundMessage) -> str | None:
        return self.api_endpoint

    def delivery_headers(self) -> dict[str, str]:
        headers = {"Content-Type": "application/json"}
        if self.bearer_token:
            headers["Authorization"] = f"Bearer {self.bearer_token}"
        return headers
