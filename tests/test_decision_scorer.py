"""Tests for staff candidate scoring."""

import pytest
from src.entities.staff import Staff, StaffState
from src.entities.task import Task
from src.entities.table import Table
from src.decision.scorer import (
    score_candidate,
    BASE_SCORE,
    WEIGHT_LOAD,
    WEIGHT_ROLE_MATCH,
    WEIGHT_ZONE_MATCH,
    WEIGHT_AVAILABLE,
    OVERLOAD_PENALTY,
    SOFT_LOAD_CAP,
)


NOW = 1000000.0


def _available_server(staff_id="s1", name="Alice", zone=None):
    s = Staff(staff_id, name, "server", zone=zone)
    s.transition(StaffState.AVAILABLE)
    return s


def _busy_server(staff_id="s1", name="Alice", zone=None, tasks=None):
    s = Staff(staff_id, name, "server", zone=zone)
    s.transition(StaffState.AVAILABLE)
    if tasks:
        s.assigned_tasks = list(tasks)
    s.transition(StaffState.BUSY)
    return s


class TestBaseScoring:
    def test_available_server_no_tasks(self):
        staff = _available_server()
        task = Task("t1", "serve_order", "Serve", created_at=NOW)
        result = score_candidate(staff, task)
        expected = BASE_SCORE + WEIGHT_ROLE_MATCH + WEIGHT_AVAILABLE
        assert result.score == pytest.approx(expected)
        assert result.staff_id == "s1"

    def test_score_has_reasoning(self):
        staff = _available_server()
        task = Task("t1", "serve_order", "Serve", created_at=NOW)
        result = score_candidate(staff, task)
        assert "role_match" in result.reasoning.factors
        assert "load" in result.reasoning.factors
        assert "availability" in result.reasoning.factors
        assert result.reasoning.summary  # not empty


class TestLoadPenalty:
    def test_one_task_penalty(self):
        staff = _busy_server(tasks=["existing1"])
        task = Task("t1", "serve_order", "Serve", created_at=NOW)
        result = score_candidate(staff, task)
        assert result.reasoning.factors["load"] == pytest.approx(WEIGHT_LOAD * 1)

    def test_three_tasks_at_soft_cap(self):
        staff = _busy_server(tasks=["a", "b", "c"])
        task = Task("t1", "serve_order", "Serve", created_at=NOW)
        result = score_candidate(staff, task)
        assert result.reasoning.factors["load"] == pytest.approx(WEIGHT_LOAD * 3)

    def test_overload_above_soft_cap(self):
        staff = _busy_server(tasks=["a", "b", "c", "d"])
        task = Task("t1", "serve_order", "Serve", created_at=NOW)
        result = score_candidate(staff, task)
        expected = WEIGHT_LOAD * 4 + OVERLOAD_PENALTY * 1
        assert result.reasoning.factors["load"] == pytest.approx(expected)

    def test_heavy_overload(self):
        staff = _busy_server(tasks=[f"t{i}" for i in range(6)])
        task = Task("t1", "serve_order", "Serve", created_at=NOW)
        result = score_candidate(staff, task)
        expected = WEIGHT_LOAD * 6 + OVERLOAD_PENALTY * (6 - SOFT_LOAD_CAP)
        assert result.reasoning.factors["load"] == pytest.approx(expected)


class TestRoleMatching:
    def test_matching_role(self):
        staff = _available_server()
        task = Task("t1", "serve_order", "Serve", created_at=NOW)
        result = score_candidate(staff, task)
        assert result.reasoning.factors["role_match"] == pytest.approx(WEIGHT_ROLE_MATCH)

    def test_non_matching_role(self):
        staff = Staff("s1", "Bob", "chef")
        staff.transition(StaffState.AVAILABLE)
        task = Task("t1", "serve_order", "Serve", created_at=NOW)
        result = score_candidate(staff, task)
        assert result.reasoning.factors["role_match"] == pytest.approx(0.0)

    def test_unknown_task_type_no_role_preference(self):
        staff = _available_server()
        task = Task("t1", "custom_task", "Custom", created_at=NOW)
        result = score_candidate(staff, task)
        assert result.reasoning.factors["role_match"] == pytest.approx(0.0)


class TestZoneMatching:
    def test_same_zone(self):
        staff = _available_server(zone="A")
        task = Task("t1", "attend_table", "Attend", created_at=NOW,
                     related_entity_type="table", related_entity_id="tbl")
        table = Table("tbl", capacity=4, zone="A")
        result = score_candidate(staff, task, table=table)
        assert result.reasoning.factors["zone_match"] == pytest.approx(WEIGHT_ZONE_MATCH)

    def test_different_zone(self):
        staff = _available_server(zone="A")
        table = Table("tbl", capacity=4, zone="B")
        task = Task("t1", "attend_table", "Attend", created_at=NOW)
        result = score_candidate(staff, task, table=table)
        assert result.reasoning.factors["zone_match"] == pytest.approx(0.0)

    def test_no_zone_info(self):
        staff = _available_server()
        task = Task("t1", "attend_table", "Attend", created_at=NOW)
        result = score_candidate(staff, task)
        assert result.reasoning.factors["zone_match"] == pytest.approx(0.0)


class TestAvailability:
    def test_available_bonus(self):
        staff = _available_server()
        task = Task("t1", "serve_order", "Serve", created_at=NOW)
        result = score_candidate(staff, task)
        assert result.reasoning.factors["availability"] == pytest.approx(WEIGHT_AVAILABLE)

    def test_busy_no_bonus(self):
        staff = _busy_server(tasks=["x"])
        task = Task("t1", "serve_order", "Serve", created_at=NOW)
        result = score_candidate(staff, task)
        assert result.reasoning.factors["availability"] == pytest.approx(0.0)


class TestComparativeScoring:
    def test_available_beats_busy(self):
        """Available server with 0 tasks should score higher than busy with 1 task."""
        alice = _available_server("s1", "Alice")
        bob = _busy_server("s2", "Bob", tasks=["existing"])
        task = Task("t1", "serve_order", "Serve", created_at=NOW)
        a = score_candidate(alice, task)
        b = score_candidate(bob, task)
        assert a.score > b.score

    def test_right_role_beats_wrong_role(self):
        """Server for serve_order should beat chef."""
        server = _available_server("s1", "Alice")
        chef = Staff("s2", "Bob", "chef")
        chef.transition(StaffState.AVAILABLE)
        task = Task("t1", "serve_order", "Serve", created_at=NOW)
        s = score_candidate(server, task)
        c = score_candidate(chef, task)
        assert s.score > c.score

    def test_same_zone_beats_different_zone(self):
        """Staff in same zone should beat staff in different zone."""
        near = _available_server("s1", "Alice", zone="A")
        far = _available_server("s2", "Bob", zone="B")
        table = Table("tbl", capacity=4, zone="A")
        task = Task("t1", "serve_order", "Serve", created_at=NOW)
        n = score_candidate(near, task, table=table)
        f = score_candidate(far, task, table=table)
        assert n.score > f.score

    def test_overloaded_staff_penalized_heavily(self):
        """Staff with 5 tasks should score much lower even with all bonuses."""
        light = _available_server("s1", "Alice", zone="A")
        heavy = _busy_server("s2", "Bob", zone="A", tasks=[f"t{i}" for i in range(5)])
        table = Table("tbl", capacity=4, zone="A")
        task = Task("t1", "serve_order", "Serve", created_at=NOW)
        l = score_candidate(light, task, table=table)
        h = score_candidate(heavy, task, table=table)
        assert l.score > h.score
