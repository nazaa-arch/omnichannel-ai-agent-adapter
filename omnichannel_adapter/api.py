"""FastAPI REST & WebSocket server for Omnichannel AI Agent Adapter."""

from __future__ import annotations

from typing import Any

from fastapi import FastAPI, HTTPException, Query, Request, WebSocket, WebSocketDisconnect
from pydantic import BaseModel, Field

from .exceptions import (
    DeadLetterNotFoundError,
    DeliveryError,
    PayloadParseError,
    SignatureVerificationError,
    UnsupportedChannelError,
)
from .models import MediaAttachment, QuickReply, RoutingPolicy
from .router import OmnichannelRouter


class AttachmentSchema(BaseModel):
    kind: str = "file"
    url: str = ""
    file_id: str = ""
    mime_type: str = ""
    filename: str = ""
    size_bytes: int | None = None
    caption: str = ""


class QuickReplySchema(BaseModel):
    label: str
    payload: str
    action_type: str = "postback"
    url: str | None = None


class SendMessageRequest(BaseModel):
    policy: str = Field(default="direct", description="direct | failover | fan_out")
    channels: list[str] = Field(..., min_length=1, description="Ordered list of target channel names.")
    text: str = Field(..., min_length=1)
    conversation_id: str | None = None
    targets: dict[str, str] | None = None
    canonical_user_id: str | None = None
    quick_replies: list[QuickReplySchema] = Field(default_factory=list)
    attachments: list[AttachmentSchema] = Field(default_factory=list)
    thread_id: str | None = None
    correlation_id: str | None = None
    idempotency_key: str | None = None
    priority: str = "normal"
    metadata: dict[str, Any] = Field(default_factory=dict)
    dry_run: bool | None = None


class ReplayRequest(BaseModel):
    dry_run: bool | None = None


def create_app(
    router: OmnichannelRouter | None = None,
    *,
    dry_run: bool = True,
    version: str = "1.0.0",
) -> FastAPI:
    """Create a production-ready FastAPI application bound to an OmnichannelRouter."""
    active_router = router or OmnichannelRouter()
    app = FastAPI(
        title="Omnichannel AI Agent Adapter",
        version=version,
        description="Unified omnichannel AI messaging & alert routing across WhatsApp, Telegram, Slack/Webhook, Web Chat, and RCS.",
    )
    app.state.router = active_router
    app.state.dry_run = dry_run

    @app.get("/health")
    async def health() -> dict[str, Any]:
        return {
            "status": "ok",
            "version": version,
            "channels": active_router.list_channels(),
            "ledger_backend": active_router.ledger.backend_name,
            "dlq_queued": active_router.ledger.dlq_count(status="queued"),
            "dry_run": dry_run,
        }

    @app.get("/v1/channels")
    async def list_channels() -> dict[str, Any]:
        return {
            "channels": active_router.channel_info(),
        }

    @app.post("/v1/messages/send")
    async def send_message(payload: SendMessageRequest) -> dict[str, Any]:
        effective_dry_run = dry_run if payload.dry_run is None else payload.dry_run
        try:
            RoutingPolicy.coerce(payload.policy)
            report = await active_router.async_send_message(
                channels=payload.channels,
                text=payload.text,
                policy=payload.policy,
                conversation_id=payload.conversation_id,
                targets=payload.targets,
                canonical_user_id=payload.canonical_user_id,
                quick_replies=[QuickReply(**qr.model_dump()) for qr in payload.quick_replies],
                attachments=[MediaAttachment(**att.model_dump()) for att in payload.attachments],
                thread_id=payload.thread_id,
                correlation_id=payload.correlation_id,
                idempotency_key=payload.idempotency_key,
                priority=payload.priority,
                metadata=payload.metadata,
                dry_run=effective_dry_run,
            )
            return report.to_dict()
        except UnsupportedChannelError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except (ValueError, DeliveryError) as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    async def _handle_webhook_route(channel: str, request: Request) -> dict[str, Any]:
        raw_body = await request.body()
        headers = dict(request.headers.items())
        try:
            result = await active_router.async_handle_webhook(
                channel, headers, raw_body, dry_run=dry_run
            )
            return result.to_dict()
        except UnsupportedChannelError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except SignatureVerificationError as exc:
            raise HTTPException(status_code=401, detail=str(exc)) from exc
        except PayloadParseError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.post("/v1/webhooks/{channel}")
    async def webhook_v1(channel: str, request: Request) -> dict[str, Any]:
        return await _handle_webhook_route(channel, request)

    @app.post("/webhooks/{channel}")
    async def webhook_compat(channel: str, request: Request) -> dict[str, Any]:
        return await _handle_webhook_route(channel, request)

    @app.get("/v1/dlq")
    async def list_dlq(
        channel: str | None = Query(default=None),
        status: str | None = Query(default=None),
        limit: int = Query(default=100, ge=1, le=500),
    ) -> dict[str, Any]:
        try:
            entries = active_router.ledger.list_dlq(channel=channel, status=status, limit=limit)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        return {
            "count": len(entries),
            "entries": [entry.to_dict() for entry in entries],
        }

    @app.get("/v1/dlq/{dlq_id}")
    async def get_dlq(dlq_id: str) -> dict[str, Any]:
        try:
            entry = active_router.ledger.get_dlq(dlq_id)
            return entry.to_dict()
        except DeadLetterNotFoundError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

    @app.post("/v1/dlq/{dlq_id}/replay")
    async def replay_dlq(dlq_id: str, body: ReplayRequest | None = None) -> dict[str, Any]:
        effective_dry_run = dry_run if (body is None or body.dry_run is None) else body.dry_run
        try:
            entry, delivery = await active_router.async_replay_dlq(dlq_id, dry_run=effective_dry_run)
            return {"entry": entry.to_dict(), "delivery": delivery.to_dict()}
        except DeadLetterNotFoundError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except UnsupportedChannelError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

    @app.delete("/v1/dlq/{dlq_id}")
    async def discard_dlq(dlq_id: str) -> dict[str, Any]:
        try:
            entry = active_router.ledger.discard_dlq(dlq_id)
            return entry.to_dict()
        except DeadLetterNotFoundError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

    @app.get("/v1/sessions")
    async def list_sessions() -> dict[str, Any]:
        return {"sessions": active_router.sessions.snapshot()}

    @app.websocket("/v1/ws/{conversation_id}")
    async def websocket_chat(websocket: WebSocket, conversation_id: str) -> None:
        await websocket.accept()
        try:
            while True:
                incoming = await websocket.receive_json()
                if not isinstance(incoming, dict):
                    await websocket.send_json({"error": "WebSocket message must be a JSON object."})
                    continue
                payload = dict(incoming)
                payload.setdefault("conversation_id", conversation_id)
                payload.setdefault("user_id", f"ws_{conversation_id}")
                payload.setdefault("metadata", {})
                if isinstance(payload["metadata"], dict):
                    payload["metadata"].setdefault("transport", "websocket")
                try:
                    result = await active_router.async_handle_webhook(
                        "web", headers={}, raw_body=payload, dry_run=True
                    )
                    await websocket.send_json(result.to_dict())
                except PayloadParseError as exc:
                    await websocket.send_json({"error": str(exc)})
        except WebSocketDisconnect:
            return

    return app
