"""WhatsApp Cloud API (Meta Graph API) channel adapter."""

from __future__ import annotations

from datetime import datetime, timezone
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


class WhatsAppAdapter(ChannelAdapter):
    """Adapter for Meta WhatsApp Cloud API webhooks and Graph API messages."""

    channel = ChannelType.WHATSAPP

    def __init__(
        self,
        app_secret: str | None = None,
        access_token: str | None = None,
        phone_number_id: str | None = None,
        api_version: str = "v21.0",
        api_base: str = "https://graph.facebook.com",
    ) -> None:
        self.app_secret = app_secret
        self.access_token = access_token
        self.phone_number_id = phone_number_id
        self.api_version = api_version
        self.api_base = api_base.rstrip("/")

    def capabilities(self) -> ChannelCapabilities:
        return ChannelCapabilities(
            max_text_length=4096,
            max_quick_replies=3,
            supports_markdown=True,
            supports_attachments=True,
            supports_url_buttons=False,
            supports_threads=True,
            auth_scheme="x-hub-signature-256",
        )

    def verify_signature(self, headers: Mapping[str, str] | None, raw_body: bytes) -> bool:
        if not self.app_secret:
            return True
        norm = normalize_headers(headers)
        sig = norm.get("x-hub-signature-256") or ""
        return verify_hmac_sha256(self.app_secret, raw_body, sig, prefix="sha256=")

    def parse_inbound(self, payload: dict[str, Any]) -> InboundMessage:
        if not isinstance(payload, dict):
            raise PayloadParseError("WhatsApp webhook payload must be a JSON object.")

        value = self._extract_change_value(payload)
        messages = value.get("messages")
        if not isinstance(messages, list) or not messages:
            raise PayloadParseError("WhatsApp webhook payload contains no 'messages' entries.")

        msg = messages[0]
        if not isinstance(msg, dict):
            raise PayloadParseError("WhatsApp message entry must be an object.")

        sender = str(msg.get("from") or "").strip()
        if not sender:
            raise PayloadParseError("WhatsApp message missing 'from' phone number.")

        msg_type = str(msg.get("type") or "text").lower()
        text = ""
        postback_payload: str | None = None
        attachments: list[MediaAttachment] = []

        if msg_type == "text":
            text_obj = msg.get("text") or {}
            text = str(text_obj.get("body") or "").strip()
        elif msg_type == "interactive":
            interactive = msg.get("interactive") or {}
            btn = interactive.get("button_reply") or interactive.get("list_reply") or {}
            postback_payload = str(btn.get("id") or "").strip() or None
            text = str(btn.get("title") or postback_payload or "").strip()
        elif msg_type == "button":
            btn = msg.get("button") or {}
            postback_payload = str(btn.get("payload") or "").strip() or None
            text = str(btn.get("text") or postback_payload or "").strip()
        elif msg_type in {"image", "document", "audio", "video"}:
            media = msg.get(msg_type) or {}
            kind = "file" if msg_type == "document" else msg_type
            caption = str(media.get("caption") or "").strip()
            text = caption
            attachments.append(
                MediaAttachment(
                    kind=kind,
                    file_id=str(media.get("id") or ""),
                    url=str(media.get("link") or ""),
                    mime_type=str(media.get("mime_type") or ""),
                    filename=str(media.get("filename") or ""),
                    caption=caption,
                )
            )
        else:
            raise PayloadParseError(f"Unsupported WhatsApp message type: {msg_type!r}")

        if not text and not attachments:
            raise PayloadParseError("WhatsApp message has neither text nor supported media attachments.")

        unix_ts = msg.get("timestamp")
        if unix_ts is not None and str(unix_ts).isdigit():
            timestamp = datetime.fromtimestamp(int(unix_ts), tz=timezone.utc).isoformat()
        else:
            timestamp = utc_now_iso()

        context = msg.get("context") or {}
        thread_id = str(context.get("id") or "").strip() or None
        contacts = value.get("contacts") or []
        profile_name = None
        if isinstance(contacts, list) and contacts and isinstance(contacts[0], dict):
            profile_name = (contacts[0].get("profile") or {}).get("name")

        meta_block = value.get("metadata") or {}
        return InboundMessage(
            message_id=str(msg.get("id") or f"wamid_{sender}"),
            channel=ChannelType.WHATSAPP,
            user_id=sender,
            conversation_id=sender,
            text=text,
            timestamp=timestamp,
            attachments=attachments,
            postback_payload=postback_payload,
            thread_id=thread_id,
            session_id=f"wa:{sender}",
            metadata={
                "phone_number_id": meta_block.get("phone_number_id"),
                "display_phone_number": meta_block.get("display_phone_number"),
                "profile_name": profile_name,
                "message_type": msg_type,
            },
            raw_payload=dict(payload),
        )

    @staticmethod
    def _extract_change_value(payload: dict[str, Any]) -> dict[str, Any]:
        entries = payload.get("entry")
        if isinstance(entries, list) and entries:
            first_entry = entries[0]
            if isinstance(first_entry, dict):
                changes = first_entry.get("changes")
                if isinstance(changes, list) and changes and isinstance(changes[0], dict):
                    val = changes[0].get("value")
                    if isinstance(val, dict):
                        return val
        if "messages" in payload and isinstance(payload["messages"], list):
            return payload
        raise PayloadParseError("WhatsApp payload must include 'entry[0].changes[0].value' or 'messages'.")

    def format_outbound(self, message: OutboundMessage) -> dict[str, Any]:
        base: dict[str, Any] = {
            "messaging_product": "whatsapp",
            "recipient_type": "individual",
            "to": message.conversation_id,
        }
        reply_id = message.reply_to_message_id or message.thread_id
        if reply_id:
            base["context"] = {"message_id": reply_id}

        if message.attachments:
            att = message.attachments[0]
            wa_type = "document" if att.kind == "file" else att.kind
            if wa_type not in {"image", "document", "audio", "video"}:
                wa_type = "document"
            media_obj: dict[str, Any] = {}
            if att.file_id:
                media_obj["id"] = att.file_id
            elif att.url:
                media_obj["link"] = att.url
            if message.text and wa_type in {"image", "document", "video"}:
                media_obj["caption"] = message.text
            if att.filename and wa_type == "document":
                media_obj["filename"] = att.filename
            base["type"] = wa_type
            base[wa_type] = media_obj
            return base

        if message.quick_replies:
            buttons = [
                {
                    "type": "reply",
                    "reply": {
                        "id": qr.payload[:256],
                        "title": qr.label[:20],
                    },
                }
                for qr in message.quick_replies[:3]
            ]
            base["type"] = "interactive"
            base["interactive"] = {
                "type": "button",
                "body": {"text": message.text},
                "action": {"buttons": buttons},
            }
            return base

        base["type"] = "text"
        base["text"] = {"preview_url": False, "body": message.text}
        return base

    def delivery_endpoint(self, message: OutboundMessage) -> str | None:
        if not self.phone_number_id or not self.access_token:
            return None
        return f"{self.api_base}/{self.api_version}/{self.phone_number_id}/messages"

    def delivery_headers(self) -> dict[str, str]:
        headers = {"Content-Type": "application/json"}
        if self.access_token:
            headers["Authorization"] = f"Bearer {self.access_token}"
        return headers
