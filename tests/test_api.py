"""Tests for the FastAPI REST & WebSocket server (/health, /v1/channels, /v1/messages/send, /v1/dlq, /v1/ws)."""

import json
import time

from fastapi.testclient import TestClient

from omnichannel_adapter import (
    DeliveryError,
    OmnichannelRouter,
    OutboundMessage,
    RetryPolicy,
    SlackWebhookAdapter,
    TelegramAdapter,
    WebAdapter,
    WhatsAppAdapter,
    compute_hmac_sha256,
    compute_slack_signature,
)
from omnichannel_adapter.api import create_app


class FailingOnceWhatsApp(WhatsAppAdapter):
    def __init__(self) -> None:
        super().__init__(app_secret="wa-sec")
        self.should_fail = True

    def send(self, message: OutboundMessage, dry_run: bool = True, timeout_seconds: float = 10.0):
        if self.should_fail:
            raise DeliveryError("WhatsApp 503", status_code=503)
        return super().send(message, dry_run=True, timeout_seconds=timeout_seconds)


def test_health_and_channels_endpoints() -> None:
    app = create_app()
    client = TestClient(app)

    health = client.get("/health")
    assert health.status_code == 200
    body = health.json()
    assert body["status"] == "ok"
    assert "whatsapp" in body["channels"]
    assert "telegram" in body["channels"]
    assert "slack" in body["channels"]

    channels = client.get("/v1/channels")
    assert channels.status_code == 200
    ch_map = channels.json()["channels"]
    assert ch_map["whatsapp"]["auth_scheme"] == "x-hub-signature-256"
    assert ch_map["telegram"]["auth_scheme"] == "x-telegram-bot-api-secret-token"
    assert ch_map["slack"]["auth_scheme"] == "x-slack-signature"


def test_v1_messages_send_fan_out_failover_and_idempotency() -> None:
    app = create_app()
    client = TestClient(app)

    # Fan-out to Telegram + WhatsApp
    resp = client.post(
        "/v1/messages/send",
        json={
            "policy": "fan_out",
            "channels": ["telegram", "whatsapp"],
            "targets": {"telegram": "55100", "whatsapp": "628123456"},
            "text": "CRITICAL: Disk > 95%",
            "idempotency_key": "disk-alert-1",
            "priority": "critical",
        },
    )
    assert resp.status_code == 200
    data = resp.json()
    assert data["ok"] is True
    assert data["policy"] == "fan_out"
    assert set(data["succeeded_channels"]) == {"telegram", "whatsapp"}

    # Replay same idempotency key -> deduplicated
    resp2 = client.post(
        "/v1/messages/send",
        json={
            "policy": "fan_out",
            "channels": ["telegram", "whatsapp"],
            "targets": {"telegram": "55100", "whatsapp": "628123456"},
            "text": "CRITICAL: Disk > 95%",
            "idempotency_key": "disk-alert-1",
        },
    )
    assert resp2.status_code == 200
    assert all(r["deduplicated"] is True for r in resp2.json()["results"])

    # Unknown channel -> 404
    bad = client.post(
        "/v1/messages/send",
        json={"policy": "direct", "channels": ["fax"], "conversation_id": "1", "text": "hi"},
    )
    assert bad.status_code == 404


def test_v1_webhooks_signature_verification() -> None:
    router = OmnichannelRouter(
        adapters=[
            WhatsAppAdapter(app_secret="wa-secret"),
            TelegramAdapter(secret_token="tg-token"),
            SlackWebhookAdapter(signing_secret="sl-secret"),
            WebAdapter(webhook_secret="web-secret"),
        ]
    )
    client = TestClient(create_app(router=router))

    # WhatsApp valid HMAC
    wa_body = json.dumps(
        {"messages": [{"from": "628123", "id": "w1", "type": "text", "text": {"body": "Halo"}}]}
    ).encode("utf-8")
    wa_sig = "sha256=" + compute_hmac_sha256("wa-secret", wa_body)
    r_ok = client.post(
        "/v1/webhooks/whatsapp",
        content=wa_body,
        headers={"Content-Type": "application/json", "X-Hub-Signature-256": wa_sig},
    )
    assert r_ok.status_code == 200
    assert r_ok.json()["inbound"]["channel"] == "whatsapp"

    # WhatsApp bad HMAC -> 401
    r_bad = client.post(
        "/v1/webhooks/whatsapp",
        content=wa_body,
        headers={"Content-Type": "application/json", "X-Hub-Signature-256": "sha256=nope"},
    )
    assert r_bad.status_code == 401

    # Telegram valid secret token
    tg_body = json.dumps(
        {"update_id": 1, "message": {"message_id": 1, "from": {"id": 9}, "chat": {"id": 9}, "text": "hi"}}
    ).encode("utf-8")
    tg_ok = client.post(
        "/v1/webhooks/telegram",
        content=tg_body,
        headers={"Content-Type": "application/json", "X-Telegram-Bot-Api-Secret-Token": "tg-token"},
    )
    assert tg_ok.status_code == 200

    # Slack valid v0 signature
    sl_body = json.dumps({"event": {"user": "U1", "channel": "C1", "text": "hello"}}).encode("utf-8")
    ts = str(int(time.time()))
    sl_sig = compute_slack_signature("sl-secret", ts, sl_body)
    sl_ok = client.post(
        "/v1/webhooks/slack",
        content=sl_body,
        headers={
            "Content-Type": "application/json",
            "X-Slack-Signature": sl_sig,
            "X-Slack-Request-Timestamp": ts,
        },
    )
    assert sl_ok.status_code == 200


def test_v1_dlq_list_get_replay_and_discard() -> None:
    wa = FailingOnceWhatsApp()
    router = OmnichannelRouter(
        adapters=[wa, TelegramAdapter()],
        retry_policy=RetryPolicy(max_attempts=2, base_delay_seconds=0.0, jitter_ratio=0.0),
        sleep_fn=lambda _: None,
    )
    client = TestClient(create_app(router=router))

    # Send fails -> routed to DLQ
    send_res = client.post(
        "/v1/messages/send",
        json={
            "policy": "direct",
            "channels": ["whatsapp"],
            "conversation_id": "628999",
            "text": "Alert to DLQ",
            "idempotency_key": "dlq-api-1",
        },
    )
    assert send_res.status_code == 200
    assert send_res.json()["ok"] is False
    dlq_id = send_res.json()["dlq_ids"][0]

    # List & get DLQ
    dlq_list = client.get("/v1/dlq?channel=whatsapp&status=queued")
    assert dlq_list.status_code == 200
    assert dlq_list.json()["count"] == 1

    dlq_get = client.get(f"/v1/dlq/{dlq_id}")
    assert dlq_get.status_code == 200
    assert dlq_get.json()["dlq_id"] == dlq_id

    # Recover adapter & replay
    wa.should_fail = False
    replay = client.post(f"/v1/dlq/{dlq_id}/replay")
    assert replay.status_code == 200
    assert replay.json()["delivery"]["ok"] is True
    assert replay.json()["entry"]["status"] == "replayed"

    # Discard endpoint
    discard = client.delete(f"/v1/dlq/{dlq_id}")
    assert discard.status_code == 200
    assert discard.json()["status"] == "discarded"

    # Non-existent DLQ -> 404
    assert client.get("/v1/dlq/dlq_does_not_exist").status_code == 404


def test_websocket_web_chat_endpoint() -> None:
    client = TestClient(create_app())
    with client.websocket_connect("/v1/ws/conv_ws_1") as ws:
        ws.send_json({"user_id": "u_ws", "text": "Halo"})
        reply = ws.receive_json()
        assert reply["inbound"]["channel"] == "web"
        assert reply["inbound"]["metadata"]["transport"] == "websocket"
        assert reply["delivery"]["ok"] is True
