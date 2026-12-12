"""Domain exception hierarchy.

Every failure mode the assessment asks about has its own type so that the graph
can degrade *selectively* (e.g. a vector DB outage switches to the local index,
an MCP outage drops only the enterprise-data branch) instead of failing the turn.
"""
from __future__ import annotations


class AssistantError(Exception):
    code = "assistant_error"
    status_code = 500
    user_message = "Something went wrong while processing your request."


class InvalidRequestError(AssistantError):
    code = "invalid_request"
    status_code = 400
    user_message = "The request was invalid."


class AuthenticationError(AssistantError):
    code = "unauthenticated"
    status_code = 401
    user_message = "Authentication required."


class AuthorizationError(AssistantError):
    code = "forbidden"
    status_code = 403
    user_message = "You are not permitted to perform this action."


class RateLimitError(AssistantError):
    code = "rate_limited"
    status_code = 429
    user_message = "Too many requests. Please wait a moment and try again."

    def __init__(self, retry_after: float):
        super().__init__(f"rate limited, retry after {retry_after:.1f}s")
        self.retry_after = retry_after


class StoreUnavailableError(AssistantError):
    """Session / rate-limit store unreachable: requests are refused (fail-closed), not waved through."""
    code = "security_store_unavailable"
    status_code = 503
    user_message = "Security services are temporarily unavailable. Please try again shortly."


class SecurityViolation(AssistantError):
    code = "security_violation"
    status_code = 400
    user_message = "The request was blocked by security policy."


class LLMError(AssistantError):
    code = "llm_unavailable"
    status_code = 503
    user_message = "The language model is temporarily unavailable."


class VectorStoreError(AssistantError):
    code = "vector_store_unavailable"
    status_code = 503


class MCPError(AssistantError):
    code = "mcp_unavailable"
    status_code = 503


class ToolTimeoutError(AssistantError):
    code = "tool_timeout"
    status_code = 504


class ToolValidationError(AssistantError):
    code = "tool_validation"
    status_code = 400
