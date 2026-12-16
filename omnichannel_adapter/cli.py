"""Command-line interface for omnichannel_adapter."""

from __future__ import annotations

import argparse
import json
import sys
from typing import Any, Sequence

from .models import ChannelType
from .router import OmnichannelRouter
from .server import create_server


def build_sample_payload(channel: ChannelType, user_id: str, text: str) -> dict[str, Any]:
    """Generate a realistic platform-native webhook payload for simulation."""
    if channel == ChannelType.WEB:
        return {
            "user_id": user_id,
            "conversation_id": f"web_conv_{user_id}",
            "text": text,
            "metadata": {"origin": "web-widget"},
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
        description="Channel-agnostic AI agent adapter CLI for Web, Telegram, and RCS.",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    sim = sub.add_parser("simulate", help="Simulate an inbound webhook and print normalized + formatted output.")
    sim.add_argument("--channel", required=True, choices=["web", "telegram", "rcs"])
    sim.add_argument("--text", default="Halo, cek order saya")
    sim.add_argument("--user-id", default="user_demo")

    norm = sub.add_parser("normalize", help="Normalize a raw JSON webhook payload from a channel.")
    norm.add_argument("--channel", required=True, choices=["web", "telegram", "rcs"])
    norm.add_argument("--payload", required=True, help="JSON string of the raw channel payload.")

    caps = sub.add_parser("capabilities", help="Inspect declared channel capabilities.")
    caps.add_argument("--channel", choices=["web", "telegram", "rcs"], default=None)

    srv = sub.add_parser("serve", help="Run the local HTTP webhook server.")
    srv.add_argument("--host", default="127.0.0.1")
    srv.add_argument("--port", type=int, default=8080)

    return parser


def main(argv: Sequence[str] | None = None) -> int:
    parser = create_parser()
    args = parser.parse_args(argv)
    router = OmnichannelRouter()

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
            out = {
                ch_name: router.get_adapter(ch_name).capabilities().to_dict()
                for ch_name in router.list_channels()
            }
        print(json.dumps(out, ensure_ascii=False, indent=2))
        return 0

    if args.command == "serve":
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


if __name__ == "__main__":
    raise SystemExit(main())
