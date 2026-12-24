"""Canonical channel-agnostic data models for omnichannel events and envelopes."""

from __future__ import annotations

import uuid
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from enum import Enum
from typing import Any


def utc_now_iso() -> str:
    """Return an ISO-8601 UTC timestamp."""
    return datetime.now(timezone.utc).isoformat()


class ChannelType(str, Enum):
    """Supported messaging channels."""

    WEB = "web"
    WHATSAPP = "whatsapp"
    TELEGRAM = "telegram"
    SLACK = "slack"
    WEBHOOK = "webhook"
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


class RoutingPolicy(str, Enum):
    """Outbound alert & messaging routing strategy."""

    DIRECT = "direct"
    FAILOVER = "failover"
    FAN_OUT = "fan_out"

    @classmethod
    def coerce(cls, value: str | "RoutingPolicy") -> "RoutingPolicy":
        if isinstance(value, cls):
            return value
        if isinstance(value, str):
            normalized = value.strip().lower().replace("-", "_")
            for member in cls:
                if member.value == normalized:
                    return member
        raise ValueError(f"Unsupported routing policy: {value!r}")


@dataclass(slots=True)
class MediaAttachment:
    """Normalized media/attachment descriptor across channels."""

    kind: str  # image | audio | video | file
    url: str = ""
    file_id: str = ""
    mime_type: str = ""
    filename: str = ""
    size_bytes: int | None = None
    caption: str = ""

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "MediaAttachment":
        return cls(
            kind=str(data.get("kind") or "file"),
            url=str(data.get("url") or ""),
            file_id=str(data.get("file_id") or ""),
            mime_type=str(data.get("mime_type") or ""),
            filename=str(data.get("filename") or ""),
            size_bytes=int(data["size_bytes"]) if data.get("size_bytes") is not None else None,
            caption=str(data.get("caption") or ""),
        )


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

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "QuickReply":
        return cls(
            label=str(data.get("label") or ""),
            payload=str(data.get("payload") or ""),
            action_type=str(data.get("action_type") or "postback"),
            url=str(data["url"]) if data.get("url") else None,
        )


@dataclass(slots=True)
class ChannelCapabilities:
    """Declares channel formatting, media, and transport constraints."""

    max_text_length: int
    max_quick_replies: int
    supports_markdown: bool
    supports_attachments: bool
    supports_url_buttons: bool
    supports_threads: bool = False
    auth_scheme: str = "hmac-sha256"

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(slots=True)
class InboundMessage:
    """Normalized inbound omnichannel event emitted by every ChannelAdapter."""

    channel: ChannelType
    user_id: str
    conversation_id: str
    text: str
    message_id: str = field(default_factory=lambda: f"msg_{uuid.uuid4().hex[:12]}")
    timestamp: str = field(default_factory=utc_now_iso)
    attachments: list[MediaAttachment] = field(default_factory=list)
    postback_payload: str | None = None
    thread_id: str | None = None
    session_id: str | None = None
    correlation_id: str = field(default_factory=lambda: f"corr_{uuid.uuid4().hex[:12]}")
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
            "thread_id": self.thread_id,
            "session_id": self.session_id,
            "correlation_id": self.correlation_id,
            "metadata": dict(self.metadata),
            "raw_payload": dict(self.raw_payload),
        }


@dataclass(slots=True)
class OutboundMessage:
    """Channel-agnostic outbound envelope produced by an AI agent or alert router."""

    conversation_id: str
    text: str
    quick_replies: list[QuickReply] = field(default_factory=list)
    attachments: list[MediaAttachment] = field(default_factory=list)
    reply_to_message_id: str | None = None
    thread_id: str | None = None
    correlation_id: str | None = None
    idempotency_key: str | None = None
    priority: str = "normal"  # low | normal | high | critical
    metadata: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "conversation_id": self.conversation_id,
            "text": self.text,
            "quick_replies": [item.to_dict() for item in self.quick_replies],
            "attachments": [item.to_dict() for item in self.attachments],
            "reply_to_message_id": self.reply_to_message_id,
            "thread_id": self.thread_id,
            "correlation_id": self.correlation_id,
            "idempotency_key": self.idempotency_key,
            "priority": self.priority,
            "metadata": dict(self.metadata),
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "OutboundMessage":
        return cls(
            conversation_id=str(data["conversation_id"]),
            text=str(data.get("text") or ""),
            quick_replies=[QuickReply.from_dict(qr) for qr in data.get("quick_replies") or []],
            attachments=[MediaAttachment.from_dict(att) for att in data.get("attachments") or []],
            reply_to_message_id=data.get("reply_to_message_id"),
            thread_id=data.get("thread_id"),
            correlation_id=data.get("correlation_id"),
            idempotency_key=data.get("idempotency_key"),
            priority=str(data.get("priority") or "normal"),
            metadata=dict(data.get("metadata") or {}),
        )


@dataclass(slots=True)
class DeliveryResult:
    """Outcome of formatting and delivering an outbound envelope on a channel."""

    ok: bool
    channel: ChannelType
    conversation_id: str
    status: str  # dry_run | sent | deduplicated | failed | dead_lettered
    formatted_payload: dict[str, Any]
    message_id: str = field(default_factory=lambda: f"out_{uuid.uuid4().hex[:12]}")
    chunks_sent: int = 1
    attempts: int = 1
    idempotency_key: str | None = None
    deduplicated: bool = False
    status_code: int | None = None
    dlq_id: str | None = None
    correlation_id: str | None = None
    error: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "ok": self.ok,
            "channel": self.channel.value,
            "conversation_id": self.conversation_id,
            "status": self.status,
            "message_id": self.message_id,
            "chunks_sent": self.chunks_sent,
            "attempts": self.attempts,
            "idempotency_key": self.idempotency_key,
            "deduplicated": self.deduplicated,
            "status_code": self.status_code,
            "dlq_id": self.dlq_id,
            "correlation_id": self.correlation_id,
            "formatted_payload": self.formatted_payload,
            "error": self.error,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "DeliveryResult":
        return cls(
            ok=bool(data["ok"]),
            channel=ChannelType.coerce(data["channel"]),
            conversation_id=str(data["conversation_id"]),
            status=str(data["status"]),
            formatted_payload=dict(data.get("formatted_payload") or {}),
            message_id=str(data.get("message_id") or f"out_{uuid.uuid4().hex[:12]}"),
            chunks_sent=int(data.get("chunks_sent", 1)),
            attempts=int(data.get("attempts", 1)),
            idempotency_key=data.get("idempotency_key"),
            deduplicated=bool(data.get("deduplicated", False)),
            status_code=data.get("status_code"),
            dlq_id=data.get("dlq_id"),
            correlation_id=data.get("correlation_id"),
            error=data.get("error"),
        )


@dataclass(slots=True)
class DispatchReport:
    """Aggregated outcome of a direct, failover, or fan-out message dispatch."""

    policy: RoutingPolicy
    ok: bool
    results: list[DeliveryResult]
    correlation_id: str = field(default_factory=lambda: f"corr_{uuid.uuid4().hex[:12]}")

    @property
    def succeeded_channels(self) -> list[str]:
        return [r.channel.value for r in self.results if r.ok]

    @property
    def failed_channels(self) -> list[str]:
        return [r.channel.value for r in self.results if not r.ok]

    @property
    def dlq_ids(self) -> list[str]:
        return [r.dlq_id for r in self.results if r.dlq_id]

    def to_dict(self) -> dict[str, Any]:
        return {
            "policy": self.policy.value,
            "ok": self.ok,
            "correlation_id": self.correlation_id,
            "succeeded_channels": self.succeeded_channels,
            "failed_channels": self.failed_channels,
            "dlq_ids": self.dlq_ids,
            "results": [r.to_dict() for r in self.results],
        }
