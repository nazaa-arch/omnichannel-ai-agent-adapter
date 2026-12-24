"""Pluggable delivery ledger (in-memory & SQLite), idempotency, retry policy, and DLQ."""

from __future__ import annotations

import asyncio
import json
import random
import sqlite3
import threading
import time
import uuid
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Awaitable, Callable, TypeVar

from .exceptions import DeadLetterNotFoundError, DeliveryError
from .models import ChannelType, DeliveryResult, OutboundMessage, utc_now_iso

T = TypeVar("T")


@dataclass(slots=True)
class RetryPolicy:
    """Exponential backoff with jitter for transient 429/5xx and network failures."""

    max_attempts: int = 3
    base_delay_seconds: float = 0.2
    max_delay_seconds: float = 10.0
    backoff_factor: float = 2.0
    jitter_ratio: float = 0.25
    retryable_status_codes: frozenset[int] = field(
        default_factory=lambda: frozenset({408, 429, 500, 502, 503, 504})
    )

    def is_retryable(self, exc: DeliveryError) -> bool:
        if exc.status_code is not None:
            return exc.status_code in self.retryable_status_codes
        return bool(exc.retryable)

    def compute_delay(self, attempt: int, *, rng: Callable[[], float] | None = None) -> float:
        """Compute backoff delay in seconds for a 1-indexed failed attempt."""
        exponent = max(0, attempt - 1)
        raw = min(self.max_delay_seconds, self.base_delay_seconds * (self.backoff_factor**exponent))
        if self.jitter_ratio <= 0 or raw <= 0:
            return raw
        rand_fn = rng or random.random
        spread = raw * self.jitter_ratio
        jitter = (rand_fn() * 2.0 - 1.0) * spread
        return max(0.0, raw + jitter)


@dataclass(slots=True)
class DeadLetterEntry:
    """Permanently failed outbound envelope stored in the Dead-Letter Queue."""

    dlq_id: str
    channel: ChannelType
    conversation_id: str
    envelope: OutboundMessage
    attempts: int
    last_error: str
    last_status_code: int | None = None
    idempotency_key: str | None = None
    status: str = "queued"  # queued | replayed | discarded
    replay_count: int = 0
    created_at: str = field(default_factory=utc_now_iso)
    updated_at: str = field(default_factory=utc_now_iso)
    replayed_at: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "dlq_id": self.dlq_id,
            "channel": self.channel.value,
            "conversation_id": self.conversation_id,
            "idempotency_key": self.idempotency_key,
            "attempts": self.attempts,
            "last_error": self.last_error,
            "last_status_code": self.last_status_code,
            "status": self.status,
            "replay_count": self.replay_count,
            "created_at": self.created_at,
            "updated_at": self.updated_at,
            "replayed_at": self.replayed_at,
            "envelope": self.envelope.to_dict(),
        }


class DeliveryLedger(ABC):
    """Abstract persistence contract for idempotency tracking and Dead-Letter Queue."""

    backend_name: str = "abstract"

    @abstractmethod
    def get_delivered(self, idempotency_key: str) -> DeliveryResult | None:
        """Return a cached DeliveryResult if idempotency_key was already delivered."""

    @abstractmethod
    def record_delivery(self, idempotency_key: str, result: DeliveryResult) -> None:
        """Persist a successful delivery result under idempotency_key."""

    @abstractmethod
    def enqueue_dlq(
        self,
        *,
        channel: ChannelType,
        envelope: OutboundMessage,
        attempts: int,
        last_error: str,
        last_status_code: int | None = None,
        idempotency_key: str | None = None,
    ) -> DeadLetterEntry:
        """Persist a failed outbound envelope into the Dead-Letter Queue."""

    @abstractmethod
    def get_dlq(self, dlq_id: str) -> DeadLetterEntry:
        """Fetch a single DLQ entry by ID or raise DeadLetterNotFoundError."""

    @abstractmethod
    def list_dlq(
        self,
        *,
        channel: ChannelType | str | None = None,
        status: str | None = None,
        limit: int = 100,
    ) -> list[DeadLetterEntry]:
        """Query DLQ entries optionally filtered by channel and status."""

    @abstractmethod
    def mark_dlq_replayed(self, dlq_id: str) -> DeadLetterEntry:
        """Mark a DLQ entry as replayed."""

    @abstractmethod
    def mark_dlq_failed_replay(
        self,
        dlq_id: str,
        *,
        attempts: int,
        last_error: str,
        last_status_code: int | None = None,
    ) -> DeadLetterEntry:
        """Update a DLQ entry after an unsuccessful replay attempt."""

    @abstractmethod
    def discard_dlq(self, dlq_id: str) -> DeadLetterEntry:
        """Mark a DLQ entry as discarded."""

    @abstractmethod
    def dlq_count(self, status: str | None = "queued") -> int:
        """Return count of DLQ entries matching status (or all if None)."""


class InMemoryDeliveryLedger(DeliveryLedger):
    """Thread-safe in-memory delivery ledger and DLQ."""

    backend_name = "memory"

    def __init__(self) -> None:
        self._lock = threading.RLock()
        self._delivered: dict[str, dict[str, Any]] = {}
        self._dlq: dict[str, DeadLetterEntry] = {}

    def get_delivered(self, idempotency_key: str) -> DeliveryResult | None:
        with self._lock:
            cached = self._delivered.get(idempotency_key)
            if cached is None:
                return None
            result = DeliveryResult.from_dict(cached)
            result.deduplicated = True
            result.status = "deduplicated"
            return result

    def record_delivery(self, idempotency_key: str, result: DeliveryResult) -> None:
        with self._lock:
            self._delivered[idempotency_key] = result.to_dict()

    def enqueue_dlq(
        self,
        *,
        channel: ChannelType,
        envelope: OutboundMessage,
        attempts: int,
        last_error: str,
        last_status_code: int | None = None,
        idempotency_key: str | None = None,
    ) -> DeadLetterEntry:
        now = utc_now_iso()
        entry = DeadLetterEntry(
            dlq_id=f"dlq_{uuid.uuid4().hex[:12]}",
            channel=channel,
            conversation_id=envelope.conversation_id,
            envelope=OutboundMessage.from_dict(envelope.to_dict()),
            attempts=attempts,
            last_error=last_error,
            last_status_code=last_status_code,
            idempotency_key=idempotency_key or envelope.idempotency_key,
            status="queued",
            created_at=now,
            updated_at=now,
        )
        with self._lock:
            self._dlq[entry.dlq_id] = entry
        return entry

    def get_dlq(self, dlq_id: str) -> DeadLetterEntry:
        with self._lock:
            entry = self._dlq.get(dlq_id)
            if entry is None:
                raise DeadLetterNotFoundError(f"DLQ entry '{dlq_id}' not found.")
            return entry

    def list_dlq(
        self,
        *,
        channel: ChannelType | str | None = None,
        status: str | None = None,
        limit: int = 100,
    ) -> list[DeadLetterEntry]:
        ch_filter = ChannelType.coerce(channel) if channel is not None else None
        with self._lock:
            items = list(self._dlq.values())
        if ch_filter is not None:
            items = [item for item in items if item.channel == ch_filter]
        if status is not None:
            items = [item for item in items if item.status == status]
        items.sort(key=lambda item: item.created_at, reverse=True)
        return items[: max(1, limit)]

    def mark_dlq_replayed(self, dlq_id: str) -> DeadLetterEntry:
        with self._lock:
            entry = self.get_dlq(dlq_id)
            now = utc_now_iso()
            entry.status = "replayed"
            entry.replay_count += 1
            entry.replayed_at = now
            entry.updated_at = now
            return entry

    def mark_dlq_failed_replay(
        self,
        dlq_id: str,
        *,
        attempts: int,
        last_error: str,
        last_status_code: int | None = None,
    ) -> DeadLetterEntry:
        with self._lock:
            entry = self.get_dlq(dlq_id)
            entry.attempts += attempts
            entry.replay_count += 1
            entry.last_error = last_error
            entry.last_status_code = last_status_code
            entry.updated_at = utc_now_iso()
            return entry

    def discard_dlq(self, dlq_id: str) -> DeadLetterEntry:
        with self._lock:
            entry = self.get_dlq(dlq_id)
            entry.status = "discarded"
            entry.updated_at = utc_now_iso()
            return entry

    def dlq_count(self, status: str | None = "queued") -> int:
        with self._lock:
            if status is None:
                return len(self._dlq)
            return sum(1 for item in self._dlq.values() if item.status == status)


class SQLiteDeliveryLedger(DeliveryLedger):
    """Persistent SQLite-backed delivery ledger with idempotency store and DLQ."""

    backend_name = "sqlite"

    def __init__(self, db_path: str | Path = ":memory:") -> None:
        self.db_path = str(db_path)
        self._lock = threading.RLock()
        if self.db_path != ":memory:":
            Path(self.db_path).parent.mkdir(parents=True, exist_ok=True)
        self._conn = sqlite3.connect(self.db_path, check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        self._init_schema()

    def _init_schema(self) -> None:
        with self._lock:
            self._conn.execute("PRAGMA journal_mode=WAL;")
            self._conn.execute(
                """
                CREATE TABLE IF NOT EXISTS deliveries (
                    idempotency_key TEXT PRIMARY KEY,
                    channel TEXT NOT NULL,
                    conversation_id TEXT NOT NULL,
                    status TEXT NOT NULL,
                    result_json TEXT NOT NULL,
                    created_at TEXT NOT NULL
                )
                """
            )
            self._conn.execute(
                """
                CREATE TABLE IF NOT EXISTS dlq (
                    dlq_id TEXT PRIMARY KEY,
                    idempotency_key TEXT,
                    channel TEXT NOT NULL,
                    conversation_id TEXT NOT NULL,
                    envelope_json TEXT NOT NULL,
                    attempts INTEGER NOT NULL,
                    last_error TEXT NOT NULL,
                    last_status_code INTEGER,
                    status TEXT NOT NULL,
                    replay_count INTEGER NOT NULL DEFAULT 0,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL,
                    replayed_at TEXT
                )
                """
            )
            self._conn.execute("CREATE INDEX IF NOT EXISTS idx_dlq_status_channel ON dlq(status, channel);")
            self._conn.commit()

    def close(self) -> None:
        with self._lock:
            self._conn.close()

    def get_delivered(self, idempotency_key: str) -> DeliveryResult | None:
        with self._lock:
            row = self._conn.execute(
                "SELECT result_json FROM deliveries WHERE idempotency_key = ?",
                (idempotency_key,),
            ).fetchone()
        if row is None:
            return None
        result = DeliveryResult.from_dict(json.loads(row["result_json"]))
        result.deduplicated = True
        result.status = "deduplicated"
        return result

    def record_delivery(self, idempotency_key: str, result: DeliveryResult) -> None:
        now = utc_now_iso()
        with self._lock:
            self._conn.execute(
                """
                INSERT OR REPLACE INTO deliveries
                    (idempotency_key, channel, conversation_id, status, result_json, created_at)
                VALUES (?, ?, ?, ?, ?, ?)
                """,
                (
                    idempotency_key,
                    result.channel.value,
                    result.conversation_id,
                    result.status,
                    json.dumps(result.to_dict(), ensure_ascii=False),
                    now,
                ),
            )
            self._conn.commit()

    def enqueue_dlq(
        self,
        *,
        channel: ChannelType,
        envelope: OutboundMessage,
        attempts: int,
        last_error: str,
        last_status_code: int | None = None,
        idempotency_key: str | None = None,
    ) -> DeadLetterEntry:
        now = utc_now_iso()
        dlq_id = f"dlq_{uuid.uuid4().hex[:12]}"
        idem = idempotency_key or envelope.idempotency_key
        with self._lock:
            self._conn.execute(
                """
                INSERT INTO dlq (
                    dlq_id, idempotency_key, channel, conversation_id, envelope_json,
                    attempts, last_error, last_status_code, status, replay_count,
                    created_at, updated_at, replayed_at
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'queued', 0, ?, ?, NULL)
                """,
                (
                    dlq_id,
                    idem,
                    channel.value,
                    envelope.conversation_id,
                    json.dumps(envelope.to_dict(), ensure_ascii=False),
                    attempts,
                    last_error,
                    last_status_code,
                    now,
                    now,
                ),
            )
            self._conn.commit()
        return self.get_dlq(dlq_id)

    def get_dlq(self, dlq_id: str) -> DeadLetterEntry:
        with self._lock:
            row = self._conn.execute("SELECT * FROM dlq WHERE dlq_id = ?", (dlq_id,)).fetchone()
        if row is None:
            raise DeadLetterNotFoundError(f"DLQ entry '{dlq_id}' not found.")
        return self._row_to_entry(row)

    def list_dlq(
        self,
        *,
        channel: ChannelType | str | None = None,
        status: str | None = None,
        limit: int = 100,
    ) -> list[DeadLetterEntry]:
        clauses: list[str] = []
        params: list[Any] = []
        if channel is not None:
            clauses.append("channel = ?")
            params.append(ChannelType.coerce(channel).value)
        if status is not None:
            clauses.append("status = ?")
            params.append(status)
        where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        sql = f"SELECT * FROM dlq {where} ORDER BY created_at DESC LIMIT ?"
        params.append(max(1, limit))
        with self._lock:
            rows = self._conn.execute(sql, params).fetchall()
        return [self._row_to_entry(row) for row in rows]

    def mark_dlq_replayed(self, dlq_id: str) -> DeadLetterEntry:
        now = utc_now_iso()
        with self._lock:
            cur = self._conn.execute(
                """
                UPDATE dlq
                SET status = 'replayed', replay_count = replay_count + 1,
                    replayed_at = ?, updated_at = ?
                WHERE dlq_id = ?
                """,
                (now, now, dlq_id),
            )
            self._conn.commit()
            if cur.rowcount == 0:
                raise DeadLetterNotFoundError(f"DLQ entry '{dlq_id}' not found.")
        return self.get_dlq(dlq_id)

    def mark_dlq_failed_replay(
        self,
        dlq_id: str,
        *,
        attempts: int,
        last_error: str,
        last_status_code: int | None = None,
    ) -> DeadLetterEntry:
        now = utc_now_iso()
        with self._lock:
            cur = self._conn.execute(
                """
                UPDATE dlq
                SET attempts = attempts + ?, replay_count = replay_count + 1,
                    last_error = ?, last_status_code = ?, updated_at = ?
                WHERE dlq_id = ?
                """,
                (attempts, last_error, last_status_code, now, dlq_id),
            )
            self._conn.commit()
            if cur.rowcount == 0:
                raise DeadLetterNotFoundError(f"DLQ entry '{dlq_id}' not found.")
        return self.get_dlq(dlq_id)

    def discard_dlq(self, dlq_id: str) -> DeadLetterEntry:
        now = utc_now_iso()
        with self._lock:
            cur = self._conn.execute(
                "UPDATE dlq SET status = 'discarded', updated_at = ? WHERE dlq_id = ?",
                (now, dlq_id),
            )
            self._conn.commit()
            if cur.rowcount == 0:
                raise DeadLetterNotFoundError(f"DLQ entry '{dlq_id}' not found.")
        return self.get_dlq(dlq_id)

    def dlq_count(self, status: str | None = "queued") -> int:
        with self._lock:
            if status is None:
                row = self._conn.execute("SELECT COUNT(*) AS cnt FROM dlq").fetchone()
            else:
                row = self._conn.execute("SELECT COUNT(*) AS cnt FROM dlq WHERE status = ?", (status,)).fetchone()
        return int(row["cnt"]) if row else 0

    @staticmethod
    def _row_to_entry(row: sqlite3.Row) -> DeadLetterEntry:
        return DeadLetterEntry(
            dlq_id=row["dlq_id"],
            channel=ChannelType.coerce(row["channel"]),
            conversation_id=row["conversation_id"],
            envelope=OutboundMessage.from_dict(json.loads(row["envelope_json"])),
            attempts=int(row["attempts"]),
            last_error=row["last_error"],
            last_status_code=row["last_status_code"],
            idempotency_key=row["idempotency_key"],
            status=row["status"],
            replay_count=int(row["replay_count"]),
            created_at=row["created_at"],
            updated_at=row["updated_at"],
            replayed_at=row["replayed_at"],
        )


def execute_with_retry(
    fn: Callable[[], T],
    policy: RetryPolicy,
    *,
    sleep_fn: Callable[[float], None] = time.sleep,
) -> tuple[T, int]:
    """Run a synchronous callable with exponential backoff + jitter on retryable DeliveryError."""
    attempts = 0
    while True:
        attempts += 1
        try:
            return fn(), attempts
        except DeliveryError as exc:
            exc.attempts = attempts
            if attempts >= policy.max_attempts or not policy.is_retryable(exc):
                raise
            delay = policy.compute_delay(attempts)
            if delay > 0:
                sleep_fn(delay)


async def async_execute_with_retry(
    fn: Callable[[], Awaitable[T]],
    policy: RetryPolicy,
    *,
    sleep_fn: Callable[[float], Awaitable[None]] = asyncio.sleep,
) -> tuple[T, int]:
    """Run an async callable with exponential backoff + jitter on retryable DeliveryError."""
    attempts = 0
    while True:
        attempts += 1
        try:
            return await fn(), attempts
        except DeliveryError as exc:
            exc.attempts = attempts
            if attempts >= policy.max_attempts or not policy.is_retryable(exc):
                raise
            delay = policy.compute_delay(attempts)
            if delay > 0:
                await sleep_fn(delay)
