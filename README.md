# Omnichannel AI Agent Adapter (WhatsApp / Telegram / Slack / Webhook / Web / RCS)

[![CI](https://github.com/nazaa-arch/omnichannel-ai-agent-adapter/actions/workflows/ci.yml/badge.svg)](https://github.com/nazaa-arch/omnichannel-ai-agent-adapter/actions/workflows/ci.yml) ![Version](https://img.shields.io/badge/version-1.0.0-0969da) ![License: MIT](https://img.shields.io/badge/license-MIT-blue.svg)

A production-grade, channel-agnostic omnichannel AI messaging and alert routing adapter unifying **WhatsApp Cloud API**, **Telegram Bot API**, **Slack Events/Webhooks**, **Generic Webhooks**, **WebSocket/HTTP Web Chat**, and **RCS Business Messaging** behind a single canonical event schema, resilient delivery engine, and FastAPI REST/WebSocket API.

## Key Capabilities

- **Normalized Omnichannel Event & Outbound Envelope**:
  - Canonical `InboundMessage` and `OutboundMessage` models with media/attachment descriptors (`kind`, `url`, `file_id`, `mime_type`, `filename`, `size_bytes`, `caption`), `thread_id`, `session_id`, `correlation_id`, `idempotency_key`, and `priority`.
  - Built-in ingress/egress adapters:
    - `WhatsAppAdapter` — Meta WhatsApp Cloud API (`entry[].changes[].value.messages[]`, interactive reply buttons, media attachments, `X-Hub-Signature-256` HMAC-SHA256 verification).
    - `TelegramAdapter` — Telegram Bot API (`message`, `edited_message`, `callback_query`, forum `message_thread_id`, media attachments, `X-Telegram-Bot-Api-Secret-Token` verification, `InlineKeyboardMarkup`).
    - `SlackWebhookAdapter` — Slack Events API & Block Kit / Incoming Webhooks (`v0=` `X-Slack-Signature` + `X-Slack-Request-Timestamp` replay-window verification, `thread_ts`, buttons, images).
    - `GenericWebhookAdapter` — Signed JSON webhooks (`X-Webhook-Signature` / `X-Hub-Signature-256`).
    - `WebAdapter` — First-party WebSocket & HTTP web chat widgets (`X-Web-Signature` / `X-Hub-Signature-256`).
    - `RCSAdapter` — Google RBM / GSMA RCS (`X-Goog-Signature` / `X-RCS-Signature`, `contentMessage.suggestions`).
- **Delivery Resilience (Idempotency + Exponential Backoff + DLQ)**:
  - Pluggable `DeliveryLedger` (`InMemoryDeliveryLedger` or persistent WAL-mode `SQLiteDeliveryLedger`) prevents duplicate sends via `idempotency_key`.
  - `RetryPolicy` automatically retries transient `408`/`429`/`5xx` and network errors with exponential backoff and jitter, while failing fast on permanent `4xx` errors.
  - Permanently failed envelopes are routed to a queryable **Dead-Letter Queue (DLQ)** with full replay (`replay_dlq` / `POST /v1/dlq/{dlq_id}/replay`) and discard support.
- **Channel Failover & Fan-Out Routing Policies**:
  - `RoutingPolicy.DIRECT`: Single-channel resilient delivery.
  - `RoutingPolicy.FAILOVER`: Ordered priority chain (e.g., `WhatsApp -> Telegram -> Web`) stopping on first success.
  - `RoutingPolicy.FAN_OUT`: Broadcast critical alerts across multiple channels simultaneously (concurrent via `asyncio.gather` in async mode) with per-channel idempotency and isolated DLQ capture.
- **FastAPI REST/WebSocket Server, Async Python SDK & CLI**:
  - `GET /health`, `GET /v1/channels`, `POST /v1/messages/send`, `POST /v1/webhooks/{channel}`, `GET /v1/dlq`, `GET /v1/dlq/{dlq_id}`, `POST /v1/dlq/{dlq_id}/replay`, `DELETE /v1/dlq/{dlq_id}`, `GET /v1/sessions`, and `WS /v1/ws/{conversation_id}`.

## Architecture

```text
  WhatsApp Cloud ─┐
  Telegram Bot   ─┤
  Slack / Webhook ┼─▶ verify_signature() ─▶ parse_inbound() ─▶ InboundMessage (thread/correlation)
  WebSocket / Web ┤                                                     │
  RCS (RBM)      ─┘                                                     ▼
                                                            AgentHandler / Alert Router
                                                                        │
                                             RoutingPolicy: DIRECT | FAILOVER | FAN_OUT
                                                                        │
                                             Idempotency Ledger ─▶ Retry (Backoff+Jitter)
                                                   │                    │
                                             (dedup hit)        (exhausted / 4xx)
                                                                        ▼
                                                                SQLite / Memory DLQ ──▶ Replay
```

## Quick Start

Requires Python 3.10+.

```bash
# 1. Install package with dev dependencies
pip install -e ".[dev]"

# 2. Run lint & test suite
ruff check .
pytest -v

# 3. Simulate an inbound webhook on any channel
omnichannel-adapter simulate --channel whatsapp --text "Halo, cek order saya"
omnichannel-adapter simulate --channel slack --text "Database latency spike"

# 4. Dispatch a fan-out alert with persistent SQLite idempotency ledger
omnichannel-adapter --db ./omnichannel.db send \
  --channels whatsapp,telegram,slack \
  --policy fan_out \
  --priority critical \
  --idempotency-key inc-2026-001 \
  --text "CRITICAL: Primary DB failover triggered"

# 5. Inspect or replay Dead-Letter Queue entries
omnichannel-adapter --db ./omnichannel.db dlq list
omnichannel-adapter --db ./omnichannel.db dlq replay <dlq_id>

# 6. Start the FastAPI REST & WebSocket server
omnichannel-adapter --db ./omnichannel.db serve --host 127.0.0.1 --port 8080
```

## Async Python SDK Example

```python
import asyncio
from omnichannel_adapter import (
    ChannelType,
    OmnichannelRouter,
    RetryPolicy,
    RoutingPolicy,
    SQLiteDeliveryLedger,
)

async def main() -> None:
    ledger = SQLiteDeliveryLedger("./deliveries.db")
    router = OmnichannelRouter(
        ledger=ledger,
        retry_policy=RetryPolicy(max_attempts=3, base_delay_seconds=0.2, jitter_ratio=0.25),
    )

    # Concurrent fan-out for a critical incident
    report = await router.async_send_message(
        channels=[ChannelType.WHATSAPP, ChannelType.TELEGRAM, ChannelType.SLACK],
        policy=RoutingPolicy.FAN_OUT,
        targets={
            ChannelType.WHATSAPP: "6281234567890",
            ChannelType.TELEGRAM: "5510293",
            ChannelType.SLACK: "C01INCIDENTS",
        },
        text="CRITICAL: Checkout API 5xx rate > 5%",
        idempotency_key="incident-2026-042",
        priority="critical",
        dry_run=True,
    )
    print(report.to_dict())
    ledger.close()

asyncio.run(main())
```

## REST & WebSocket API Endpoints

| Method | Path | Description |
| :--- | :--- | :--- |
| `GET` | `/health` | Service status, registered channels, ledger backend, queued DLQ count |
| `GET` | `/v1/channels` | Registered channel capabilities and webhook auth schemes |
| `POST` | `/v1/messages/send` | Send via `direct`, `failover`, or `fan_out` with idempotency & retries |
| `POST` | `/v1/webhooks/{channel}` | Verify signature, normalize inbound event, invoke agent, deliver reply |
| `GET` | `/v1/dlq` | List dead-lettered messages (filterable by `channel`, `status`, `limit`) |
| `GET` | `/v1/dlq/{dlq_id}` | Inspect a single DLQ entry and its original outbound envelope |
| `POST` | `/v1/dlq/{dlq_id}/replay` | Replay a dead-lettered envelope through its channel adapter |
| `DELETE` | `/v1/dlq/{dlq_id}` | Discard a DLQ entry |
| `GET` | `/v1/sessions` | Inspect active cross-channel user sessions |
| `WS` | `/v1/ws/{conversation_id}` | Real-time WebSocket web chat normalized through `WebAdapter` |

## License

MIT — see [LICENSE](LICENSE).
