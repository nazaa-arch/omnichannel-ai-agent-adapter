"""Custom exceptions for omnichannel_adapter."""


class OmnichannelError(Exception):
    """Base exception for omnichannel adapter errors."""


class UnsupportedChannelError(OmnichannelError):
    """Raised when an unknown or unregistered channel is requested."""


class SignatureVerificationError(OmnichannelError):
    """Raised when inbound webhook signature or secret verification fails."""


class PayloadParseError(OmnichannelError):
    """Raised when an inbound channel payload cannot be normalized."""


class DeliveryError(OmnichannelError):
    """Raised when outbound delivery fails."""
