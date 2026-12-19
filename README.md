# Omnichannel AI Agent Channel Adapter (Web / Telegram / RCS)

[![CI](https://github.com/nazaa-arch/omnichannel-ai-agent-adapter/actions/workflows/ci.yml/badge.svg)](https://github.com/nazaa-arch/omnichannel-ai-agent-adapter/actions/workflows/ci.yml) ![Update](https://img.shields.io/badge/label-update%20%7C%202026--12--19-2ea44f) ![License: MIT](https://img.shields.io/badge/license-MIT-blue.svg)

A channel-agnostic AI agent adapter unifying **Web**, **Telegram**, and **RCS Business Messaging** behind a single canonical message schema, webhook router, and cross-channel failover layer—eliminating single-platform API lock-in (such as Meta's WhatsApp Business API restrictions on third-party AI agents effective December 14, 2026).

## Why This Exists

Relying on one proprietary messaging platform exposes AI products to abrupt policy or pricing shifts. This starter repository decouples your AI agent's business logic from channel-specific webhook formats, signature schemes, character limits, and interactive UI payloads:

- **Canonical Inbound & Outbound Schema**: Write your AI agent once against `InboundMessage` and `OutboundMessage`.
- **Built-in Channel Adapters**:
  - `WebAdapter`: First-party web chat widget / REST JSON with HMAC-SHA256 (`X-Web-Signature` / `X-Hub-Signature-256`).
  - `TelegramAdapter`: Telegram Bot API `Update` (`message`, `edited_message`, `callback_query`, media attachments), `X-Telegram-Bot-Api-Secret-Token` verification, and `InlineKeyboardMarkup` formatting.
  - `RCSAdapter`: Google RBM / GSMA RCS (`text`, `suggestionResponse`, `userFile`), HMAC-SHA256 verification (`X-Goog-Signature` / `X-RCS-Signature`), and `contentMessage.suggestions` formatting.
- **Cross-Channel Identity & Failover**: Link a user's Web, Telegram, and RCS handles to one canonical session (`SessionStore.link_identity`) and deliver notifications across a configurable priority chain (`OmnichannelRouter.failover_send`).
- **Zero-Dependency Python Core + Next.js TypeScript Starter**:
  - Python package uses only the Python standard library (zero `pip install` required to run or test).
  - TypeScript/Next.js App Router dashboard (`src/app/page.tsx`) and webhook endpoint (`src/app/api/webhook/[channel]/route.ts`) mirror the canonical adapter layer for interactive inspection.

## Architecture

```text
  Web Widget ──┐
  Telegram   ──┼─▶ ChannelAdapter.verify_signature() ─▶ parse_inbound() ─▶ InboundMessage
  RCS (RBM)  ──┘                                                                │
                                                                                ▼
                                                                    AgentHandler (Your AI)
                                                                                │
  Web / Telegram / RCS ◀─ ChannelAdapter.send() ◀─ format_outbound() ◀─ OutboundMessage
        ▲
        └─ OmnichannelRouter.failover_send() across linked channels
```

### Repository Layout

- `omnichannel_adapter/` — Zero-dependency Python package
  - `models.py` — `ChannelType`, `InboundMessage`, `OutboundMessage`, `QuickReply`, `MediaAttachment`, `ChannelCapabilities`, `DeliveryResult`
  - `adapters/` — `ChannelAdapter` base class (`base.py`), `WebAdapter` (`web.py`), `TelegramAdapter` (`telegram.py`), `RCSAdapter` (`rcs.py`)
  - `session.py` — Thread-safe `SessionStore` with cross-channel identity linking
  - `agent.py` — `AgentHandler` protocol and built-in `RuleBasedDemoAgent`
  - `router.py` — `OmnichannelRouter` (`handle_webhook`, `failover_send`)
  - `server.py` — Built-in `ThreadingHTTPServer` exposing `/health`, `/sessions`, and `POST /webhooks/<channel>`
  - `cli.py` / `__main__.py` — CLI entrypoint (`simulate`, `normalize`, `capabilities`, `serve`)
- `src/` — TypeScript & Next.js App Router starter
  - `src/lib/types.ts` & `src/lib/adapters.ts` — TypeScript mirror of canonical types & adapters
  - `src/app/page.tsx` — Interactive Omnichannel Simulator & Failover Console
  - `src/app/api/webhook/[channel]/route.ts` — Next.js webhook handler
- `tests/` — Python `unittest` suite

## Quick Start (Python)

Requires Python 3.10+ (no external packages needed).

```bash
# 1. Run the test suite
python -m unittest discover -s tests -v

# 2. Simulate an inbound message through Telegram, RCS, or Web
python -m omnichannel_adapter simulate --channel telegram --text "Halo, cek order saya"
python -m omnichannel_adapter simulate --channel rcs --text "cek order"

# 3. Normalize a raw channel payload
python -m omnichannel_adapter normalize --channel web --payload '{"user_id":"u1","text":"Halo"}'

# 4. Inspect declared channel capabilities
python -m omnichannel_adapter capabilities

# 5. Start the local HTTP webhook server
python -m omnichannel_adapter serve --host 127.0.0.1 --port 8080
```

### Embedding in Your Python AI Agent

```python
from omnichannel_adapter import OmnichannelRouter, OutboundMessage, QuickReply
from omnichannel_adapter.models import ChannelType

def my_llm_agent(inbound, history):
    # Plug in OpenAI, Gemini, Anthropic, or local Ollama here
    return OutboundMessage(
        conversation_id=inbound.conversation_id,
        text=f"Echo ({inbound.channel.value}): {inbound.text}",
        quick_replies=[QuickReply(label="Check Order", payload="CHECK_ORDER")],
    )

router = OmnichannelRouter(agent=my_llm_agent)
router.sessions.link_identity("cust_001", ChannelType.RCS, "+6281234567890")
router.sessions.link_identity("cust_001", ChannelType.TELEGRAM, "5510293")

result = router.handle_webhook(
    "telegram",
    headers={},
    raw_body={
        "update_id": 100,
        "message": {"message_id": 1, "from": {"id": 5510293}, "chat": {"id": 5510293}, "text": "Hello!"},
    },
    dry_run=True,
)
print(result.delivery.formatted_payload)

# Proactive notification with automatic channel failover
delivery = router.failover_send(
    "cust_001",
    "Your package is out for delivery.",
    preferred_order=[ChannelType.RCS, ChannelType.TELEGRAM, ChannelType.WEB],
    dry_run=True,
)
print(delivery.channel.value)
```

## Quick Start (Next.js / TypeScript UI)

Requires Node.js 20+.

```bash
npm install
npm run dev
```

Open `http://localhost:3000` to interactively test Web, Telegram, and RCS webhook normalization and inspect side-by-side platform outbound payloads, or send `POST` requests to `/api/webhook/web`, `/api/webhook/telegram`, and `/api/webhook/rcs`.

## License

MIT — see [LICENSE](LICENSE).
