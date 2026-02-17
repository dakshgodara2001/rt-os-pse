import pytest
from src.entities.staff import Staff, StaffState
from src.core.exceptions import InvalidTransition, InvariantViolation


class TestStaffStateMachine:
    def test_initial_state(self):
        s = Staff("s1", "Alice", "server")
        assert s.state == StaffState.OFF_DUTY

    def test_clock_in(self):
        s = Staff("s1", "Alice", "server")
        s.transition(StaffState.AVAILABLE)
        assert s.state == StaffState.AVAILABLE

    def test_available_to_busy(self):
        s = Staff("s1", "Alice", "server")
        s.transition(StaffState.AVAILABLE)
        s.transition(StaffState.BUSY)
        assert s.state == StaffState.BUSY

    def test_busy_to_available(self):
        s = Staff("s1", "Alice", "server")
        s.transition(StaffState.AVAILABLE)
        s.transition(StaffState.BUSY)
        s.transition(StaffState.AVAILABLE)
        assert s.state == StaffState.AVAILABLE

    def test_available_to_break(self):
        s = Staff("s1", "Alice", "server")
        s.transition(StaffState.AVAILABLE)
        s.transition(StaffState.ON_BREAK)
        assert s.state == StaffState.ON_BREAK

    def test_break_to_available(self):
        s = Staff("s1", "Alice", "server")
        s.transition(StaffState.AVAILABLE)
        s.transition(StaffState.ON_BREAK)
        s.transition(StaffState.AVAILABLE)
        assert s.state == StaffState.AVAILABLE

    def test_busy_to_break(self):
        s = Staff("s1", "Alice", "server")
        s.transition(StaffState.AVAILABLE)
        s.transition(StaffState.BUSY)
        s.transition(StaffState.ON_BREAK)
        assert s.state == StaffState.ON_BREAK

    def test_clock_out(self):
        s = Staff("s1", "Alice", "server")
        s.transition(StaffState.AVAILABLE)
        s.transition(StaffState.OFF_DUTY)
        assert s.state == StaffState.OFF_DUTY

    # Invalid transitions
    def test_off_duty_to_busy_invalid(self):
        s = Staff("s1", "Alice", "server")
        with pytest.raises(InvalidTransition):
            s.transition(StaffState.BUSY)

    def test_break_to_off_duty_invalid(self):
        s = Staff("s1", "Alice", "server")
        s.transition(StaffState.AVAILABLE)
        s.transition(StaffState.ON_BREAK)
        with pytest.raises(InvalidTransition):
            s.transition(StaffState.OFF_DUTY)

    # Invariant violations
    def test_empty_name_invalid(self):
        with pytest.raises(InvariantViolation):
            Staff("s1", "", "server")

    def test_empty_role_invalid(self):
        with pytest.raises(InvariantViolation):
            Staff("s1", "Alice", "")

    def test_off_duty_with_tasks_invalid(self):
        s = Staff("s1", "Alice", "server")
        s.transition(StaffState.AVAILABLE)
        s.assigned_tasks.append("task-1")
        s.transition(StaffState.BUSY)
        # Clear tasks before going off duty
        s.transition(StaffState.AVAILABLE)
        with pytest.raises(InvariantViolation):
            s.transition(StaffState.OFF_DUTY)
