"""Built-in channel adapters."""

from .base import ChannelAdapter, compute_hmac_sha256, split_text, verify_hmac_sha256
from .rcs import RCSAdapter
from .telegram import TelegramAdapter
from .web import WebAdapter

__all__ = [
    "ChannelAdapter",
    "WebAdapter",
    "TelegramAdapter",
    "RCSAdapter",
    "compute_hmac_sha256",
    "verify_hmac_sha256",
    "split_text",
]
