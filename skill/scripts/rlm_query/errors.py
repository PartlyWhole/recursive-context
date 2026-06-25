class RlmError(Exception):
    """Base error for rlm_query."""

class ClaudeNotFound(RlmError):
    """The `claude` CLI is not on PATH."""

class AuthError(RlmError):
    """Model call failed for an auth/credential reason."""

class BadModelOutput(RlmError):
    """The model returned output that could not be parsed/validated."""

class MapFailed(RlmError):
    """A map call failed after retries."""
