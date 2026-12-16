"""Channel-agnostic AI agent protocol and built-in starter agents."""

from __future__ import annotations

from typing import Protocol

from .models import InboundMessage, OutboundMessage, QuickReply
from .session import SessionTurn


class AgentHandler(Protocol):
    """Any callable or class matching this signature can power the router."""

    def __call__(self, message: InboundMessage, history: list[SessionTurn]) -> OutboundMessage: ...


class RuleBasedDemoAgent:
    """Zero-dependency starter AI agent demonstrating channel-agnostic responses."""

    def __init__(self, brand_name: str = "OmniAgent") -> None:
        self.brand_name = brand_name

    def __call__(self, message: InboundMessage, history: list[SessionTurn]) -> OutboundMessage:
        lowered = message.text.lower().strip()
        turn_count = len(history)

        if any(word in lowered for word in ("halo", "hello", "hi", "start", "/start")):
            reply = (
                f"Halo! Saya {self.brand_name}. Pesan Anda dari kanal "
                f"{message.channel.value.upper()} berhasil dinormalisasi (turn #{turn_count}). "
                "Ada yang bisa saya bantu hari ini?"
            )
            quick_replies = [
                QuickReply(label="Cek Status Order", payload="CHECK_ORDER"),
                QuickReply(label="Bantuan Agent", payload="HUMAN_HANDOFF"),
                QuickReply(
                    label="Dokumentasi",
                    payload="OPEN_DOCS",
                    action_type="url",
                    url="https://github.com",
                ),
            ]
        elif "order" in lowered or message.postback_payload == "CHECK_ORDER":
            reply = (
                "Status pesanan #INV-2026-881: Sedang dalam pengiriman (estimasi tiba besok). "
                "Riwayat percakapan Anda tetap tersinkronisasi lintas Web, Telegram, dan RCS."
            )
            quick_replies = [
                QuickReply(label="Lacak Kurir", payload="TRACK_COURIER"),
                QuickReply(label="Menu Utama", payload="/start"),
            ]
        elif "human" in lowered or message.postback_payload == "HUMAN_HANDOFF":
            reply = "Permintaan eskalasi ke agen manusia dicatat. Konteks percakapan siap diteruskan tanpa terkunci di satu platform."
            quick_replies = [QuickReply(label="Menu Utama", payload="/start")]
        else:
            reply = (
                f"[{self.brand_name} | {message.channel.value}] "
                f"Menerima: \"{message.text}\" (total riwayat: {turn_count} pesan)."
            )
            quick_replies = [
                QuickReply(label="Cek Status Order", payload="CHECK_ORDER"),
                QuickReply(label="Bantuan Agent", payload="HUMAN_HANDOFF"),
            ]

        return OutboundMessage(
            conversation_id=message.conversation_id,
            text=reply,
            quick_replies=quick_replies,
            reply_to_message_id=message.message_id,
            metadata={"turn_count": turn_count, "source_channel": message.channel.value},
        )
