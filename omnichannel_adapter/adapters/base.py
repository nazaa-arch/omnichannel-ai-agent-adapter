"""Abstract base adapter and shared HTTP/HMAC helpers."""

from __future__ import annotations

import asyncio
import hashlib
import hmac
import json
import urllib.error
import urllib.request
from abc import ABC, abstractmethod
from typing import Any, Mapping

from ..exceptions import DeliveryError
from ..models import ChannelCapabilities, ChannelType, DeliveryResult, InboundMessage, OutboundMessage


def normalize_headers(headers: Mapping[str, str] | None) -> dict[str, str]:
    """Return lowercase header keys for case-insensitive lookup."""
    if not headers:
        return {}
    return {str(k).lower(): str(v) for k, v in headers.items()}


def compute_hmac_sha256(secret: str, raw_body: bytes) -> str:
    """Compute hex-encoded HMAC-SHA256 digest."""
    return hmac.new(secret.encode("utf-8"), raw_body, hashlib.sha256).hexdigest()


def verify_hmac_sha256(secret: str, raw_body: bytes, signature_header: str, prefix: str = "sha256=") -> bool:
    """Constant-time verification of an HMAC-SHA256 signature header."""
    if not secret or not signature_header:
        return False
    candidate = signature_header.strip()
    if prefix and candidate.lower().startswith(prefix.lower()):
        candidate = candidate[len(prefix) :]
    expected = compute_hmac_sha256(secret, raw_body)
    return hmac.compare_digest(expected.lower(), candidate.lower())


def split_text(text: str, max_length: int) -> list[str]:
    """Split text cleanly along word/line boundaries to respect channel limits."""
    if max_length <= 0 or len(text) <= max_length:
        return [text]
    chunks: list[str] = []
    remaining = text
    while len(remaining) > max_length:
        cut = remaining.rfind("\n", 0, max_length + 1)
        if cut <= 0:
            cut = remaining.rfind(" ", 0, max_length + 1)
        if cut <= 0:
            cut = max_length
        chunks.append(remaining[:cut].rstrip())
        remaining = remaining[cut:].lstrip()
    if remaining:
        chunks.append(remaining)
    return chunks


class ChannelAdapter(ABC):
    """Base contract for platform-specific messaging channel adapters."""

    channel: ChannelType

    @abstractmethod
    def capabilities(self) -> ChannelCapabilities:
        """Declare channel limits and supported features."""

    @abstractmethod
    def verify_signature(self, headers: Mapping[str, str] | None, raw_body: bytes) -> bool:
        """Verify inbound webhook authenticity."""

    @abstractmethod
    def parse_inbound(self, payload: dict[str, Any]) -> InboundMessage:
        """Translate a platform-specific webhook JSON into InboundMessage."""

    @abstractmethod
    def format_outbound(self, message: OutboundMessage) -> dict[str, Any]:
        """Translate OutboundMessage into the platform-specific outbound payload."""

    def prepare_outbound_chunks(self, message: OutboundMessage) -> list[OutboundMessage]:
        """Split overly long outbound text while keeping quick replies on the final chunk."""
        caps = self.capabilities()
        parts = split_text(message.text, caps.max_text_length)
        if len(parts) == 1 and len(message.quick_replies) <= caps.max_quick_replies:
            return [message]

        prepared: list[OutboundMessage] = []
        for idx, part in enumerate(parts):
            is_last = idx == len(parts) - 1
            prepared.append(
                OutboundMessage(
                    conversation_id=message.conversation_id,
                    text=part,
                    quick_replies=message.quick_replies[: caps.max_quick_replies] if is_last else [],
                    attachments=message.attachments if is_last else [],
                    reply_to_message_id=message.reply_to_message_id if idx == 0 else None,
                    thread_id=message.thread_id,
                    correlation_id=message.correlation_id,
                    idempotency_key=message.idempotency_key,
                    priority=message.priority,
                    metadata=message.metadata,
                )
            )
        return prepared

    def send(
        self,
        message: OutboundMessage,
        dry_run: bool = True,
        timeout_seconds: float = 10.0,
    ) -> DeliveryResult:
        """Format and deliver an outbound message (or simulate delivery when dry_run=True)."""
        chunks = self.prepare_outbound_chunks(message)
        formatted_chunks = [self.format_outbound(chunk) for chunk in chunks]
        last_payload = formatted_chunks[-1]

        if dry_run:
            return DeliveryResult(
                ok=True,
                channel=self.channel,
                conversation_id=message.conversation_id,
                status="dry_run",
                formatted_payload=last_payload,
                chunks_sent=len(formatted_chunks),
                idempotency_key=message.idempotency_key,
                correlation_id=message.correlation_id,
            )

        endpoint = self.delivery_endpoint(message)
        if not endpoint:
            raise DeliveryError(
                f"Live delivery endpoint is not configured for channel '{self.channel.value}'.",
                retryable=False,
            )

        req_headers = self.delivery_headers()
        for payload in formatted_chunks:
            self._post_json(endpoint, payload, req_headers, timeout_seconds)

        return DeliveryResult(
            ok=True,
            channel=self.channel,
            conversation_id=message.conversation_id,
            status="sent",
            formatted_payload=last_payload,
            chunks_sent=len(formatted_chunks),
            idempotency_key=message.idempotency_key,
            correlation_id=message.correlation_id,
        )

    async def async_send(
        self,
        message: OutboundMessage,
        dry_run: bool = True,
        timeout_seconds: float = 10.0,
    ) -> DeliveryResult:
        """Async wrapper around send() that offloads blocking HTTP transport to a worker thread."""
        return await asyncio.to_thread(self.send, message, dry_run, timeout_seconds)

    def delivery_endpoint(self, message: OutboundMessage) -> str | None:
        """Return target HTTP endpoint for live sends, or None if unconfigured."""
        return None

    def delivery_headers(self) -> dict[str, str]:
        """Return HTTP headers for live sends."""
        return {"Content-Type": "application/json"}

    @staticmethod
    def _post_json(
        url: str,
        payload: dict[str, Any],
        headers: dict[str, str],
        timeout_seconds: float,
    ) -> dict[str, Any]:
        body = json.dumps(payload).encode("utf-8")
        request = urllib.request.Request(url, data=body, headers=headers, method="POST")
        try:
            with urllib.request.urlopen(request, timeout=timeout_seconds) as resp:
                raw = resp.read().decode("utf-8") or "{}"
                try:
                    return json.loads(raw)
                except json.JSONDecodeError:
                    return {"raw": raw}
        except urllib.error.HTTPError as exc:
            detail = exc.read().decode("utf-8", errors="replace")
            raise DeliveryError(
                f"HTTP {exc.code} from {url}: {detail}",
                status_code=exc.code,
            ) from exc
        except urllib.error.URLError as exc:
            raise DeliveryError(
                f"Network error calling {url}: {exc.reason}",
                retryable=True,
            ) from exc
