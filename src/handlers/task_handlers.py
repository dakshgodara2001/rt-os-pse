from __future__ import annotations

from src.core.event_bus import Event, EventBus
from src.core.state_store import StateStore
from src.entities.task import Task, TaskState
from src.entities.staff import Staff, StaffState


def register_task_handlers(bus: EventBus, store: StateStore) -> None:
    def on_task_assign(event: Event) -> None:
        task_id = event.payload["task_id"]
        staff_id = event.payload["staff_id"]
        task: Task = store.get("task", task_id)
        staff: Staff = store.get("staff", staff_id)
        task.assign(staff_id)
        staff.assigned_tasks.append(task_id)
        if staff.state == StaffState.AVAILABLE:
            staff.transition(StaffState.BUSY)

    def on_task_start(event: Event) -> None:
        task_id = event.payload["task_id"]
        task: Task = store.get("task", task_id)
        task.transition(TaskState.IN_PROGRESS)

    def on_task_complete(event: Event) -> None:
        task_id = event.payload["task_id"]
        task: Task = store.get("task", task_id)
        task.transition(TaskState.COMPLETED)
        # Free staff if no more tasks
        if task.assigned_to:
            staff: Staff = store.get("staff", task.assigned_to)
            if task_id in staff.assigned_tasks:
                staff.assigned_tasks.remove(task_id)
            if not staff.assigned_tasks and staff.state == StaffState.BUSY:
                staff.transition(StaffState.AVAILABLE)

    def on_task_cancel(event: Event) -> None:
        task_id = event.payload["task_id"]
        task: Task = store.get("task", task_id)
        task.transition(TaskState.CANCELLED)
        if task.assigned_to:
            staff: Staff = store.get("staff", task.assigned_to)
            if task_id in staff.assigned_tasks:
                staff.assigned_tasks.remove(task_id)
            if not staff.assigned_tasks and staff.state == StaffState.BUSY:
                staff.transition(StaffState.AVAILABLE)

    bus.subscribe("task_assign", on_task_assign)
    bus.subscribe("task_start", on_task_start)
    bus.subscribe("task_complete", on_task_complete)
    bus.subscribe("task_cancel", on_task_cancel)
