"""Omnichannel router with delivery resilience, failover, fan-out, and async SDK."""

from __future__ import annotations

import asyncio
import json
import time
import uuid
from dataclasses import dataclass
from typing import Any, Awaitable, Callable, Mapping, Sequence

from .adapters.base import ChannelAdapter
from .adapters.rcs import RCSAdapter
from .adapters.slack import GenericWebhookAdapter, SlackWebhookAdapter
from .adapters.telegram import TelegramAdapter
from .adapters.web import WebAdapter
from .adapters.whatsapp import WhatsAppAdapter
from .agent import AgentHandler, RuleBasedDemoAgent
from .exceptions import (
    DeliveryError,
    PayloadParseError,
    SignatureVerificationError,
    UnsupportedChannelError,
)
from .ledger import (
    DeadLetterEntry,
    DeliveryLedger,
    InMemoryDeliveryLedger,
    RetryPolicy,
    async_execute_with_retry,
    execute_with_retry,
)
from .models import (
    ChannelType,
    DeliveryResult,
    DispatchReport,
    InboundMessage,
    MediaAttachment,
    OutboundMessage,
    QuickReply,
    RoutingPolicy,
)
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
    """Unified sync/async omnichannel router for WhatsApp, Telegram, Slack, Webhook, Web, and RCS."""

    def __init__(
        self,
        agent: AgentHandler | None = None,
        session_store: SessionStore | None = None,
        adapters: Sequence[ChannelAdapter] | None = None,
        ledger: DeliveryLedger | None = None,
        retry_policy: RetryPolicy | None = None,
        sleep_fn: Callable[[float], None] = time.sleep,
        async_sleep_fn: Callable[[float], Awaitable[None]] = asyncio.sleep,
    ) -> None:
        self.agent: AgentHandler = agent or RuleBasedDemoAgent()
        self.sessions: SessionStore = session_store or SessionStore()
        self.ledger: DeliveryLedger = ledger or InMemoryDeliveryLedger()
        self.retry_policy: RetryPolicy = retry_policy or RetryPolicy()
        self._sleep_fn = sleep_fn
        self._async_sleep_fn = async_sleep_fn
        self._adapters: dict[ChannelType, ChannelAdapter] = {}

        if adapters is None:
            self.register_adapter(WebAdapter())
            self.register_adapter(WhatsAppAdapter())
            self.register_adapter(TelegramAdapter())
            self.register_adapter(SlackWebhookAdapter())
            self.register_adapter(GenericWebhookAdapter())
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

    def channel_info(self) -> dict[str, dict[str, Any]]:
        """Return capabilities metadata for all registered channels."""
        return {
            ch.value: adapter.capabilities().to_dict()
            for ch, adapter in self._adapters.items()
        }

    # ------------------------------------------------------------------
    # Inbound webhook handling (sync & async)
    # ------------------------------------------------------------------

    def handle_webhook(
        self,
        channel: ChannelType | str,
        headers: Mapping[str, str] | None,
        raw_body: bytes | str | dict[str, Any],
        dry_run: bool = True,
    ) -> RoutingResult:
        """Verify, parse, invoke agent, format, and deliver a response for an inbound webhook."""
        adapter, inbound, canonical_user_id, outbound = self._prepare_webhook(channel, headers, raw_body)
        delivery = self._deliver_resilient(adapter, outbound, dry_run=dry_run, enqueue_dlq_on_failure=True)
        if delivery.ok:
            self.sessions.append_outbound(canonical_user_id, adapter.channel, outbound)
        return RoutingResult(
            canonical_user_id=canonical_user_id,
            inbound=inbound,
            outbound=outbound,
            delivery=delivery,
        )

    async def async_handle_webhook(
        self,
        channel: ChannelType | str,
        headers: Mapping[str, str] | None,
        raw_body: bytes | str | dict[str, Any],
        dry_run: bool = True,
    ) -> RoutingResult:
        """Async variant of handle_webhook."""
        adapter, inbound, canonical_user_id, outbound = self._prepare_webhook(channel, headers, raw_body)
        delivery = await self._async_deliver_resilient(
            adapter, outbound, dry_run=dry_run, enqueue_dlq_on_failure=True
        )
        if delivery.ok:
            self.sessions.append_outbound(canonical_user_id, adapter.channel, outbound)
        return RoutingResult(
            canonical_user_id=canonical_user_id,
            inbound=inbound,
            outbound=outbound,
            delivery=delivery,
        )

    def _prepare_webhook(
        self,
        channel: ChannelType | str,
        headers: Mapping[str, str] | None,
        raw_body: bytes | str | dict[str, Any],
    ) -> tuple[ChannelAdapter, InboundMessage, str, OutboundMessage]:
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
        if outbound.thread_id is None and inbound.thread_id is not None:
            outbound.thread_id = inbound.thread_id
        if outbound.correlation_id is None:
            outbound.correlation_id = inbound.correlation_id
        return adapter, inbound, canonical_user_id, outbound

    # ------------------------------------------------------------------
    # Resilient single-channel delivery with idempotency, retry, and DLQ
    # ------------------------------------------------------------------

    def _deliver_resilient(
        self,
        adapter: ChannelAdapter,
        outbound: OutboundMessage,
        *,
        dry_run: bool,
        enqueue_dlq_on_failure: bool = True,
    ) -> DeliveryResult:
        idem_key = outbound.idempotency_key
        if idem_key:
            cached = self.ledger.get_delivered(idem_key)
            if cached is not None:
                return cached

        try:
            result, attempts = execute_with_retry(
                lambda: adapter.send(outbound, dry_run=dry_run),
                self.retry_policy,
                sleep_fn=self._sleep_fn,
            )
            result.attempts = attempts
            result.idempotency_key = idem_key
            result.correlation_id = outbound.correlation_id
            if idem_key:
                self.ledger.record_delivery(idem_key, result)
            return result
        except DeliveryError as exc:
            return self._handle_delivery_failure(
                adapter,
                outbound,
                exc,
                enqueue_dlq=enqueue_dlq_on_failure,
            )

    async def _async_deliver_resilient(
        self,
        adapter: ChannelAdapter,
        outbound: OutboundMessage,
        *,
        dry_run: bool,
        enqueue_dlq_on_failure: bool = True,
    ) -> DeliveryResult:
        idem_key = outbound.idempotency_key
        if idem_key:
            cached = self.ledger.get_delivered(idem_key)
            if cached is not None:
                return cached

        try:
            result, attempts = await async_execute_with_retry(
                lambda: adapter.async_send(outbound, dry_run=dry_run),
                self.retry_policy,
                sleep_fn=self._async_sleep_fn,
            )
            result.attempts = attempts
            result.idempotency_key = idem_key
            result.correlation_id = outbound.correlation_id
            if idem_key:
                self.ledger.record_delivery(idem_key, result)
            return result
        except DeliveryError as exc:
            return self._handle_delivery_failure(
                adapter,
                outbound,
                exc,
                enqueue_dlq=enqueue_dlq_on_failure,
            )

    def _handle_delivery_failure(
        self,
        adapter: ChannelAdapter,
        outbound: OutboundMessage,
        exc: DeliveryError,
        *,
        enqueue_dlq: bool,
    ) -> DeliveryResult:
        formatted = adapter.format_outbound(outbound)
        dlq_id: str | None = None
        status = "failed"
        if enqueue_dlq:
            entry = self.ledger.enqueue_dlq(
                channel=adapter.channel,
                envelope=outbound,
                attempts=exc.attempts,
                last_error=str(exc),
                last_status_code=exc.status_code,
                idempotency_key=outbound.idempotency_key,
            )
            dlq_id = entry.dlq_id
            status = "dead_lettered"
        return DeliveryResult(
            ok=False,
            channel=adapter.channel,
            conversation_id=outbound.conversation_id,
            status=status,
            formatted_payload=formatted,
            attempts=exc.attempts,
            idempotency_key=outbound.idempotency_key,
            status_code=exc.status_code,
            dlq_id=dlq_id,
            correlation_id=outbound.correlation_id,
            error=str(exc),
        )

    # ------------------------------------------------------------------
    # Unified dispatch: direct, failover, and fan-out (sync & async)
    # ------------------------------------------------------------------

    def _resolve_target(
        self,
        channel: ChannelType,
        *,
        conversation_id: str | None,
        targets: Mapping[ChannelType | str, str] | None,
        canonical_user_id: str | None,
    ) -> str | None:
        if targets:
            for key, value in targets.items():
                if ChannelType.coerce(key) == channel and value:
                    return str(value)
        if canonical_user_id:
            linked = self.sessions.get_channel_target(canonical_user_id, channel)
            if linked:
                return linked
        return conversation_id

    def _build_channel_envelope(
        self,
        *,
        channel: ChannelType,
        target: str,
        text: str,
        quick_replies: Sequence[QuickReply],
        attachments: Sequence[MediaAttachment],
        thread_id: str | None,
        correlation_id: str,
        idempotency_key: str | None,
        scope_key_by_channel: bool,
        priority: str,
        metadata: Mapping[str, Any] | None,
    ) -> OutboundMessage:
        scoped_key = (
            f"{idempotency_key}:{channel.value}"
            if idempotency_key and scope_key_by_channel
            else idempotency_key
        )
        return OutboundMessage(
            conversation_id=target,
            text=text,
            quick_replies=list(quick_replies),
            attachments=list(attachments),
            thread_id=thread_id,
            correlation_id=correlation_id,
            idempotency_key=scoped_key,
            priority=priority,
            metadata=dict(metadata or {}),
        )

    def send_message(
        self,
        *,
        channels: Sequence[ChannelType | str],
        text: str,
        policy: RoutingPolicy | str = RoutingPolicy.DIRECT,
        conversation_id: str | None = None,
        targets: Mapping[ChannelType | str, str] | None = None,
        canonical_user_id: str | None = None,
        quick_replies: Sequence[QuickReply] = (),
        attachments: Sequence[MediaAttachment] = (),
        thread_id: str | None = None,
        correlation_id: str | None = None,
        idempotency_key: str | None = None,
        priority: str = "normal",
        metadata: Mapping[str, Any] | None = None,
        dry_run: bool = True,
    ) -> DispatchReport:
        """Dispatch an outbound message using direct, failover, or fan-out policy."""
        resolved_policy = RoutingPolicy.coerce(policy)
        corr_id = correlation_id or f"corr_{uuid.uuid4().hex[:12]}"
        if not channels:
            raise ValueError("At least one target channel is required.")

        if resolved_policy == RoutingPolicy.DIRECT:
            adapter = self.get_adapter(channels[0])
            target = self._resolve_target(
                adapter.channel,
                conversation_id=conversation_id,
                targets=targets,
                canonical_user_id=canonical_user_id,
            )
            if not target:
                raise DeliveryError(
                    f"No target conversation_id resolved for channel '{adapter.channel.value}'.",
                    retryable=False,
                )
            env = self._build_channel_envelope(
                channel=adapter.channel,
                target=target,
                text=text,
                quick_replies=quick_replies,
                attachments=attachments,
                thread_id=thread_id,
                correlation_id=corr_id,
                idempotency_key=idempotency_key,
                scope_key_by_channel=False,
                priority=priority,
                metadata=metadata,
            )
            res = self._deliver_resilient(adapter, env, dry_run=dry_run, enqueue_dlq_on_failure=True)
            if res.ok and canonical_user_id:
                self.sessions.append_outbound(canonical_user_id, adapter.channel, env)
            return DispatchReport(policy=resolved_policy, ok=res.ok, results=[res], correlation_id=corr_id)

        if resolved_policy == RoutingPolicy.FAILOVER:
            results: list[DeliveryResult] = []
            for idx, candidate in enumerate(channels):
                adapter = self.get_adapter(candidate)
                target = self._resolve_target(
                    adapter.channel,
                    conversation_id=conversation_id,
                    targets=targets,
                    canonical_user_id=canonical_user_id,
                )
                if not target:
                    results.append(
                        DeliveryResult(
                            ok=False,
                            channel=adapter.channel,
                            conversation_id="",
                            status="failed",
                            formatted_payload={},
                            attempts=0,
                            correlation_id=corr_id,
                            error=f"No linked conversation target for channel '{adapter.channel.value}'.",
                        )
                    )
                    continue
                is_last = idx == len(channels) - 1
                env = self._build_channel_envelope(
                    channel=adapter.channel,
                    target=target,
                    text=text,
                    quick_replies=quick_replies,
                    attachments=attachments,
                    thread_id=thread_id,
                    correlation_id=corr_id,
                    idempotency_key=idempotency_key,
                    scope_key_by_channel=False,
                    priority=priority,
                    metadata=metadata,
                )
                res = self._deliver_resilient(
                    adapter, env, dry_run=dry_run, enqueue_dlq_on_failure=is_last
                )
                results.append(res)
                if res.ok:
                    if canonical_user_id:
                        self.sessions.append_outbound(canonical_user_id, adapter.channel, env)
                    return DispatchReport(policy=resolved_policy, ok=True, results=results, correlation_id=corr_id)
            return DispatchReport(policy=resolved_policy, ok=False, results=results, correlation_id=corr_id)

        # FAN_OUT: send to all channels independently; isolate failures into DLQ
        fan_results: list[DeliveryResult] = []
        for candidate in channels:
            adapter = self.get_adapter(candidate)
            target = self._resolve_target(
                adapter.channel,
                conversation_id=conversation_id,
                targets=targets,
                canonical_user_id=canonical_user_id,
            )
            if not target:
                fan_results.append(
                    DeliveryResult(
                        ok=False,
                        channel=adapter.channel,
                        conversation_id="",
                        status="failed",
                        formatted_payload={},
                        attempts=0,
                        correlation_id=corr_id,
                        error=f"No target conversation_id resolved for channel '{adapter.channel.value}'.",
                    )
                )
                continue
            env = self._build_channel_envelope(
                channel=adapter.channel,
                target=target,
                text=text,
                quick_replies=quick_replies,
                attachments=attachments,
                thread_id=thread_id,
                correlation_id=corr_id,
                idempotency_key=idempotency_key,
                scope_key_by_channel=True,
                priority=priority,
                metadata=metadata,
            )
            res = self._deliver_resilient(adapter, env, dry_run=dry_run, enqueue_dlq_on_failure=True)
            if res.ok and canonical_user_id:
                self.sessions.append_outbound(canonical_user_id, adapter.channel, env)
            fan_results.append(res)

        all_ok = bool(fan_results) and all(r.ok for r in fan_results)
        return DispatchReport(policy=resolved_policy, ok=all_ok, results=fan_results, correlation_id=corr_id)

    async def async_send_message(
        self,
        *,
        channels: Sequence[ChannelType | str],
        text: str,
        policy: RoutingPolicy | str = RoutingPolicy.DIRECT,
        conversation_id: str | None = None,
        targets: Mapping[ChannelType | str, str] | None = None,
        canonical_user_id: str | None = None,
        quick_replies: Sequence[QuickReply] = (),
        attachments: Sequence[MediaAttachment] = (),
        thread_id: str | None = None,
        correlation_id: str | None = None,
        idempotency_key: str | None = None,
        priority: str = "normal",
        metadata: Mapping[str, Any] | None = None,
        dry_run: bool = True,
    ) -> DispatchReport:
        """Async dispatch supporting direct, sequential failover, and concurrent fan-out."""
        resolved_policy = RoutingPolicy.coerce(policy)
        corr_id = correlation_id or f"corr_{uuid.uuid4().hex[:12]}"
        if not channels:
            raise ValueError("At least one target channel is required.")

        if resolved_policy == RoutingPolicy.DIRECT:
            adapter = self.get_adapter(channels[0])
            target = self._resolve_target(
                adapter.channel,
                conversation_id=conversation_id,
                targets=targets,
                canonical_user_id=canonical_user_id,
            )
            if not target:
                raise DeliveryError(
                    f"No target conversation_id resolved for channel '{adapter.channel.value}'.",
                    retryable=False,
                )
            env = self._build_channel_envelope(
                channel=adapter.channel,
                target=target,
                text=text,
                quick_replies=quick_replies,
                attachments=attachments,
                thread_id=thread_id,
                correlation_id=corr_id,
                idempotency_key=idempotency_key,
                scope_key_by_channel=False,
                priority=priority,
                metadata=metadata,
            )
            res = await self._async_deliver_resilient(
                adapter, env, dry_run=dry_run, enqueue_dlq_on_failure=True
            )
            if res.ok and canonical_user_id:
                self.sessions.append_outbound(canonical_user_id, adapter.channel, env)
            return DispatchReport(policy=resolved_policy, ok=res.ok, results=[res], correlation_id=corr_id)

        if resolved_policy == RoutingPolicy.FAILOVER:
            results: list[DeliveryResult] = []
            for idx, candidate in enumerate(channels):
                adapter = self.get_adapter(candidate)
                target = self._resolve_target(
                    adapter.channel,
                    conversation_id=conversation_id,
                    targets=targets,
                    canonical_user_id=canonical_user_id,
                )
                if not target:
                    results.append(
                        DeliveryResult(
                            ok=False,
                            channel=adapter.channel,
                            conversation_id="",
                            status="failed",
                            formatted_payload={},
                            attempts=0,
                            correlation_id=corr_id,
                            error=f"No linked conversation target for channel '{adapter.channel.value}'.",
                        )
                    )
                    continue
                is_last = idx == len(channels) - 1
                env = self._build_channel_envelope(
                    channel=adapter.channel,
                    target=target,
                    text=text,
                    quick_replies=quick_replies,
                    attachments=attachments,
                    thread_id=thread_id,
                    correlation_id=corr_id,
                    idempotency_key=idempotency_key,
                    scope_key_by_channel=False,
                    priority=priority,
                    metadata=metadata,
                )
                res = await self._async_deliver_resilient(
                    adapter, env, dry_run=dry_run, enqueue_dlq_on_failure=is_last
                )
                results.append(res)
                if res.ok:
                    if canonical_user_id:
                        self.sessions.append_outbound(canonical_user_id, adapter.channel, env)
                    return DispatchReport(policy=resolved_policy, ok=True, results=results, correlation_id=corr_id)
            return DispatchReport(policy=resolved_policy, ok=False, results=results, correlation_id=corr_id)

        # FAN_OUT concurrently via asyncio.gather
        async def _send_one(candidate: ChannelType | str) -> DeliveryResult:
            adapter = self.get_adapter(candidate)
            target = self._resolve_target(
                adapter.channel,
                conversation_id=conversation_id,
                targets=targets,
                canonical_user_id=canonical_user_id,
            )
            if not target:
                return DeliveryResult(
                    ok=False,
                    channel=adapter.channel,
                    conversation_id="",
                    status="failed",
                    formatted_payload={},
                    attempts=0,
                    correlation_id=corr_id,
                    error=f"No target conversation_id resolved for channel '{adapter.channel.value}'.",
                )
            env = self._build_channel_envelope(
                channel=adapter.channel,
                target=target,
                text=text,
                quick_replies=quick_replies,
                attachments=attachments,
                thread_id=thread_id,
                correlation_id=corr_id,
                idempotency_key=idempotency_key,
                scope_key_by_channel=True,
                priority=priority,
                metadata=metadata,
            )
            res = await self._async_deliver_resilient(
                adapter, env, dry_run=dry_run, enqueue_dlq_on_failure=True
            )
            if res.ok and canonical_user_id:
                self.sessions.append_outbound(canonical_user_id, adapter.channel, env)
            return res

        fan_results = list(await asyncio.gather(*[_send_one(ch) for ch in channels]))
        all_ok = bool(fan_results) and all(r.ok for r in fan_results)
        return DispatchReport(policy=resolved_policy, ok=all_ok, results=fan_results, correlation_id=corr_id)

    def failover_send(
        self,
        canonical_user_id: str,
        text: str,
        preferred_order: Sequence[ChannelType | str] = (
            ChannelType.WHATSAPP,
            ChannelType.TELEGRAM,
            ChannelType.RCS,
            ChannelType.WEB,
        ),
        dry_run: bool = True,
        idempotency_key: str | None = None,
    ) -> DeliveryResult:
        """Send an outbound notification to the first reachable channel in preferred_order."""
        errors: list[str] = []
        valid_channels: list[ChannelType] = []
        for candidate in preferred_order:
            try:
                adapter = self.get_adapter(candidate)
            except UnsupportedChannelError as exc:
                errors.append(str(exc))
                continue
            valid_channels.append(adapter.channel)

        if valid_channels:
            report = self.send_message(
                channels=valid_channels,
                text=text,
                policy=RoutingPolicy.FAILOVER,
                canonical_user_id=canonical_user_id,
                idempotency_key=idempotency_key,
                dry_run=dry_run,
            )
            for res in report.results:
                if res.ok:
                    return res
                errors.append(f"{res.channel.value}: {res.error}")

        raise DeliveryError(
            f"All failover channels failed for user '{canonical_user_id}': {'; '.join(errors)}"
        )

    def fan_out_send(
        self,
        channels: Sequence[ChannelType | str],
        text: str,
        *,
        targets: Mapping[ChannelType | str, str] | None = None,
        canonical_user_id: str | None = None,
        conversation_id: str | None = None,
        idempotency_key: str | None = None,
        priority: str = "high",
        dry_run: bool = True,
    ) -> DispatchReport:
        """Broadcast an alert/message to all specified channels simultaneously."""
        return self.send_message(
            channels=channels,
            text=text,
            policy=RoutingPolicy.FAN_OUT,
            targets=targets,
            canonical_user_id=canonical_user_id,
            conversation_id=conversation_id,
            idempotency_key=idempotency_key,
            priority=priority,
            dry_run=dry_run,
        )

    # ------------------------------------------------------------------
    # Dead-Letter Queue replay (sync & async)
    # ------------------------------------------------------------------

    def replay_dlq(self, dlq_id: str, *, dry_run: bool = True) -> tuple[DeadLetterEntry, DeliveryResult]:
        """Replay a dead-lettered message through its registered channel adapter."""
        entry = self.ledger.get_dlq(dlq_id)
        adapter = self.get_adapter(entry.channel)
        try:
            result, attempts = execute_with_retry(
                lambda: adapter.send(entry.envelope, dry_run=dry_run),
                self.retry_policy,
                sleep_fn=self._sleep_fn,
            )
            result.attempts = attempts
            result.idempotency_key = entry.idempotency_key
            result.correlation_id = entry.envelope.correlation_id
            if entry.idempotency_key:
                self.ledger.record_delivery(entry.idempotency_key, result)
            updated = self.ledger.mark_dlq_replayed(dlq_id)
            return updated, result
        except DeliveryError as exc:
            updated = self.ledger.mark_dlq_failed_replay(
                dlq_id,
                attempts=exc.attempts,
                last_error=str(exc),
                last_status_code=exc.status_code,
            )
            failed_result = DeliveryResult(
                ok=False,
                channel=entry.channel,
                conversation_id=entry.conversation_id,
                status="dead_lettered",
                formatted_payload=adapter.format_outbound(entry.envelope),
                attempts=exc.attempts,
                idempotency_key=entry.idempotency_key,
                status_code=exc.status_code,
                dlq_id=dlq_id,
                correlation_id=entry.envelope.correlation_id,
                error=str(exc),
            )
            return updated, failed_result

    async def async_replay_dlq(
        self, dlq_id: str, *, dry_run: bool = True
    ) -> tuple[DeadLetterEntry, DeliveryResult]:
        """Async variant of replay_dlq."""
        entry = self.ledger.get_dlq(dlq_id)
        adapter = self.get_adapter(entry.channel)
        try:
            result, attempts = await async_execute_with_retry(
                lambda: adapter.async_send(entry.envelope, dry_run=dry_run),
                self.retry_policy,
                sleep_fn=self._async_sleep_fn,
            )
            result.attempts = attempts
            result.idempotency_key = entry.idempotency_key
            result.correlation_id = entry.envelope.correlation_id
            if entry.idempotency_key:
                self.ledger.record_delivery(entry.idempotency_key, result)
            updated = self.ledger.mark_dlq_replayed(dlq_id)
            return updated, result
        except DeliveryError as exc:
            updated = self.ledger.mark_dlq_failed_replay(
                dlq_id,
                attempts=exc.attempts,
                last_error=str(exc),
                last_status_code=exc.status_code,
            )
            failed_result = DeliveryResult(
                ok=False,
                channel=entry.channel,
                conversation_id=entry.conversation_id,
                status="dead_lettered",
                formatted_payload=adapter.format_outbound(entry.envelope),
                attempts=exc.attempts,
                idempotency_key=entry.idempotency_key,
                status_code=exc.status_code,
                dlq_id=dlq_id,
                correlation_id=entry.envelope.correlation_id,
                error=str(exc),
            )
            return updated, failed_result

    @staticmethod
    def _decode_json(raw_body: bytes) -> dict[str, Any]:
        try:
            decoded = json.loads(raw_body.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise PayloadParseError(f"Invalid JSON webhook body: {exc}") from exc
        if not isinstance(decoded, dict):
            raise PayloadParseError("Webhook JSON body must be an object.")
        return decoded
