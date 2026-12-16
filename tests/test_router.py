"""Unit tests for OmnichannelRouter, cross-channel sessions, and failover."""

import json
import unittest

from omnichannel_adapter import (
    DeliveryError,
    OmnichannelRouter,
    PayloadParseError,
    RCSAdapter,
    SignatureVerificationError,
    TelegramAdapter,
    UnsupportedChannelError,
    WebAdapter,
)
from omnichannel_adapter.adapters import compute_hmac_sha256
from omnichannel_adapter.models import ChannelType, OutboundMessage


class TestOmnichannelRouter(unittest.TestCase):
    def test_end_to_end_across_all_three_channels(self) -> None:
        router = OmnichannelRouter()

        web_res = router.handle_webhook(
            "web",
            headers={},
            raw_body={"user_id": "u1", "text": "Halo"},
        )
        self.assertEqual(web_res.inbound.channel, ChannelType.WEB)
        self.assertEqual(web_res.delivery.status, "dry_run")

        tg_res = router.handle_webhook(
            "telegram",
            headers={},
            raw_body={
                "update_id": 1,
                "message": {"message_id": 2, "from": {"id": 99}, "chat": {"id": 99}, "text": "cek order"},
            },
        )
        self.assertEqual(tg_res.inbound.channel, ChannelType.TELEGRAM)
        self.assertIn("inline_keyboard", tg_res.delivery.formatted_payload["reply_markup"])

        rcs_res = router.handle_webhook(
            "rcs",
            headers={},
            raw_body={"senderPhoneNumber": "+628111111", "text": "human"},
        )
        self.assertEqual(rcs_res.inbound.channel, ChannelType.RCS)
        self.assertIn("suggestions", rcs_res.delivery.formatted_payload["contentMessage"])

    def test_cross_channel_identity_linking_and_failover(self) -> None:
        router = OmnichannelRouter()
        router.sessions.link_identity("cust_42", ChannelType.WEB, "web_u42", "conv_web_42")
        router.sessions.link_identity("cust_42", ChannelType.TELEGRAM, "777001", "777001")

        res1 = router.handle_webhook(
            "web",
            headers={},
            raw_body={"user_id": "web_u42", "conversation_id": "conv_web_42", "text": "Halo"},
        )
        res2 = router.handle_webhook(
            "telegram",
            headers={},
            raw_body={
                "update_id": 5,
                "message": {"message_id": 8, "from": {"id": 777001}, "chat": {"id": 777001}, "text": "cek order"},
            },
        )
        self.assertEqual(res1.canonical_user_id, "cust_42")
        self.assertEqual(res2.canonical_user_id, "cust_42")
        history = router.sessions.get_history("cust_42")
        self.assertEqual(len(history), 4)

        # RCS is not linked for cust_42, so failover should automatically select Telegram next.
        failover = router.failover_send(
            "cust_42",
            "Notifikasi pesanan terkirim.",
            preferred_order=[ChannelType.RCS, ChannelType.TELEGRAM, ChannelType.WEB],
            dry_run=True,
        )
        self.assertEqual(failover.channel, ChannelType.TELEGRAM)
        self.assertEqual(failover.conversation_id, "777001")

    def test_failover_falls_back_when_primary_adapter_raises_delivery_error(self) -> None:
        class FailingRCSAdapter(RCSAdapter):
            def send(self, message: OutboundMessage, dry_run: bool = True, timeout_seconds: float = 10.0):
                raise DeliveryError("RCS gateway unavailable")

        router = OmnichannelRouter(adapters=[FailingRCSAdapter(), TelegramAdapter(), WebAdapter()])
        router.sessions.link_identity("cust_99", ChannelType.RCS, "+628999", "+628999")
        router.sessions.link_identity("cust_99", ChannelType.WEB, "u99", "conv_99")

        result = router.failover_send(
            "cust_99",
            "Fallback notice",
            preferred_order=[ChannelType.RCS, ChannelType.WEB],
            dry_run=True,
        )
        self.assertEqual(result.channel, ChannelType.WEB)

    def test_error_paths(self) -> None:
        secret = "top-secret"
        router = OmnichannelRouter(adapters=[WebAdapter(webhook_secret=secret)])
        body = json.dumps({"user_id": "u1", "text": "hi"}).encode("utf-8")

        with self.assertRaises(SignatureVerificationError):
            router.handle_webhook("web", headers={"X-Web-Signature": "sha256=invalid"}, raw_body=body)

        valid_sig = "sha256=" + compute_hmac_sha256(secret, body)
        res = router.handle_webhook("web", headers={"X-Web-Signature": valid_sig}, raw_body=body)
        self.assertTrue(res.delivery.ok)

        with self.assertRaises(UnsupportedChannelError):
            router.handle_webhook("whatsapp", headers={}, raw_body=body)

        with self.assertRaises(PayloadParseError):
            router.handle_webhook("web", headers={"X-Web-Signature": "sha256=" + compute_hmac_sha256(secret, b"not-json")}, raw_body=b"not-json")


if __name__ == "__main__":
    unittest.main()
