"""What every model provider must offer, and the errors the rest of the app handles."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Protocol


@dataclass
class Request:
    task: str  # links, notes, repair, assignment, ask
    system: str
    prompt: str
    schema: dict[str, Any]
    pdf: bytes = b""
    facts: dict[str, Any] = field(default_factory=dict)  # used by the test model only


class Provider(Protocol):
    name: str
    model: str
    rpm: int
    rpd: int
    reads_pdf: bool

    def generate(self, r: Request) -> str: ...


class Busy(RuntimeError):
    """Try again shortly. `wait` is the delay the server asked for, if any."""

    def __init__(self, msg: str, wait: float = 0.0):
        super().__init__(msg)
        self.wait = wait


class DayLimit(RuntimeError):
    """The provider's free daily limit is used up."""


class QuotaUsedUp(RuntimeError):
    """Every provider is out of free calls today. Work continues on the next run."""


class BadOutput(RuntimeError):
    """The model did not return the required JSON, even after one correction."""
