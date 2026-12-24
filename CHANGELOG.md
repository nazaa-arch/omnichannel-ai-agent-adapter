# Changelog

All notable changes to **omnichannel-ai-agent-adapter** are documented in this file.

## [1.0.0] - 2026-12-24 (`update`)

### Added
- **Expanded Channel Adapters**: Added `WhatsAppAdapter` (Meta WhatsApp Cloud API with `X-Hub-Signature-256` HMAC-SHA256 verification), `SlackWebhookAdapter` (Slack Events API, Block Kit, `v0=` `X-Slack-Signature` with replay-window protection), and `GenericWebhookAdapter` (`X-Webhook-Signature` HMAC-SHA256).
- **Enhanced Canonical Event & Envelope Schema**: Added `thread_id`, `session_id`, `correlation_id`, `idempotency_key`, `priority`, and extended `MediaAttachment` (`size_bytes`, `caption`) + `DispatchReport` / `RoutingPolicy`.
- **Delivery Resilience Engine (`ledger.py`)**: Added pluggable `DeliveryLedger` (`InMemoryDeliveryLedger` & persistent WAL-mode `SQLiteDeliveryLedger`) for idempotency deduplication, `RetryPolicy` with exponential backoff + jitter for transient `408`/`429`/`5xx` errors, and a queryable Dead-Letter Queue (DLQ) with replay & discard support.
- **Failover & Fan-Out Routing Policies**: Added `send_message` / `async_send_message` supporting `direct`, ordered `failover`, and concurrent `fan_out` alert broadcasting with per-channel idempotency and isolated DLQ routing.
- **FastAPI REST & WebSocket Server (`api.py`)**: Added `/health`, `/v1/channels`, `/v1/messages/send`, `/v1/webhooks/{channel}`, `/v1/dlq`, `/v1/dlq/{dlq_id}/replay`, `/v1/sessions`, and `WS /v1/ws/{conversation_id}`.
- **Upgraded CLI**: Added `--db`, `send` (with `--policy`, `--channels`, `--idempotency-key`), `dlq list`, `dlq replay`, and `--backend fastapi|stdlib` on `serve`.
- **CI & Tooling**: Upgraded GitHub Actions CI to install dev dependencies, run `ruff check .`, and run the full `pytest -v` test suite on Python 3.11 and 3.13.

## [0.1.1] - 2026-12-19 (`update`)

### Added
- GitHub Actions CI workflow (`.github/workflows/ci.yml`) running `unittest` on Python 3.11 and 3.13.
- CI status, update (`2026-12-19`), and MIT license badges in `README.md`.
- Repository `update` label and topic metadata for automated maintenance tracking.

## [0.1.0] - Senin, 14 Desember 2026 (19.17 WIB)

### Added
- Initial MVP implementation for **Omnichannel AI Agent Channel Adapter (Web / Telegram / RCS)**.
