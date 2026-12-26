"""Desktop driver port. Adapters translate allowlisted actions to an environment."""

from __future__ import annotations

import threading
from abc import ABC, abstractmethod

from ..domain import Action, ActionResult, AppError, DriverCapabilities, Observation


class DriverError(AppError):
    """Typed driver failure."""


class DesktopDriver(ABC):
    @abstractmethod
    def capabilities(self) -> DriverCapabilities:
        raise NotImplementedError

    @abstractmethod
    def observe(self, goal: str | None = None) -> Observation:
        raise NotImplementedError

    @abstractmethod
    def execute(self, action: Action, cancel_event: threading.Event) -> ActionResult:
        raise NotImplementedError
