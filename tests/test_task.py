import pytest
from src.entities.task import Task, TaskState
from src.core.exceptions import InvalidTransition, InvariantViolation


class TestTaskStateMachine:
    def test_initial_state(self):
        t = Task("t1", "attend_table", "Attend table 1")
        assert t.state == TaskState.PENDING

    def test_assign(self):
        t = Task("t1", "attend_table", "Attend table 1")
        t.assign("s1")
        assert t.state == TaskState.ASSIGNED
        assert t.assigned_to == "s1"

    def test_assigned_to_in_progress(self):
        t = Task("t1", "attend_table", "Attend table 1")
        t.assign("s1")
        t.transition(TaskState.IN_PROGRESS)
        assert t.state == TaskState.IN_PROGRESS

    def test_complete(self):
        t = Task("t1", "attend_table", "Attend table 1")
        t.assign("s1")
        t.transition(TaskState.IN_PROGRESS)
        t.transition(TaskState.COMPLETED)
        assert t.state == TaskState.COMPLETED

    def test_cancel_from_pending(self):
        t = Task("t1", "attend_table", "Attend table 1")
        t.transition(TaskState.CANCELLED)
        assert t.state == TaskState.CANCELLED

    def test_cancel_from_assigned(self):
        t = Task("t1", "attend_table", "Attend table 1")
        t.assign("s1")
        t.transition(TaskState.CANCELLED)
        assert t.state == TaskState.CANCELLED

    def test_cancel_from_in_progress(self):
        t = Task("t1", "attend_table", "Attend table 1")
        t.assign("s1")
        t.transition(TaskState.IN_PROGRESS)
        t.transition(TaskState.CANCELLED)
        assert t.state == TaskState.CANCELLED

    # Invalid transitions
    def test_completed_to_anything_invalid(self):
        t = Task("t1", "attend_table", "Attend table 1")
        t.assign("s1")
        t.transition(TaskState.IN_PROGRESS)
        t.transition(TaskState.COMPLETED)
        with pytest.raises(InvalidTransition):
            t.transition(TaskState.PENDING)

    def test_cancelled_to_anything_invalid(self):
        t = Task("t1", "attend_table", "Attend table 1")
        t.transition(TaskState.CANCELLED)
        with pytest.raises(InvalidTransition):
            t.transition(TaskState.PENDING)

    def test_pending_to_in_progress_invalid(self):
        t = Task("t1", "attend_table", "Attend table 1")
        with pytest.raises(InvalidTransition):
            t.transition(TaskState.IN_PROGRESS)

    # Invariant violations
    def test_empty_task_type_invalid(self):
        with pytest.raises(InvariantViolation):
            Task("t1", "", "some description")

    def test_empty_description_invalid(self):
        with pytest.raises(InvariantViolation):
            Task("t1", "attend_table", "")

    def test_assigned_without_staff_invalid(self):
        t = Task("t1", "attend_table", "Attend table 1")
        with pytest.raises(InvariantViolation):
            t.transition(TaskState.ASSIGNED)
