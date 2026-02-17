class RTROSError(Exception):
    """Base exception for RT-ROS."""


class InvalidTransition(RTROSError):
    """Raised when a state transition is not allowed."""

    def __init__(self, entity_type: str, entity_id: str, current_state, target_state):
        self.entity_type = entity_type
        self.entity_id = entity_id
        self.current_state = current_state
        self.target_state = target_state
        super().__init__(
            f"{entity_type}({entity_id}): cannot transition "
            f"from {current_state.value} to {target_state.value}"
        )


class InvariantViolation(RTROSError):
    """Raised when an entity invariant is violated after mutation."""

    def __init__(self, message: str):
        super().__init__(message)


class EntityNotFound(RTROSError):
    """Raised when an entity lookup fails."""

    def __init__(self, entity_type: str, entity_id: str):
        self.entity_type = entity_type
        self.entity_id = entity_id
        super().__init__(f"{entity_type}({entity_id}) not found")


class DuplicateEntity(RTROSError):
    """Raised when adding an entity with an ID that already exists."""

    def __init__(self, entity_type: str, entity_id: str):
        self.entity_type = entity_type
        self.entity_id = entity_id
        super().__init__(f"{entity_type}({entity_id}) already exists")


class InsufficientStock(RTROSError):
    """Raised when inventory cannot satisfy an order item."""

    def __init__(
        self,
        item_id: str,
        item_name: str,
        requested: int,
        available: int,
        alternatives=None,
    ):
        self.item_id = item_id
        self.item_name = item_name
        self.requested = requested
        self.available = available
        self.alternatives = alternatives or []
        alt_str = ""
        if self.alternatives:
            names = [a["name"] for a in self.alternatives]
            alt_str = f" Alternatives: {', '.join(names)}"
        super().__init__(
            f"Insufficient stock for '{item_name}' ({item_id}): "
            f"requested {requested}, available {available}.{alt_str}"
        )


class HandlerError(RTROSError):
    """Raised when an event handler fails."""

    def __init__(self, event_type: str, handler_name: str, cause: Exception):
        self.event_type = event_type
        self.handler_name = handler_name
        self.cause = cause
        super().__init__(
            f"Handler '{handler_name}' failed for event '{event_type}': {cause}"
        )
