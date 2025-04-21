class DecisionOpsError(Exception):
    """Base error for domain and application failures."""


class ModelRegistryError(DecisionOpsError):
    """Raised when a requested optimization model is missing or invalid."""


class JobNotFoundError(DecisionOpsError):
    """Raised when a job or run cannot be located."""


class DispatchError(DecisionOpsError):
    """Raised when asynchronous job dispatch fails after persistence."""


class AuthenticationError(DecisionOpsError):
    """Raised when credentials are missing or invalid."""


class AuthorizationError(DecisionOpsError):
    """Raised when an authenticated principal lacks permission."""


class InvalidRequestError(DecisionOpsError):
    """Raised when a request is syntactically valid but semantically invalid."""


class ConflictError(DecisionOpsError):
    """Raised when a request conflicts with existing persistent state."""
