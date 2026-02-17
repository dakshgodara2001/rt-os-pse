from __future__ import annotations

import copy
import time
from dataclasses import dataclass, field
from typing import Any, Callable

from .exceptions import HandlerError


@dataclass(frozen=True)
class Event:
    event_type: str
    payload: dict[str, Any] = field(default_factory=dict)
    timestamp: float = field(default_factory=time.time)


class EventBus:
    """Synchronous pub/sub event bus with ordered processing and rollback."""

    def __init__(self) -> None:
        self._handlers: dict[str, list[Callable]] = {}
        self.event_log: list[Event] = []
        self._store = None  # set by engine to enable rollback

    def attach_store(self, store) -> None:
        self._store = store

    def subscribe(self, event_type: str, handler: Callable) -> None:
        self._handlers.setdefault(event_type, []).append(handler)

    def unsubscribe(self, event_type: str, handler: Callable) -> None:
        if event_type in self._handlers:
            self._handlers[event_type].remove(handler)

    def publish(self, event: Event) -> None:
        """Process event through all registered handlers.

        If any handler fails, roll back state store to pre-event snapshot
        and re-raise as HandlerError.
        """
        snapshot = None
        if self._store is not None:
            snapshot = self._store.snapshot()

        handlers = self._handlers.get(event.event_type, [])
        try:
            for handler in handlers:
                handler(event)
        except Exception as exc:
            # Roll back on failure
            if snapshot is not None and self._store is not None:
                self._store.restore(snapshot)
            if isinstance(exc, HandlerError):
                raise
            raise HandlerError(
                event.event_type,
                getattr(handler, "__name__", str(handler)),
                exc,
            ) from exc

        self.event_log.append(event)
