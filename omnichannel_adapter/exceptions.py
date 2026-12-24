"""Custom exceptions for omnichannel_adapter."""

from __future__ import annotations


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

    def __init__(
        self,
        message: str,
        *,
        status_code: int | None = None,
        retryable: bool | None = None,
        attempts: int = 1,
    ) -> None:
        super().__init__(message)
        self.status_code = status_code
        self.attempts = attempts
        if retryable is None:
            self.retryable = status_code is None or status_code == 429 or status_code >= 500
        else:
            self.retryable = retryable


class DeadLetterNotFoundError(OmnichannelError):
    """Raised when a requested DLQ entry does not exist."""
