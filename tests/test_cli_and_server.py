"""Unit tests for the CLI and zero-dependency HTTP webhook server."""

import io
import json
import threading
import urllib.error
import urllib.request
from contextlib import redirect_stdout
from pathlib import Path

import pytest

from omnichannel_adapter import OmnichannelRouter, RCSAdapter, TelegramAdapter, WebAdapter
from omnichannel_adapter.cli import main as cli_main
from omnichannel_adapter.server import create_server


def test_cli_simulate_capabilities_normalize_and_send(tmp_path: Path) -> None:
    buf = io.StringIO()
    with redirect_stdout(buf):
        code = cli_main(["simulate", "--channel", "whatsapp", "--text", "Halo"])
    assert code == 0
    data = json.loads(buf.getvalue())
    assert data["inbound"]["channel"] == "whatsapp"
    assert data["delivery"]["status"] == "dry_run"

    buf2 = io.StringIO()
    with redirect_stdout(buf2):
        code2 = cli_main(["capabilities", "--channel", "slack"])
    assert code2 == 0
    caps = json.loads(buf2.getvalue())
    assert caps["slack"]["auth_scheme"] == "x-slack-signature"

    buf3 = io.StringIO()
    raw = json.dumps({"user_id": "u_cli", "text": "cek order"})
    with redirect_stdout(buf3):
        code3 = cli_main(["normalize", "--channel", "web", "--payload", raw])
    assert code3 == 0
    assert json.loads(buf3.getvalue())["user_id"] == "u_cli"

    # Fan-out send with persistent SQLite ledger & idempotency
    db_path = str(tmp_path / "cli_ledger.db")
    buf4 = io.StringIO()
    with redirect_stdout(buf4):
        code4 = cli_main(
            [
                "--db",
                db_path,
                "send",
                "--channels",
                "whatsapp,telegram",
                "--policy",
                "fan_out",
                "--text",
                "Deployment complete",
                "--idempotency-key",
                "cli-key-1",
            ]
        )
    assert code4 == 0
    send_out = json.loads(buf4.getvalue())
    assert send_out["ok"] is True
    assert set(send_out["succeeded_channels"]) == {"whatsapp", "telegram"}

    # Second send with same DB & key deduplicates
    buf5 = io.StringIO()
    with redirect_stdout(buf5):
        code5 = cli_main(
            [
                "--db",
                db_path,
                "send",
                "--channels",
                "whatsapp,telegram",
                "--policy",
                "fan_out",
                "--text",
                "Deployment complete",
                "--idempotency-key",
                "cli-key-1",
            ]
        )
    assert code5 == 0
    send_out2 = json.loads(buf5.getvalue())
    assert all(r["deduplicated"] is True for r in send_out2["results"])

    # DLQ list on empty DB
    buf6 = io.StringIO()
    with redirect_stdout(buf6):
        code6 = cli_main(["--db", db_path, "dlq", "list"])
    assert code6 == 0
    assert json.loads(buf6.getvalue())["count"] == 0


def test_stdlib_http_server_compat() -> None:
    router = OmnichannelRouter(adapters=[WebAdapter(webhook_secret="sec"), TelegramAdapter(), RCSAdapter()])
    server = create_server(host="127.0.0.1", port=0, router=router, dry_run=True)
    port = server.server_address[1]
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/health") as resp:
            assert resp.status == 200
            assert json.loads(resp.read().decode("utf-8"))["status"] == "ok"

        tg_body = json.dumps(
            {
                "update_id": 1,
                "message": {"message_id": 2, "from": {"id": 55}, "chat": {"id": 55}, "text": "Halo"},
            }
        ).encode("utf-8")
        req = urllib.request.Request(
            f"http://127.0.0.1:{port}/webhooks/telegram",
            data=tg_body,
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with urllib.request.urlopen(req) as resp:
            assert resp.status == 200
            assert json.loads(resp.read().decode("utf-8"))["delivery"]["formatted_payload"]["chat_id"] == "55"

        bad_req = urllib.request.Request(
            f"http://127.0.0.1:{port}/webhooks/web",
            data=b'{"user_id":"u1","text":"hi"}',
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with pytest.raises(urllib.error.HTTPError) as ctx:
            urllib.request.urlopen(bad_req)
        assert ctx.value.code == 401
        ctx.value.close()

        unknown_req = urllib.request.Request(
            f"http://127.0.0.1:{port}/webhooks/fax",
            data=b"{}",
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with pytest.raises(urllib.error.HTTPError) as ctx2:
            urllib.request.urlopen(unknown_req)
        assert ctx2.value.code == 404
        ctx2.value.close()
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)
