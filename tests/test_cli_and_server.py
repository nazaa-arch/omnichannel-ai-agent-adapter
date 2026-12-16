"""Unit tests for the CLI and zero-dependency HTTP webhook server."""

from contextlib import redirect_stdout
import io
import json
import threading
import unittest
import urllib.error
import urllib.request

from omnichannel_adapter import OmnichannelRouter, WebAdapter
from omnichannel_adapter.cli import main as cli_main
from omnichannel_adapter.server import create_server


class TestCLI(unittest.TestCase):
    def test_cli_simulate_and_capabilities(self) -> None:
        buf = io.StringIO()
        with redirect_stdout(buf):
            code = cli_main(["simulate", "--channel", "rcs", "--text", "Halo"])
        self.assertEqual(code, 0)
        data = json.loads(buf.getvalue())
        self.assertEqual(data["inbound"]["channel"], "rcs")
        self.assertEqual(data["delivery"]["status"], "dry_run")

        buf2 = io.StringIO()
        with redirect_stdout(buf2):
            code2 = cli_main(["capabilities", "--channel", "telegram"])
        self.assertEqual(code2, 0)
        caps = json.loads(buf2.getvalue())
        self.assertEqual(caps["telegram"]["max_text_length"], 4096)

    def test_cli_normalize(self) -> None:
        buf = io.StringIO()
        raw = json.dumps({"user_id": "u_cli", "text": "cek order"})
        with redirect_stdout(buf):
            code = cli_main(["normalize", "--channel", "web", "--payload", raw])
        self.assertEqual(code, 0)
        normalized = json.loads(buf.getvalue())
        self.assertEqual(normalized["user_id"], "u_cli")


class TestHTTPServer(unittest.TestCase):
    def setUp(self) -> None:
        router = OmnichannelRouter(adapters=[WebAdapter(webhook_secret="sec")])
        from omnichannel_adapter import RCSAdapter, TelegramAdapter

        router.register_adapter(TelegramAdapter())
        router.register_adapter(RCSAdapter())
        self.server = create_server(host="127.0.0.1", port=0, router=router, dry_run=True)
        self.port = self.server.server_address[1]
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()

    def tearDown(self) -> None:
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=2)

    def test_health_webhook_and_error_codes(self) -> None:
        with urllib.request.urlopen(f"http://127.0.0.1:{self.port}/health") as resp:
            self.assertEqual(resp.status, 200)
            health = json.loads(resp.read().decode("utf-8"))
            self.assertEqual(health["status"], "ok")

        # Valid Telegram webhook
        tg_body = json.dumps(
            {
                "update_id": 1,
                "message": {"message_id": 2, "from": {"id": 55}, "chat": {"id": 55}, "text": "Halo"},
            }
        ).encode("utf-8")
        req = urllib.request.Request(
            f"http://127.0.0.1:{self.port}/webhooks/telegram",
            data=tg_body,
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with urllib.request.urlopen(req) as resp:
            self.assertEqual(resp.status, 200)
            result = json.loads(resp.read().decode("utf-8"))
            self.assertEqual(result["delivery"]["formatted_payload"]["chat_id"], "55")

        # Unauthorized web webhook (missing signature)
        bad_req = urllib.request.Request(
            f"http://127.0.0.1:{self.port}/webhooks/web",
            data=b'{"user_id":"u1","text":"hi"}',
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with self.assertRaises(urllib.error.HTTPError) as ctx:
            urllib.request.urlopen(bad_req)
        self.assertEqual(ctx.exception.code, 401)
        ctx.exception.close()

        # Unknown channel -> 404
        unknown_req = urllib.request.Request(
            f"http://127.0.0.1:{self.port}/webhooks/whatsapp",
            data=b"{}",
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with self.assertRaises(urllib.error.HTTPError) as ctx2:
            urllib.request.urlopen(unknown_req)
        self.assertEqual(ctx2.exception.code, 404)
        ctx2.exception.close()


if __name__ == "__main__":
    unittest.main()
