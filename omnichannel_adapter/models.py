"""Canonical channel-agnostic data models."""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from enum import Enum
from typing import Any
import uuid


def utc_now_iso() -> str:
    """Return an ISO-8601 UTC timestamp."""
    return datetime.now(timezone.utc).isoformat()


class ChannelType(str, Enum):
    """Supported messaging channels."""

    WEB = "web"
    TELEGRAM = "telegram"
    RCS = "rcs"

    @classmethod
    def coerce(cls, value: str | "ChannelType") -> "ChannelType":
        """Normalize a string or enum into a ChannelType."""
        if isinstance(value, cls):
            return value
        if isinstance(value, str):
            normalized = value.strip().lower()
            for member in cls:
                if member.value == normalized:
                    return member
        raise ValueError(f"Unsupported channel: {value!r}")


@dataclass(slots=True)
class MediaAttachment:
    """Normalized attachment metadata across channels."""

    kind: str  # image | audio | video | file
    url: str = ""
    file_id: str = ""
    mime_type: str = ""
    filename: str = ""

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(slots=True)
class QuickReply:
    """Channel-agnostic interactive action button or suggested reply."""

    label: str
    payload: str
    action_type: str = "postback"  # postback | url
    url: str | None = None

    def to_dict(self) -> dict[str, Any]:
        data: dict[str, Any] = {
            "label": self.label,
            "payload": self.payload,
            "action_type": self.action_type,
        }
        if self.url:
            data["url"] = self.url
        return data


@dataclass(slots=True)
class ChannelCapabilities:
    """Declares channel formatting and transport constraints."""

    max_text_length: int
    max_quick_replies: int
    supports_markdown: bool
    supports_attachments: bool
    supports_url_buttons: bool

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(slots=True)
class InboundMessage:
    """Normalized inbound message emitted by every ChannelAdapter."""

    channel: ChannelType
    user_id: str
    conversation_id: str
    text: str
    message_id: str = field(default_factory=lambda: f"msg_{uuid.uuid4().hex[:12]}")
    timestamp: str = field(default_factory=utc_now_iso)
    attachments: list[MediaAttachment] = field(default_factory=list)
    postback_payload: str | None = None
    metadata: dict[str, Any] = field(default_factory=dict)
    raw_payload: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "message_id": self.message_id,
            "channel": self.channel.value,
            "user_id": self.user_id,
            "conversation_id": self.conversation_id,
            "text": self.text,
            "timestamp": self.timestamp,
            "attachments": [item.to_dict() for item in self.attachments],
            "postback_payload": self.postback_payload,
            "metadata": dict(self.metadata),
            "raw_payload": dict(self.raw_payload),
        }


@dataclass(slots=True)
class OutboundMessage:
    """Channel-agnostic outbound message produced by an AI agent."""

    conversation_id: str
    text: str
    quick_replies: list[QuickReply] = field(default_factory=list)
    attachments: list[MediaAttachment] = field(default_factory=list)
    reply_to_message_id: str | None = None
    metadata: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "conversation_id": self.conversation_id,
            "text": self.text,
            "quick_replies": [item.to_dict() for item in self.quick_replies],
            "attachments": [item.to_dict() for item in self.attachments],
            "reply_to_message_id": self.reply_to_message_id,
            "metadata": dict(self.metadata),
        }


@dataclass(slots=True)
class DeliveryResult:
    """Outcome of formatting and delivering an outbound message on a channel."""

    ok: bool
    channel: ChannelType
    conversation_id: str
    status: str  # dry_run | sent | failed
    formatted_payload: dict[str, Any]
    message_id: str = field(default_factory=lambda: f"out_{uuid.uuid4().hex[:12]}")
    chunks_sent: int = 1
    error: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "ok": self.ok,
            "channel": self.channel.value,
            "conversation_id": self.conversation_id,
            "status": self.status,
            "message_id": self.message_id,
            "chunks_sent": self.chunks_sent,
            "formatted_payload": self.formatted_payload,
            "error": self.error,
        }
