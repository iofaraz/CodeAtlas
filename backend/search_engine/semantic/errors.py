"""Errors shared by semantic retrieval and its artifact provider."""


class SemanticUnavailableError(RuntimeError):
    """Semantic artifacts are missing, corrupt, or unavailable for a snapshot."""
