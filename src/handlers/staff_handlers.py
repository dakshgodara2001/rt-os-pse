from __future__ import annotations

from src.core.event_bus import Event, EventBus
from src.core.state_store import StateStore
from src.entities.staff import Staff, StaffState


def register_staff_handlers(bus: EventBus, store: StateStore) -> None:
    def on_staff_clock_in(event: Event) -> None:
        staff_id = event.payload["staff_id"]
        staff: Staff = store.get("staff", staff_id)
        staff.transition(StaffState.AVAILABLE)

    def on_staff_clock_out(event: Event) -> None:
        staff_id = event.payload["staff_id"]
        staff: Staff = store.get("staff", staff_id)
        staff.assigned_tasks.clear()
        staff.transition(StaffState.OFF_DUTY)

    def on_staff_busy(event: Event) -> None:
        staff_id = event.payload["staff_id"]
        staff: Staff = store.get("staff", staff_id)
        staff.transition(StaffState.BUSY)

    def on_staff_free(event: Event) -> None:
        staff_id = event.payload["staff_id"]
        staff: Staff = store.get("staff", staff_id)
        staff.transition(StaffState.AVAILABLE)

    def on_staff_break(event: Event) -> None:
        staff_id = event.payload["staff_id"]
        staff: Staff = store.get("staff", staff_id)
        staff.transition(StaffState.ON_BREAK)

    bus.subscribe("staff_clock_in", on_staff_clock_in)
    bus.subscribe("staff_clock_out", on_staff_clock_out)
    bus.subscribe("staff_busy", on_staff_busy)
    bus.subscribe("staff_free", on_staff_free)
    bus.subscribe("staff_break", on_staff_break)
