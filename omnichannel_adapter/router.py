"""Omnichannel router orchestrating signature verification, normalization, agent execution, and failover."""

from __future__ import annotations

from dataclasses import dataclass
import json
from typing import Any, Mapping, Sequence

from .adapters.base import ChannelAdapter
from .adapters.rcs import RCSAdapter
from .adapters.telegram import TelegramAdapter
from .adapters.web import WebAdapter
from .agent import AgentHandler, RuleBasedDemoAgent
from .exceptions import DeliveryError, PayloadParseError, SignatureVerificationError, UnsupportedChannelError
from .models import ChannelType, DeliveryResult, InboundMessage, OutboundMessage
from .session import SessionStore


@dataclass(slots=True)
class RoutingResult:
    """Complete trace of an inbound webhook handled by OmnichannelRouter."""

    canonical_user_id: str
    inbound: InboundMessage
    outbound: OutboundMessage
    delivery: DeliveryResult

    def to_dict(self) -> dict[str, Any]:
        return {
            "canonical_user_id": self.canonical_user_id,
            "inbound": self.inbound.to_dict(),
            "outbound": self.outbound.to_dict(),
            "delivery": self.delivery.to_dict(),
        }


class OmnichannelRouter:
    """Routes webhooks from Web, Telegram, and RCS through a single channel-agnostic AI agent."""

    def __init__(
        self,
        agent: AgentHandler | None = None,
        session_store: SessionStore | None = None,
        adapters: Sequence[ChannelAdapter] | None = None,
    ) -> None:
        self.agent: AgentHandler = agent or RuleBasedDemoAgent()
        self.sessions: SessionStore = session_store or SessionStore()
        self._adapters: dict[ChannelType, ChannelAdapter] = {}

        if adapters is None:
            self.register_adapter(WebAdapter())
            self.register_adapter(TelegramAdapter())
            self.register_adapter(RCSAdapter())
        else:
            for adapter in adapters:
                self.register_adapter(adapter)

    def register_adapter(self, adapter: ChannelAdapter) -> None:
        """Register or replace an adapter for its declared ChannelType."""
        self._adapters[adapter.channel] = adapter

    def get_adapter(self, channel: ChannelType | str) -> ChannelAdapter:
        """Return the registered adapter for a channel or raise UnsupportedChannelError."""
        try:
            ch = ChannelType.coerce(channel)
        except ValueError as exc:
            raise UnsupportedChannelError(str(exc)) from exc
        adapter = self._adapters.get(ch)
        if adapter is None:
            raise UnsupportedChannelError(f"No adapter registered for channel '{ch.value}'.")
        return adapter

    def list_channels(self) -> list[str]:
        return [ch.value for ch in self._adapters]

    def handle_webhook(
        self,
        channel: ChannelType | str,
        headers: Mapping[str, str] | None,
        raw_body: bytes | str | dict[str, Any],
        dry_run: bool = True,
    ) -> RoutingResult:
        """Verify, parse, invoke agent, format, and deliver a response for an inbound webhook."""
        adapter = self.get_adapter(channel)

        if isinstance(raw_body, dict):
            body_bytes = json.dumps(raw_body).encode("utf-8")
            payload = raw_body
        elif isinstance(raw_body, str):
            body_bytes = raw_body.encode("utf-8")
            payload = self._decode_json(body_bytes)
        else:
            body_bytes = raw_body
            payload = self._decode_json(body_bytes)

        if not adapter.verify_signature(headers, body_bytes):
            raise SignatureVerificationError(
                f"Webhook signature verification failed for channel '{adapter.channel.value}'."
            )

        inbound = adapter.parse_inbound(payload)
        canonical_user_id = self.sessions.resolve_canonical_user(inbound)
        self.sessions.append_inbound(canonical_user_id, inbound)
        history = self.sessions.get_history(canonical_user_id)

        outbound = self.agent(inbound, history)
        if not outbound.conversation_id:
            outbound.conversation_id = inbound.conversation_id

        delivery = adapter.send(outbound, dry_run=dry_run)
        self.sessions.append_outbound(canonical_user_id, adapter.channel, outbound)

        return RoutingResult(
            canonical_user_id=canonical_user_id,
            inbound=inbound,
            outbound=outbound,
            delivery=delivery,
        )

    def failover_send(
        self,
        canonical_user_id: str,
        text: str,
        preferred_order: Sequence[ChannelType | str] = (
            ChannelType.RCS,
            ChannelType.TELEGRAM,
            ChannelType.WEB,
        ),
        dry_run: bool = True,
    ) -> DeliveryResult:
        """Send an outbound notification to the first reachable channel in preferred_order."""
        errors: list[str] = []
        for candidate in preferred_order:
            try:
                adapter = self.get_adapter(candidate)
            except UnsupportedChannelError as exc:
                errors.append(str(exc))
                continue

            target_conversation = self.sessions.get_channel_target(canonical_user_id, adapter.channel)
            if not target_conversation:
                errors.append(f"{adapter.channel.value}: no linked conversation for user '{canonical_user_id}'")
                continue

            outbound = OutboundMessage(conversation_id=target_conversation, text=text)
            try:
                result = adapter.send(outbound, dry_run=dry_run)
                self.sessions.append_outbound(canonical_user_id, adapter.channel, outbound)
                return result
            except DeliveryError as exc:
                errors.append(f"{adapter.channel.value}: {exc}")

        raise DeliveryError(
            f"All failover channels failed for user '{canonical_user_id}': {'; '.join(errors)}"
        )

    @staticmethod
    def _decode_json(raw_body: bytes) -> dict[str, Any]:
        try:
            decoded = json.loads(raw_body.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise PayloadParseError(f"Invalid JSON webhook body: {exc}") from exc
        if not isinstance(decoded, dict):
            raise PayloadParseError("Webhook JSON body must be an object.")
        return decoded
