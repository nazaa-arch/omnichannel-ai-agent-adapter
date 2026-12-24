"""Built-in channel adapters."""

from .base import ChannelAdapter, compute_hmac_sha256, split_text, verify_hmac_sha256
from .rcs import RCSAdapter
from .slack import GenericWebhookAdapter, SlackWebhookAdapter, compute_slack_signature
from .telegram import TelegramAdapter
from .web import WebAdapter
from .whatsapp import WhatsAppAdapter

__all__ = [
    "ChannelAdapter",
    "WebAdapter",
    "WhatsAppAdapter",
    "TelegramAdapter",
    "SlackWebhookAdapter",
    "GenericWebhookAdapter",
    "RCSAdapter",
    "compute_hmac_sha256",
    "compute_slack_signature",
    "verify_hmac_sha256",
    "split_text",
]
