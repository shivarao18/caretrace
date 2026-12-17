"""Domain errors. Denial bodies stay empty of clinical content."""

from __future__ import annotations


class BrokerDenied(Exception):
    def __init__(self, reason: str):
        super().__init__(reason)
        self.reason = reason
        self.status_code = 403
        self.body: dict = {}


class ResourceNotFound(Exception):
    def __init__(self, reason: str = "not_found"):
        super().__init__(reason)
        self.reason = reason
        self.status_code = 404
        self.body: dict = {}


class StaleRevision(Exception):
    def __init__(self, expected: int, actual: int):
        super().__init__(f"stale revision: expected {expected} actual {actual}")
        self.expected = expected
        self.actual = actual
        self.status_code = 409


class CitationError(Exception):
    pass


class TransientLLMError(Exception):
    pass
