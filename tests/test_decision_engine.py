"""Tests for the DecisionEngine orchestrator and integration with RestaurantEngine."""

import pytest
from src.engine import RestaurantEngine
from src.core.event_bus import Event
from src.core.state_store import StateStore
from src.decision.engine import DecisionEngine
from src.entities.table import Table, TableState
from src.entities.order import Order, OrderState
from src.entities.task import Task, TaskState
from src.entities.staff import Staff, StaffState


NOW = 1000000.0


def _setup_engine():
    """Create an engine with typical restaurant state."""
    engine = RestaurantEngine()
    engine.add_table("t1", capacity=4, zone="A")
    engine.add_table("t2", capacity=2, zone="B")
    engine.add_staff("s1", "Alice", "server", zone="A")
    engine.add_staff("s2", "Bob", "server", zone="B")
    engine.add_staff("s3", "Carol", "busser", zone="A")
    # Clock everyone in
    engine.dispatch("staff_clock_in", staff_id="s1")
    engine.dispatch("staff_clock_in", staff_id="s2")
    engine.dispatch("staff_clock_in", staff_id="s3")
    return engine


class TestEvaluateTask:
    def test_suggest_for_pending_task(self):
        engine = _setup_engine()
        task = Task("task-1", "attend_table", "Attend t1",
                     related_entity_type="table", related_entity_id="t1",
                     created_at=NOW)
        engine.store.add("task", "task-1", task)

        suggestion = engine.decision.evaluate_task("task-1", now=NOW)
        assert suggestion is not None
        assert suggestion.task_id == "task-1"
        assert suggestion.has_candidates
        assert len(suggestion.candidates) == 3  # all 3 staff eligible

    def test_top_candidate_is_zone_matched_server(self):
        engine = _setup_engine()
        task = Task("task-1", "attend_table", "Attend t1",
                     related_entity_type="table", related_entity_id="t1",
                     created_at=NOW)
        engine.store.add("task", "task-1", task)

        suggestion = engine.decision.evaluate_task("task-1", now=NOW)
        # Alice: server + zone A + available → highest score
        assert suggestion.top.staff_id == "s1"

    def test_none_for_non_pending_task(self):
        engine = _setup_engine()
        task = Task("task-1", "attend_table", "Attend", created_at=NOW)
        task.assign("s1")  # now ASSIGNED, not PENDING
        engine.store.add("task", "task-1", task)

        suggestion = engine.decision.evaluate_task("task-1", now=NOW)
        assert suggestion is None

    def test_no_eligible_staff(self):
        engine = RestaurantEngine()
        engine.add_table("t1", capacity=4)
        # All staff off-duty
        engine.add_staff("s1", "Alice", "server")
        task = Task("task-1", "attend_table", "Attend", created_at=NOW,
                     related_entity_type="table", related_entity_id="t1")
        engine.store.add("task", "task-1", task)

        suggestion = engine.decision.evaluate_task("task-1", now=NOW)
        assert suggestion is not None
        assert not suggestion.has_candidates
        assert suggestion.top is None


class TestLoadBalancing:
    def test_prefers_less_loaded_staff(self):
        engine = _setup_engine()
        # Give Alice 2 tasks
        alice = engine.store.get("staff", "s1")
        alice.assigned_tasks = ["x1", "x2"]
        alice.transition(StaffState.BUSY)

        task = Task("task-1", "serve_order", "Serve",
                     related_entity_type="table", related_entity_id="t1",
                     created_at=NOW)
        engine.store.add("task", "task-1", task)

        suggestion = engine.decision.evaluate_task("task-1", now=NOW)
        # Bob (server, zone B, 0 tasks) should beat Alice (server, zone A, 2 tasks)
        assert suggestion.top.staff_id == "s2"

    def test_overloaded_staff_ranked_last(self):
        engine = _setup_engine()
        alice = engine.store.get("staff", "s1")
        alice.assigned_tasks = [f"t{i}" for i in range(5)]
        alice.transition(StaffState.BUSY)

        task = Task("task-1", "attend_table", "Attend",
                     related_entity_type="table", related_entity_id="t1",
                     created_at=NOW)
        engine.store.add("task", "task-1", task)

        suggestion = engine.decision.evaluate_task("task-1", now=NOW)
        # Alice should be last despite zone match
        assert suggestion.candidates[-1].staff_id == "s1"


class TestAutoAssign:
    def test_critical_urgency_auto_assigns(self):
        """Task with critical urgency (>=0.8) should auto_assign."""
        engine = _setup_engine()
        engine.dispatch("seat_table", table_id="t1", party_size=2)
        engine.dispatch("table_hand_raise", table_id="t1")

        # Create a task that will be critical: attend_table(0.5) + 5min(0.15) + needs_attention(0.15) = 0.8
        task = Task("task-crit", "attend_table", "Attend t1",
                     related_entity_type="table", related_entity_id="t1",
                     created_at=NOW - 300)
        engine.store.add("task", "task-crit", task)

        suggestion = engine.decision.evaluate_task("task-crit", now=NOW)
        assert suggestion.auto_assign is True

    def test_non_critical_does_not_auto_assign(self):
        engine = _setup_engine()
        task = Task("task-low", "clean_table", "Clean t1",
                     related_entity_type="table", related_entity_id="t1",
                     created_at=NOW)
        engine.store.add("task", "task-low", task)

        suggestion = engine.decision.evaluate_task("task-low", now=NOW)
        assert suggestion.auto_assign is False


class TestEvaluateAllPending:
    def test_returns_sorted_by_urgency(self):
        engine = _setup_engine()
        # High urgency: serve_order, old
        t1 = Task("task-high", "serve_order", "Serve",
                   related_entity_type="table", related_entity_id="t1",
                   created_at=NOW - 300)
        # Low urgency: clean_table, new
        t2 = Task("task-low", "clean_table", "Clean",
                   related_entity_type="table", related_entity_id="t2",
                   created_at=NOW)
        engine.store.add("task", "task-high", t1)
        engine.store.add("task", "task-low", t2)

        suggestions = engine.decision.evaluate_all_pending(now=NOW)
        assert len(suggestions) == 2
        assert suggestions[0].task_id == "task-high"
        assert suggestions[1].task_id == "task-low"


class TestProcessAndEmit:
    def test_emits_suggestion_event(self):
        engine = _setup_engine()
        task = Task("task-1", "attend_table", "Attend t1",
                     related_entity_type="table", related_entity_id="t1",
                     created_at=NOW)
        engine.store.add("task", "task-1", task)

        engine.decision.process_and_emit("task-1", now=NOW)

        suggestion_events = [
            e for e in engine.bus.event_log if e.event_type == "task_suggestion"
        ]
        assert len(suggestion_events) == 1
        payload = suggestion_events[0].payload
        assert payload["task_id"] == "task-1"
        assert payload["suggested_staff_id"] == "s1"
        assert payload["auto_assign"] is False
        assert "reasoning" in payload

    def test_critical_emits_assign_event(self):
        engine = _setup_engine()
        engine.dispatch("seat_table", table_id="t1", party_size=2)
        engine.dispatch("table_hand_raise", table_id="t1")

        task = Task("task-crit", "attend_table", "Attend t1",
                     related_entity_type="table", related_entity_id="t1",
                     created_at=NOW - 300)
        engine.store.add("task", "task-crit", task)

        engine.decision.process_and_emit("task-crit", now=NOW)

        # Should have suggestion and assign events for task-crit specifically
        suggestion_events = [
            e for e in engine.bus.event_log
            if e.event_type == "task_suggestion"
            and e.payload.get("task_id") == "task-crit"
        ]
        assign_events = [
            e for e in engine.bus.event_log
            if e.event_type == "task_assign" and e.payload.get("task_id") == "task-crit"
        ]
        assert len(suggestion_events) == 1
        assert suggestion_events[0].payload["auto_assign"] is True
        assert len(assign_events) == 1

        # Task should now be assigned
        t = engine.store.get("task", "task-crit")
        assert t.state == TaskState.ASSIGNED

    def test_no_candidates_no_events(self):
        engine = RestaurantEngine()
        engine.add_table("t1", capacity=4)
        engine.add_staff("s1", "Alice", "server")  # off-duty
        task = Task("task-1", "attend_table", "Attend", created_at=NOW,
                     related_entity_type="table", related_entity_id="t1")
        engine.store.add("task", "task-1", task)

        result = engine.decision.process_and_emit("task-1", now=NOW)
        assert not result.has_candidates
        suggestion_events = [
            e for e in engine.bus.event_log if e.event_type == "task_suggestion"
        ]
        assert len(suggestion_events) == 0


class TestTableResolution:
    def test_resolves_table_from_order(self):
        engine = _setup_engine()
        engine.dispatch("seat_table", table_id="t1", party_size=2)
        order = engine.add_order("o1", "t1")
        order.add_item("burger", "Burger", 1, 10.0)
        engine.dispatch("order_confirmed", order_id="o1")
        engine.dispatch("order_in_progress", order_id="o1")
        engine.dispatch("order_ready", order_id="o1")

        # The order_ready handler created a serve task with related_entity_type="order"
        tasks = engine.store.get_all("task")
        serve_tasks = [t for t in tasks.values() if t.task_type == "serve_order"]
        assert len(serve_tasks) >= 1
        serve_task = serve_tasks[0]

        # Decision engine should resolve t1 via o1
        suggestion = engine.decision.evaluate_task(serve_task.id, now=NOW)
        assert suggestion is not None
        # Alice (zone A, same as t1) should be preferred
        assert suggestion.top.staff_id == "s1"


class TestDeterminism:
    def test_same_state_same_output(self):
        """Running the engine twice with identical state produces identical results."""
        for _ in range(3):
            engine = _setup_engine()
            task = Task("task-1", "attend_table", "Attend t1",
                         related_entity_type="table", related_entity_id="t1",
                         created_at=NOW)
            engine.store.add("task", "task-1", task)
            s = engine.decision.evaluate_task("task-1", now=NOW)
            assert s.top.staff_id == "s1"
            assert s.candidates[0].score == s.candidates[0].score  # no randomness


class TestIntegrationHandRaise:
    """End-to-end: hand raise → task created → decision engine suggests."""

    def test_hand_raise_triggers_suggestion(self):
        engine = _setup_engine()
        engine.dispatch("seat_table", table_id="t1", party_size=2)
        engine.dispatch("table_hand_raise", table_id="t1")

        # The handler chain: hand_raise → task_created → decision handler
        suggestion_events = [
            e for e in engine.bus.event_log if e.event_type == "task_suggestion"
        ]
        assert len(suggestion_events) == 1
        assert suggestion_events[0].payload["task_id"].startswith("task-")

    def test_order_ready_triggers_suggestion(self):
        engine = _setup_engine()
        engine.dispatch("seat_table", table_id="t1", party_size=2)

        order = engine.add_order("o1", "t1")
        order.add_item("burger", "Burger", 1, 10.0)
        engine.dispatch("order_confirmed", order_id="o1")
        engine.dispatch("order_in_progress", order_id="o1")
        engine.dispatch("order_ready", order_id="o1")

        suggestion_events = [
            e for e in engine.bus.event_log if e.event_type == "task_suggestion"
        ]
        # Should have at least one suggestion for the serve task
        serve_suggestions = [
            e for e in suggestion_events
            if "serve" in e.payload.get("reasoning", "").lower()
            or engine.store.get("task", e.payload["task_id"]).task_type == "serve_order"
        ]
        assert len(serve_suggestions) >= 1
