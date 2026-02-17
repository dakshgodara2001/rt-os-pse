from __future__ import annotations

import copy
from typing import Any

from .exceptions import EntityNotFound, DuplicateEntity


class StateStore:
    """In-memory entity store with consistency guarantees."""

    def __init__(self) -> None:
        # {entity_type: {entity_id: entity_instance}}
        self._data: dict[str, dict[str, Any]] = {}

    def add(self, entity_type: str, entity_id: str, entity: Any) -> None:
        bucket = self._data.setdefault(entity_type, {})
        if entity_id in bucket:
            raise DuplicateEntity(entity_type, entity_id)
        bucket[entity_id] = entity

    def get(self, entity_type: str, entity_id: str) -> Any:
        try:
            return self._data[entity_type][entity_id]
        except KeyError:
            raise EntityNotFound(entity_type, entity_id)

    def get_all(self, entity_type: str) -> dict[str, Any]:
        return dict(self._data.get(entity_type, {}))

    def remove(self, entity_type: str, entity_id: str) -> Any:
        try:
            return self._data[entity_type].pop(entity_id)
        except KeyError:
            raise EntityNotFound(entity_type, entity_id)

    def exists(self, entity_type: str, entity_id: str) -> bool:
        return entity_id in self._data.get(entity_type, {})

    def snapshot(self) -> dict[str, dict[str, Any]]:
        """Deep-copy the entire store for rollback support."""
        return copy.deepcopy(self._data)

    def restore(self, snapshot: dict[str, dict[str, Any]]) -> None:
        """Restore store from a snapshot."""
        self._data = snapshot
