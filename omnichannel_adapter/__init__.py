"""Omnichannel AI Agent Channel Adapter package (WhatsApp / Telegram / Slack / Webhook / Web / RCS)."""

from .adapters import (
    ChannelAdapter,
    GenericWebhookAdapter,
    RCSAdapter,
    SlackWebhookAdapter,
    TelegramAdapter,
    WebAdapter,
    WhatsAppAdapter,
    compute_hmac_sha256,
    compute_slack_signature,
    verify_hmac_sha256,
)
from .agent import AgentHandler, RuleBasedDemoAgent
from .exceptions import (
    DeadLetterNotFoundError,
    DeliveryError,
    OmnichannelError,
    PayloadParseError,
    SignatureVerificationError,
    UnsupportedChannelError,
)
from .ledger import (
    DeadLetterEntry,
    DeliveryLedger,
    InMemoryDeliveryLedger,
    RetryPolicy,
    SQLiteDeliveryLedger,
)
from .models import (
    ChannelCapabilities,
    ChannelType,
    DeliveryResult,
    DispatchReport,
    InboundMessage,
    MediaAttachment,
    OutboundMessage,
    QuickReply,
    RoutingPolicy,
)
from .router import OmnichannelRouter, RoutingResult
from .session import SessionStore, SessionTurn

__version__ = "1.0.0"

__all__ = [
    "__version__",
    "AgentHandler",
    "ChannelAdapter",
    "ChannelCapabilities",
    "ChannelType",
    "DeadLetterEntry",
    "DeadLetterNotFoundError",
    "DeliveryError",
    "DeliveryLedger",
    "DeliveryResult",
    "DispatchReport",
    "GenericWebhookAdapter",
    "InMemoryDeliveryLedger",
    "InboundMessage",
    "MediaAttachment",
    "OmnichannelError",
    "OmnichannelRouter",
    "OutboundMessage",
    "PayloadParseError",
    "QuickReply",
    "RCSAdapter",
    "RetryPolicy",
    "RoutingPolicy",
    "RoutingResult",
    "RuleBasedDemoAgent",
    "SQLiteDeliveryLedger",
    "SessionStore",
    "SessionTurn",
    "SignatureVerificationError",
    "SlackWebhookAdapter",
    "TelegramAdapter",
    "UnsupportedChannelError",
    "WebAdapter",
    "WhatsAppAdapter",
    "compute_hmac_sha256",
    "compute_slack_signature",
    "verify_hmac_sha256",
]
