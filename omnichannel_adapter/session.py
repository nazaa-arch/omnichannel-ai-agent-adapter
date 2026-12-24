"""Thread-safe in-memory session and cross-channel identity store."""

from __future__ import annotations

import threading
from dataclasses import dataclass, field
from typing import Any

from .models import ChannelType, InboundMessage, OutboundMessage, utc_now_iso


@dataclass(slots=True)
class SessionTurn:
    """Single message turn stored in canonical session history."""

    role: str  # user | assistant
    channel: str
    text: str
    timestamp: str = field(default_factory=utc_now_iso)
    metadata: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "role": self.role,
            "channel": self.channel,
            "text": self.text,
            "timestamp": self.timestamp,
            "metadata": dict(self.metadata),
        }


class SessionStore:
    """Manages conversation history and cross-channel user identity mapping."""

    def __init__(self, max_turns: int = 50) -> None:
        self._lock = threading.RLock()
        self._max_turns = max_turns
        self._sessions: dict[str, list[SessionTurn]] = {}
        # Maps (channel, channel_user_id) -> canonical_user_id
        self._identity_index: dict[tuple[str, str], str] = {}
        # Maps canonical_user_id -> {channel: (channel_user_id, conversation_id)}
        self._user_channels: dict[str, dict[str, tuple[str, str]]] = {}

    def link_identity(
        self,
        canonical_user_id: str,
        channel: ChannelType | str,
        channel_user_id: str,
        conversation_id: str | None = None,
    ) -> None:
        """Bind a channel-specific user ID to a canonical cross-channel user ID."""
        ch = ChannelType.coerce(channel).value
        conv_id = conversation_id or channel_user_id
        with self._lock:
            self._identity_index[(ch, channel_user_id)] = canonical_user_id
            self._user_channels.setdefault(canonical_user_id, {})[ch] = (channel_user_id, conv_id)

    def resolve_canonical_user(self, inbound: InboundMessage) -> str:
        """Return canonical user ID for an inbound message and remember its channel handle."""
        ch = inbound.channel.value
        with self._lock:
            key = (ch, inbound.user_id)
            canonical = self._identity_index.get(key)
            if not canonical:
                canonical = f"{ch}:{inbound.user_id}"
                self._identity_index[key] = canonical
            self._user_channels.setdefault(canonical, {})[ch] = (inbound.user_id, inbound.conversation_id)
            return canonical

    def get_channel_target(self, canonical_user_id: str, channel: ChannelType | str) -> str | None:
        """Return the last known conversation_id for a canonical user on a given channel."""
        ch = ChannelType.coerce(channel).value
        with self._lock:
            channels = self._user_channels.get(canonical_user_id, {})
            entry = channels.get(ch)
            return entry[1] if entry else None

    def append_inbound(self, canonical_user_id: str, inbound: InboundMessage) -> None:
        with self._lock:
            history = self._sessions.setdefault(canonical_user_id, [])
            history.append(
                SessionTurn(
                    role="user",
                    channel=inbound.channel.value,
                    text=inbound.text,
                    timestamp=inbound.timestamp,
                    metadata={"message_id": inbound.message_id},
                )
            )
            if len(history) > self._max_turns:
                del history[: len(history) - self._max_turns]

    def append_outbound(self, canonical_user_id: str, channel: ChannelType, outbound: OutboundMessage) -> None:
        with self._lock:
            history = self._sessions.setdefault(canonical_user_id, [])
            history.append(
                SessionTurn(
                    role="assistant",
                    channel=channel.value,
                    text=outbound.text,
                    metadata={"quick_replies": [qr.label for qr in outbound.quick_replies]},
                )
            )
            if len(history) > self._max_turns:
                del history[: len(history) - self._max_turns]

    def get_history(self, canonical_user_id: str) -> list[SessionTurn]:
        with self._lock:
            return list(self._sessions.get(canonical_user_id, []))

    def snapshot(self) -> dict[str, Any]:
        """Return a serializable snapshot of all active sessions and channel bindings."""
        with self._lock:
            return {
                uid: {
                    "channels": {ch: {"user_id": pair[0], "conversation_id": pair[1]} for ch, pair in self._user_channels.get(uid, {}).items()},
                    "turns": [turn.to_dict() for turn in turns],
                }
                for uid, turns in self._sessions.items()
            }
