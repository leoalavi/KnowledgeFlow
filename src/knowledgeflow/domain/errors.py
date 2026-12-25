"""Errors with stable machine-readable codes.

Messages may be returned to clients and logged, so they must never contain document content.
"""

from enum import StrEnum


class FailureCode(StrEnum):
    SOURCE_NOT_FOUND = "SOURCE_NOT_FOUND"
    FILE_TOO_LARGE = "FILE_TOO_LARGE"
    SIZE_MISMATCH = "SIZE_MISMATCH"
    EMPTY_DOCUMENT = "EMPTY_DOCUMENT"
    CONTENT_TYPE_MISMATCH = "CONTENT_TYPE_MISMATCH"
    MALFORMED_DOCUMENT = "MALFORMED_DOCUMENT"
    ENCRYPTED_DOCUMENT = "ENCRYPTED_DOCUMENT"
    UNSUPPORTED_ENCODING = "UNSUPPORTED_ENCODING"
    NO_EXTRACTABLE_TEXT = "NO_EXTRACTABLE_TEXT"
    LIMIT_EXCEEDED = "LIMIT_EXCEEDED"
    PROCESSING_TIMEOUT = "PROCESSING_TIMEOUT"
    PROCESSING_ERROR = "PROCESSING_ERROR"


class DocumentError(Exception):
    """Processing cannot succeed by simply redelivering the message."""

    def __init__(self, code: FailureCode, message: str, *, retryable: bool = False) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.retryable = retryable


class ServiceError(Exception):
    """Base for errors that the API maps to an HTTP problem response."""

    status = 500
    code = "INTERNAL_ERROR"

    def __init__(self, message: str) -> None:
        super().__init__(message)
        self.message = message


class JobNotFoundError(ServiceError):
    status = 404
    code = "JOB_NOT_FOUND"


class PermissionDeniedError(ServiceError):
    status = 403
    code = "INSUFFICIENT_SCOPE"


class RateLimitedError(ServiceError):
    status = 429
    code = "RATE_LIMITED"

    def __init__(self, message: str, *, retry_after: int) -> None:
        super().__init__(message)
        self.retry_after = retry_after


class ConflictError(ServiceError):
    status = 409
    code = "INVALID_JOB_STATE"


class IdempotencyConflictError(ServiceError):
    status = 409
    code = "IDEMPOTENCY_KEY_REUSED"


class InvalidRequestError(ServiceError):
    status = 422
    code = "INVALID_REQUEST"


class AuthenticationError(ServiceError):
    status = 401
    code = "UNAUTHENTICATED"
