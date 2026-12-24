"""Command-line interface for omnichannel_adapter."""

from __future__ import annotations

import argparse
import json
import sys
from typing import Any, Sequence

from .ledger import DeliveryLedger, InMemoryDeliveryLedger, SQLiteDeliveryLedger
from .models import ChannelType
from .router import OmnichannelRouter
from .server import create_server

ALL_CHANNELS = [ch.value for ch in ChannelType]


def build_sample_payload(channel: ChannelType, user_id: str, text: str) -> dict[str, Any]:
    """Generate a realistic platform-native webhook payload for simulation."""
    if channel == ChannelType.WEB:
        return {
            "user_id": user_id,
            "conversation_id": f"web_conv_{user_id}",
            "text": text,
            "metadata": {"origin": "web-widget"},
        }
    if channel == ChannelType.WHATSAPP:
        phone = user_id.lstrip("+") if user_id.lstrip("+").isdigit() else "6281234567890"
        return {
            "object": "whatsapp_business_account",
            "entry": [
                {
                    "id": "waba_001",
                    "changes": [
                        {
                            "field": "messages",
                            "value": {
                                "messaging_product": "whatsapp",
                                "metadata": {"phone_number_id": "100200300", "display_phone_number": "15551234567"},
                                "contacts": [{"profile": {"name": user_id}, "wa_id": phone}],
                                "messages": [
                                    {
                                        "from": phone,
                                        "id": "wamid.HBgLMjAyNjEyMjQ=",
                                        "timestamp": "1797440000",
                                        "type": "text",
                                        "text": {"body": text},
                                    }
                                ],
                            },
                        }
                    ],
                }
            ],
        }
    if channel == ChannelType.TELEGRAM:
        numeric_id = abs(hash(user_id)) % 10_000_000 or 1001
        return {
            "update_id": 9001,
            "message": {
                "message_id": 42,
                "from": {"id": numeric_id, "first_name": user_id, "username": user_id},
                "chat": {"id": numeric_id, "type": "private"},
                "date": 1797440000,
                "text": text,
            },
        }
    if channel == ChannelType.SLACK:
        return {
            "team_id": "T01DEMO",
            "event_id": "Ev01DEMO",
            "event": {
                "type": "message",
                "user": user_id,
                "channel": "C01ALERTS",
                "ts": "1797440000.000100",
                "text": text,
            },
        }
    if channel == ChannelType.WEBHOOK:
        return {
            "user_id": user_id,
            "conversation_id": f"wh_{user_id}",
            "text": text,
            "metadata": {"source": "cli-webhook"},
        }
    if channel == ChannelType.RCS:
        phone = user_id if user_id.startswith("+") else "+6281234567890"
        return {
            "agentId": "omnichannel-agent",
            "senderPhoneNumber": phone,
            "conversationId": phone,
            "messageId": "rcs_msg_001",
            "eventType": "TEXT",
            "text": text,
        }
    raise ValueError(f"Unsupported channel: {channel}")


def create_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="omnichannel-adapter",
        description="Unified omnichannel AI messaging & alert routing CLI.",
    )
    parser.add_argument(
        "--db",
        default=None,
        help="Optional SQLite database path for persistent delivery ledger & DLQ.",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    sim = sub.add_parser("simulate", help="Simulate an inbound webhook and print normalized + formatted output.")
    sim.add_argument("--channel", required=True, choices=ALL_CHANNELS)
    sim.add_argument("--text", default="Halo, cek order saya")
    sim.add_argument("--user-id", default="user_demo")

    norm = sub.add_parser("normalize", help="Normalize a raw JSON webhook payload from a channel.")
    norm.add_argument("--channel", required=True, choices=ALL_CHANNELS)
    norm.add_argument("--payload", required=True, help="JSON string of the raw channel payload.")

    caps = sub.add_parser("capabilities", help="Inspect declared channel capabilities.")
    caps.add_argument("--channel", choices=ALL_CHANNELS, default=None)

    send = sub.add_parser("send", help="Dispatch an outbound message with direct, failover, or fan_out policy.")
    send.add_argument("--channels", required=True, help="Comma-separated channel list (e.g. whatsapp,telegram).")
    send.add_argument("--text", required=True)
    send.add_argument("--conversation-id", default="demo-conv-001")
    send.add_argument("--policy", choices=["direct", "failover", "fan_out"], default="direct")
    send.add_argument("--idempotency-key", default=None)
    send.add_argument("--priority", choices=["low", "normal", "high", "critical"], default="normal")

    dlq = sub.add_parser("dlq", help="Inspect or replay Dead-Letter Queue entries.")
    dlq_sub = dlq.add_subparsers(dest="dlq_command", required=True)
    dlq_list = dlq_sub.add_parser("list", help="List DLQ entries.")
    dlq_list.add_argument("--channel", choices=ALL_CHANNELS, default=None)
    dlq_list.add_argument("--status", default=None)
    dlq_replay = dlq_sub.add_parser("replay", help="Replay a DLQ entry by ID.")
    dlq_replay.add_argument("dlq_id")

    srv = sub.add_parser("serve", help="Run the omnichannel API & webhook server.")
    srv.add_argument("--host", default="127.0.0.1")
    srv.add_argument("--port", type=int, default=8080)
    srv.add_argument("--backend", choices=["fastapi", "stdlib"], default="fastapi")

    return parser


def _build_ledger(db_path: str | None) -> DeliveryLedger:
    if db_path:
        return SQLiteDeliveryLedger(db_path)
    return InMemoryDeliveryLedger()


def main(argv: Sequence[str] | None = None) -> int:
    parser = create_parser()
    args = parser.parse_args(argv)
    ledger = _build_ledger(args.db)
    router = OmnichannelRouter(ledger=ledger)

    try:
        if args.command == "simulate":
            ch = ChannelType.coerce(args.channel)
            sample = build_sample_payload(ch, args.user_id, args.text)
            result = router.handle_webhook(ch, headers={}, raw_body=sample, dry_run=True)
            print(json.dumps(result.to_dict(), ensure_ascii=False, indent=2))
            return 0

        if args.command == "normalize":
            ch = ChannelType.coerce(args.channel)
            payload = json.loads(args.payload)
            adapter = router.get_adapter(ch)
            inbound = adapter.parse_inbound(payload)
            print(json.dumps(inbound.to_dict(), ensure_ascii=False, indent=2))
            return 0

        if args.command == "capabilities":
            if args.channel:
                ch = ChannelType.coerce(args.channel)
                out = {ch.value: router.get_adapter(ch).capabilities().to_dict()}
            else:
                out = router.channel_info()
            print(json.dumps(out, ensure_ascii=False, indent=2))
            return 0

        if args.command == "send":
            channels = [c.strip() for c in args.channels.split(",") if c.strip()]
            report = router.send_message(
                channels=channels,
                text=args.text,
                policy=args.policy,
                conversation_id=args.conversation_id,
                idempotency_key=args.idempotency_key,
                priority=args.priority,
                dry_run=True,
            )
            print(json.dumps(report.to_dict(), ensure_ascii=False, indent=2))
            return 0 if report.ok else 2

        if args.command == "dlq":
            if args.dlq_command == "list":
                entries = router.ledger.list_dlq(channel=args.channel, status=args.status)
                print(json.dumps({"count": len(entries), "entries": [e.to_dict() for e in entries]}, indent=2))
                return 0
            if args.dlq_command == "replay":
                entry, delivery = router.replay_dlq(args.dlq_id, dry_run=True)
                print(json.dumps({"entry": entry.to_dict(), "delivery": delivery.to_dict()}, indent=2))
                return 0 if delivery.ok else 2

        if args.command == "serve":
            if args.backend == "fastapi":
                import uvicorn

                from .api import create_app

                app = create_app(router=router, dry_run=True)
                uvicorn.run(app, host=args.host, port=args.port)
                return 0

            server = create_server(host=args.host, port=args.port, router=router, dry_run=True)
            print(
                f"Omnichannel adapter server listening on http://{args.host}:{args.port} "
                f"(channels: {', '.join(router.list_channels())})",
                file=sys.stderr,
            )
            try:
                server.serve_forever()
            except KeyboardInterrupt:
                pass
            finally:
                server.server_close()
            return 0

        return 1
    finally:
        if isinstance(ledger, SQLiteDeliveryLedger):
            ledger.close()


if __name__ == "__main__":
    raise SystemExit(main())
