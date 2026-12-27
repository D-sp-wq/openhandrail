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

    def observe_after(self, action: Action, goal: str, cancel_event: threading.Event) -> Observation:
        """Read the outcome without implying that a visible change proves success."""
        return self.observe(goal)

    def target_context(self, action: Action) -> str:
        """Additional locally observed target metadata for policy evaluation."""
        return ""

    def bind_plan(self, observation: Observation) -> None:
        """Drivers with frame-local element IDs pin them for this plan segment."""
