"""Telegram Bot API webhook channel adapter."""

from __future__ import annotations

import hmac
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
from .base import ChannelAdapter, normalize_headers


class TelegramAdapter(ChannelAdapter):
    """Adapter for Telegram Bot API Update webhooks and sendMessage formatting."""

    channel = ChannelType.TELEGRAM

    def __init__(
        self,
        bot_token: str | None = None,
        secret_token: str | None = None,
        api_base: str = "https://api.telegram.org",
    ) -> None:
        self.bot_token = bot_token
        self.secret_token = secret_token
        self.api_base = api_base.rstrip("/")

    def capabilities(self) -> ChannelCapabilities:
        return ChannelCapabilities(
            max_text_length=4096,
            max_quick_replies=8,
            supports_markdown=True,
            supports_attachments=True,
            supports_url_buttons=True,
            supports_threads=True,
            auth_scheme="x-telegram-bot-api-secret-token",
        )

    def verify_signature(self, headers: Mapping[str, str] | None, raw_body: bytes) -> bool:
        if not self.secret_token:
            return True
        norm = normalize_headers(headers)
        candidate = norm.get("x-telegram-bot-api-secret-token", "")
        if not candidate:
            return False
        return hmac.compare_digest(self.secret_token, candidate)

    def parse_inbound(self, payload: dict[str, Any]) -> InboundMessage:
        if not isinstance(payload, dict):
            raise PayloadParseError("Telegram update must be a JSON object.")

        callback = payload.get("callback_query")
        if isinstance(callback, dict):
            return self._parse_callback_query(payload, callback)

        msg = payload.get("message") or payload.get("edited_message")
        if not isinstance(msg, dict):
            raise PayloadParseError("Telegram update must contain 'message', 'edited_message', or 'callback_query'.")

        sender = msg.get("from") or {}
        chat = msg.get("chat") or {}
        user_id = str(sender.get("id") or chat.get("id") or "").strip()
        chat_id = str(chat.get("id") or user_id).strip()
        if not user_id or not chat_id:
            raise PayloadParseError("Telegram message missing 'from.id' and 'chat.id'.")

        text = str(msg.get("text") or msg.get("caption") or "").strip()
        attachments = self._extract_attachments(msg)
        if not text and not attachments:
            raise PayloadParseError("Telegram message has neither text nor supported attachments.")

        unix_ts = msg.get("date")
        timestamp = (
            datetime.fromtimestamp(int(unix_ts), tz=timezone.utc).isoformat()
            if isinstance(unix_ts, (int, float))
            else utc_now_iso()
        )
        thread_id = str(msg["message_thread_id"]) if msg.get("message_thread_id") is not None else None

        return InboundMessage(
            message_id=str(msg.get("message_id") or payload.get("update_id") or f"tg_{chat_id}"),
            channel=ChannelType.TELEGRAM,
            user_id=user_id,
            conversation_id=chat_id,
            text=text,
            timestamp=timestamp,
            attachments=attachments,
            thread_id=thread_id,
            session_id=f"tg:{chat_id}:{thread_id or 'main'}",
            metadata={
                "update_id": payload.get("update_id"),
                "username": sender.get("username"),
                "first_name": sender.get("first_name"),
                "chat_type": chat.get("type"),
            },
            raw_payload=dict(payload),
        )

    def _parse_callback_query(self, payload: dict[str, Any], callback: dict[str, Any]) -> InboundMessage:
        sender = callback.get("from") or {}
        msg = callback.get("message") or {}
        chat = msg.get("chat") or {}
        user_id = str(sender.get("id") or "").strip()
        chat_id = str(chat.get("id") or user_id).strip()
        data = str(callback.get("data") or "").strip()
        if not user_id or not data:
            raise PayloadParseError("Telegram callback_query requires 'from.id' and 'data'.")

        thread_id = str(msg["message_thread_id"]) if msg.get("message_thread_id") is not None else None
        return InboundMessage(
            message_id=str(callback.get("id") or payload.get("update_id") or f"tg_cb_{chat_id}"),
            channel=ChannelType.TELEGRAM,
            user_id=user_id,
            conversation_id=chat_id,
            text=data,
            postback_payload=data,
            thread_id=thread_id,
            session_id=f"tg:{chat_id}:{thread_id or 'main'}",
            metadata={
                "update_id": payload.get("update_id"),
                "callback_query_id": callback.get("id"),
                "username": sender.get("username"),
            },
            raw_payload=dict(payload),
        )

    @staticmethod
    def _extract_attachments(msg: dict[str, Any]) -> list[MediaAttachment]:
        attachments: list[MediaAttachment] = []
        photos = msg.get("photo")
        if isinstance(photos, list) and photos:
            best_photo = photos[-1]
            if isinstance(best_photo, dict):
                attachments.append(
                    MediaAttachment(
                        kind="image",
                        file_id=str(best_photo.get("file_id") or ""),
                        mime_type="image/jpeg",
                        size_bytes=best_photo.get("file_size"),
                    )
                )
        document = msg.get("document")
        if isinstance(document, dict):
            attachments.append(
                MediaAttachment(
                    kind="file",
                    file_id=str(document.get("file_id") or ""),
                    mime_type=str(document.get("mime_type") or ""),
                    filename=str(document.get("file_name") or ""),
                    size_bytes=document.get("file_size"),
                )
            )
        voice = msg.get("voice")
        if isinstance(voice, dict):
            attachments.append(
                MediaAttachment(
                    kind="audio",
                    file_id=str(voice.get("file_id") or ""),
                    mime_type=str(voice.get("mime_type") or "audio/ogg"),
                    size_bytes=voice.get("file_size"),
                )
            )
        video = msg.get("video")
        if isinstance(video, dict):
            attachments.append(
                MediaAttachment(
                    kind="video",
                    file_id=str(video.get("file_id") or ""),
                    mime_type=str(video.get("mime_type") or "video/mp4"),
                    filename=str(video.get("file_name") or ""),
                    size_bytes=video.get("file_size"),
                )
            )
        return attachments

    def format_outbound(self, message: OutboundMessage) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "chat_id": message.conversation_id,
            "text": message.text,
            "parse_mode": "Markdown",
        }
        if message.thread_id and message.thread_id.isdigit():
            payload["message_thread_id"] = int(message.thread_id)
        if message.reply_to_message_id and message.reply_to_message_id.isdigit():
            payload["reply_parameters"] = {"message_id": int(message.reply_to_message_id)}

        if message.quick_replies:
            keyboard_row: list[dict[str, str]] = []
            rows: list[list[dict[str, str]]] = []
            for qr in message.quick_replies:
                if qr.action_type == "url" and qr.url:
                    btn = {"text": qr.label, "url": qr.url}
                else:
                    btn = {"text": qr.label, "callback_data": qr.payload[:64]}
                keyboard_row.append(btn)
                if len(keyboard_row) == 2:
                    rows.append(keyboard_row)
                    keyboard_row = []
            if keyboard_row:
                rows.append(keyboard_row)
            payload["reply_markup"] = {"inline_keyboard": rows}

        return payload

    def delivery_endpoint(self, message: OutboundMessage) -> str | None:
        if not self.bot_token:
            return None
        return f"{self.api_base}/bot{self.bot_token}/sendMessage"
