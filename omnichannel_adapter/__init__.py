"""Omnichannel AI Agent Channel Adapter package (Web / Telegram / RCS)."""

from .adapters import ChannelAdapter, RCSAdapter, TelegramAdapter, WebAdapter
from .agent import AgentHandler, RuleBasedDemoAgent
from .exceptions import (
    DeliveryError,
    OmnichannelError,
    PayloadParseError,
    SignatureVerificationError,
    UnsupportedChannelError,
)
from .models import (
    ChannelCapabilities,
    ChannelType,
    DeliveryResult,
    InboundMessage,
    MediaAttachment,
    OutboundMessage,
    QuickReply,
)
from .router import OmnichannelRouter, RoutingResult
from .session import SessionStore, SessionTurn

__all__ = [
    "AgentHandler",
    "ChannelAdapter",
    "ChannelCapabilities",
    "ChannelType",
    "DeliveryError",
    "DeliveryResult",
    "InboundMessage",
    "MediaAttachment",
    "OmnichannelError",
    "OmnichannelRouter",
    "OutboundMessage",
    "PayloadParseError",
    "QuickReply",
    "RCSAdapter",
    "RoutingResult",
    "RuleBasedDemoAgent",
    "SessionStore",
    "SessionTurn",
    "SignatureVerificationError",
    "TelegramAdapter",
    "UnsupportedChannelError",
    "WebAdapter",
]
