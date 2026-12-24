"""Tests for delivery resilience: idempotency, exponential backoff retries, SQLite & in-memory DLQ, and replay."""

from pathlib import Path
from typing import Any

import pytest

from omnichannel_adapter import (
    ChannelType,
    DeliveryError,
    InMemoryDeliveryLedger,
    OmnichannelRouter,
    OutboundMessage,
    RetryPolicy,
    SQLiteDeliveryLedger,
    TelegramAdapter,
    WhatsAppAdapter,
)
from omnichannel_adapter.models import DeliveryResult


class FlakyTelegramAdapter(TelegramAdapter):
    """Fails a configurable number of times with a given HTTP status code before succeeding."""

    def __init__(self, failures_before_success: int, status_code: int = 429) -> None:
        super().__init__()
        self.failures_remaining = failures_before_success
        self.status_code = status_code
        self.call_count = 0

    def send(
        self,
        message: OutboundMessage,
        dry_run: bool = True,
        timeout_seconds: float = 10.0,
    ) -> DeliveryResult:
        self.call_count += 1
        if self.failures_remaining > 0:
            self.failures_remaining -= 1
            raise DeliveryError(
                f"Simulated HTTP {self.status_code} failure",
                status_code=self.status_code,
            )
        return super().send(message, dry_run=True, timeout_seconds=timeout_seconds)


class ToggleWhatsAppAdapter(WhatsAppAdapter):
    """Fails while should_fail=True; succeeds once flipped to False."""

    def __init__(self, should_fail: bool = True, status_code: int = 503) -> None:
        super().__init__()
        self.should_fail = should_fail
        self.status_code = status_code
        self.call_count = 0

    def send(
        self,
        message: OutboundMessage,
        dry_run: bool = True,
        timeout_seconds: float = 10.0,
    ) -> DeliveryResult:
        self.call_count += 1
        if self.should_fail:
            raise DeliveryError(f"Upstream {self.status_code}", status_code=self.status_code)
        return super().send(message, dry_run=True, timeout_seconds=timeout_seconds)


@pytest.mark.parametrize("ledger_kind", ["memory", "sqlite"])
def test_idempotency_deduplication_prevents_duplicate_sends(ledger_kind: str, tmp_path: Path) -> None:
    ledger: Any = (
        InMemoryDeliveryLedger()
        if ledger_kind == "memory"
        else SQLiteDeliveryLedger(tmp_path / "ledger.db")
    )
    adapter = ToggleWhatsAppAdapter(should_fail=False)
    router = OmnichannelRouter(adapters=[adapter], ledger=ledger)

    first = router.send_message(
        channels=[ChannelType.WHATSAPP],
        conversation_id="628111",
        text="Order confirmed",
        idempotency_key="order-100-confirm",
    )
    second = router.send_message(
        channels=[ChannelType.WHATSAPP],
        conversation_id="628111",
        text="Order confirmed",
        idempotency_key="order-100-confirm",
    )

    assert first.ok is True
    assert first.results[0].deduplicated is False
    assert second.ok is True
    assert second.results[0].deduplicated is True
    assert second.results[0].status == "deduplicated"
    assert adapter.call_count == 1

    if isinstance(ledger, SQLiteDeliveryLedger):
        ledger.close()


def test_retry_with_exponential_backoff_succeeds_on_transient_429() -> None:
    delays: list[float] = []
    flaky = FlakyTelegramAdapter(failures_before_success=2, status_code=429)
    policy = RetryPolicy(max_attempts=4, base_delay_seconds=0.1, backoff_factor=2.0, jitter_ratio=0.25)
    router = OmnichannelRouter(
        adapters=[flaky],
        retry_policy=policy,
        sleep_fn=delays.append,
    )

    report = router.send_message(
        channels=[ChannelType.TELEGRAM],
        conversation_id="55102",
        text="Transient test",
        idempotency_key="retry-ok-1",
    )
    assert report.ok is True
    assert report.results[0].attempts == 3
    assert flaky.call_count == 3
    assert len(delays) == 2
    assert delays[1] > delays[0] * 0.5  # Exponential backoff with jitter


def test_non_retryable_400_fails_fast_and_enqueues_dlq() -> None:
    delays: list[float] = []
    bad_req = FlakyTelegramAdapter(failures_before_success=5, status_code=400)
    router = OmnichannelRouter(
        adapters=[bad_req],
        retry_policy=RetryPolicy(max_attempts=4, base_delay_seconds=0.1),
        sleep_fn=delays.append,
    )

    report = router.send_message(
        channels=[ChannelType.TELEGRAM],
        conversation_id="55102",
        text="Malformed payload",
    )
    assert report.ok is False
    assert bad_req.call_count == 1  # No retries on 400
    assert delays == []
    assert report.results[0].status == "dead_lettered"
    assert report.results[0].dlq_id is not None
    assert router.ledger.dlq_count(status="queued") == 1


def test_permanent_503_routes_to_sqlite_dlq_and_supports_replay(tmp_path: Path) -> None:
    db_file = tmp_path / "dlq.db"
    ledger = SQLiteDeliveryLedger(db_file)
    wa = ToggleWhatsAppAdapter(should_fail=True, status_code=503)
    router = OmnichannelRouter(
        adapters=[wa],
        ledger=ledger,
        retry_policy=RetryPolicy(max_attempts=3, base_delay_seconds=0.01, jitter_ratio=0.0),
        sleep_fn=lambda _: None,
    )

    failed_report = router.send_message(
        channels=[ChannelType.WHATSAPP],
        conversation_id="628999",
        text="Critical DB outage",
        idempotency_key="alert-db-01",
        priority="critical",
    )
    assert failed_report.ok is False
    assert wa.call_count == 3
    dlq_id = failed_report.results[0].dlq_id
    assert dlq_id is not None

    queued = ledger.list_dlq(channel=ChannelType.WHATSAPP, status="queued")
    assert len(queued) == 1
    assert queued[0].dlq_id == dlq_id
    assert queued[0].last_status_code == 503
    assert queued[0].attempts == 3

    # Upstream recovers -> replay succeeds and records idempotency key
    wa.should_fail = False
    replayed_entry, replay_result = router.replay_dlq(dlq_id, dry_run=True)
    assert replay_result.ok is True
    assert replayed_entry.status == "replayed"
    assert replayed_entry.replay_count == 1
    assert replayed_entry.replayed_at is not None
    assert ledger.dlq_count(status="queued") == 0

    # Subsequent duplicate send with same idempotency key is deduplicated
    dedup = router.send_message(
        channels=[ChannelType.WHATSAPP],
        conversation_id="628999",
        text="Critical DB outage",
        idempotency_key="alert-db-01",
    )
    assert dedup.results[0].deduplicated is True
    ledger.close()


async def test_async_retry_and_async_dlq_replay() -> None:
    async def no_sleep(_: float) -> None:
        return None

    wa = ToggleWhatsAppAdapter(should_fail=True, status_code=502)
    router = OmnichannelRouter(
        adapters=[wa],
        retry_policy=RetryPolicy(max_attempts=2, base_delay_seconds=0.01, jitter_ratio=0.0),
        async_sleep_fn=no_sleep,
    )

    report = await router.async_send_message(
        channels=[ChannelType.WHATSAPP],
        conversation_id="628777",
        text="Async alert",
        idempotency_key="async-1",
    )
    assert report.ok is False
    dlq_id = report.results[0].dlq_id
    assert dlq_id is not None

    wa.should_fail = False
    entry, delivery = await router.async_replay_dlq(dlq_id, dry_run=True)
    assert delivery.ok is True
    assert entry.status == "replayed"
