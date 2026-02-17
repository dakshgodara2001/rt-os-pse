"""Tests for vision event handlers — integration with state engine.

Covers:
  - Hand raise: confidence gate → corroboration → state transition + task
  - Idle too long: creates soft check-in task (no state transition)
  - Kitchen congestion: emits throttle signal + manager task for severe
  - False positives: low confidence, redundant state, cooldown all suppress
  - End-to-end: camera → filter → state change → decision engine suggestion
"""

import pytest
from src.engine import RestaurantEngine
from src.core.event_bus import Event
from src.entities.table import TableState
from src.entities.task import TaskState
from src.vision.filter import VisionFilter, EventTypeConfig


NOW = 1000000.0


def _engine_with_floor():
    """Engine with tables, staff, and clocked-in server."""
    engine = RestaurantEngine()
    engine.add_table("t1", capacity=4, zone="A")
    engine.add_table("t2", capacity=2, zone="B")
    engine.add_staff("s1", "Alice", "server", zone="A")
    engine.add_staff("s2", "Bob", "manager", zone="A")
    engine.dispatch("staff_clock_in", staff_id="s1")
    engine.dispatch("staff_clock_in", staff_id="s2")
    return engine


def _dispatch_at(engine, event_type, timestamp, **payload):
    """Dispatch an event with a specific timestamp."""
    event = Event(event_type=event_type, payload=payload, timestamp=timestamp)
    engine.bus.publish(event)


# ── Hand Raise ──

class TestVisionHandRaise:
    def test_single_detection_not_enough(self):
        engine = _engine_with_floor()
        engine.dispatch("seat_table", table_id="t1", party_size=2)

        _dispatch_at(engine, "vision_hand_raise", NOW,
                     table_id="t1", confidence=0.85)

        table = engine.store.get("table", "t1")
        assert table.state == TableState.SEATED  # no transition yet

    def test_two_detections_triggers_transition(self):
        engine = _engine_with_floor()
        engine.dispatch("seat_table", table_id="t1", party_size=2)

        _dispatch_at(engine, "vision_hand_raise", NOW,
                     table_id="t1", confidence=0.85)
        _dispatch_at(engine, "vision_hand_raise", NOW + 2,
                     table_id="t1", confidence=0.80)

        table = engine.store.get("table", "t1")
        assert table.state == TableState.NEEDS_ATTENTION

        # Task created
        tasks = engine.store.get_all("task")
        attend_tasks = [t for t in tasks.values() if t.task_type == "attend_table"]
        assert len(attend_tasks) == 1

    def test_low_confidence_never_triggers(self):
        engine = _engine_with_floor()
        engine.dispatch("seat_table", table_id="t1", party_size=2)

        for i in range(10):
            _dispatch_at(engine, "vision_hand_raise", NOW + i,
                         table_id="t1", confidence=0.50)

        table = engine.store.get("table", "t1")
        assert table.state == TableState.SEATED

    def test_already_needs_attention_suppressed(self):
        engine = _engine_with_floor()
        engine.dispatch("seat_table", table_id="t1", party_size=2)
        engine.dispatch("table_hand_raise", table_id="t1")

        table = engine.store.get("table", "t1")
        assert table.state == TableState.NEEDS_ATTENTION

        # Vision detections for a table already needing attention
        _dispatch_at(engine, "vision_hand_raise", NOW,
                     table_id="t1", confidence=0.95)
        _dispatch_at(engine, "vision_hand_raise", NOW + 1,
                     table_id="t1", confidence=0.95)

        # Should see vision_filtered events with state_redundant verdict
        filtered = [
            e for e in engine.bus.event_log
            if e.event_type == "vision_filtered"
            and e.payload.get("verdict") == "reject_state_redundant"
        ]
        assert len(filtered) >= 1

    def test_cooldown_after_acceptance(self):
        engine = _engine_with_floor()
        engine.dispatch("seat_table", table_id="t1", party_size=2)

        # First corroborated detection → accepted
        _dispatch_at(engine, "vision_hand_raise", NOW,
                     table_id="t1", confidence=0.85)
        _dispatch_at(engine, "vision_hand_raise", NOW + 2,
                     table_id="t1", confidence=0.85)

        # Resolve attention
        engine.dispatch("resolve_attention", table_id="t1")
        table = engine.store.get("table", "t1")
        assert table.state == TableState.SEATED

        # Immediate vision event — should be in cooldown
        _dispatch_at(engine, "vision_hand_raise", NOW + 5,
                     table_id="t1", confidence=0.90)
        _dispatch_at(engine, "vision_hand_raise", NOW + 7,
                     table_id="t1", confidence=0.90)
        assert table.state == TableState.SEATED  # still cooldown

    def test_non_seated_table_ignored(self):
        """Vision detects hand raise on available table — no transition."""
        engine = _engine_with_floor()
        _dispatch_at(engine, "vision_hand_raise", NOW,
                     table_id="t1", confidence=0.95)
        _dispatch_at(engine, "vision_hand_raise", NOW + 1,
                     table_id="t1", confidence=0.95)

        table = engine.store.get("table", "t1")
        assert table.state == TableState.AVAILABLE


# ── Idle Too Long ──

class TestVisionIdleTooLong:
    def test_three_detections_creates_check_task(self):
        engine = _engine_with_floor()
        engine.dispatch("seat_table", table_id="t1", party_size=2)

        for i in range(3):
            _dispatch_at(engine, "vision_idle_too_long", NOW + i * 15,
                         table_id="t1", confidence=0.70, idle_seconds=300)

        # Should create check_table task
        tasks = engine.store.get_all("task")
        check_tasks = [t for t in tasks.values() if t.task_type == "check_table"]
        assert len(check_tasks) == 1
        assert "idle" in check_tasks[0].description.lower()

        # table_idle_alert event emitted
        alerts = [e for e in engine.bus.event_log if e.event_type == "table_idle_alert"]
        assert len(alerts) == 1

    def test_no_state_transition(self):
        """Idle detection should not change table state."""
        engine = _engine_with_floor()
        engine.dispatch("seat_table", table_id="t1", party_size=2)

        for i in range(3):
            _dispatch_at(engine, "vision_idle_too_long", NOW + i * 15,
                         table_id="t1", confidence=0.70, idle_seconds=300)

        table = engine.store.get("table", "t1")
        assert table.state == TableState.SEATED  # unchanged

    def test_cooldown_prevents_spam(self):
        engine = _engine_with_floor()
        engine.dispatch("seat_table", table_id="t1", party_size=2)

        # First corroborated detection
        for i in range(3):
            _dispatch_at(engine, "vision_idle_too_long", NOW + i * 15,
                         table_id="t1", confidence=0.70, idle_seconds=300)

        # Try again 30s later (within 120s cooldown)
        for i in range(3):
            _dispatch_at(engine, "vision_idle_too_long", NOW + 60 + i * 15,
                         table_id="t1", confidence=0.70, idle_seconds=600)

        # Should still only have 1 check_table task
        tasks = engine.store.get_all("task")
        check_tasks = [t for t in tasks.values() if t.task_type == "check_table"]
        assert len(check_tasks) == 1

    def test_available_table_ignored(self):
        engine = _engine_with_floor()
        for i in range(3):
            _dispatch_at(engine, "vision_idle_too_long", NOW + i * 15,
                         table_id="t1", confidence=0.70, idle_seconds=300)

        tasks = engine.store.get_all("task")
        check_tasks = [t for t in tasks.values() if t.task_type == "check_table"]
        assert len(check_tasks) == 0


# ── Kitchen Congestion ──

class TestVisionKitchenCongestion:
    def test_moderate_congestion_emits_alert(self):
        engine = _engine_with_floor()

        for i in range(3):
            _dispatch_at(engine, "vision_kitchen_congestion", NOW + i * 10,
                         confidence=0.80, congestion_level="moderate")

        alerts = [
            e for e in engine.bus.event_log
            if e.event_type == "kitchen_congestion_alert"
        ]
        assert len(alerts) == 1
        assert alerts[0].payload["congestion_level"] == "moderate"

    def test_severe_congestion_creates_manager_task(self):
        engine = _engine_with_floor()

        for i in range(3):
            _dispatch_at(engine, "vision_kitchen_congestion", NOW + i * 10,
                         confidence=0.80, congestion_level="severe")

        tasks = engine.store.get_all("task")
        congestion_tasks = [
            t for t in tasks.values() if t.task_type == "manage_congestion"
        ]
        assert len(congestion_tasks) == 1

    def test_moderate_no_manager_task(self):
        engine = _engine_with_floor()

        for i in range(3):
            _dispatch_at(engine, "vision_kitchen_congestion", NOW + i * 10,
                         confidence=0.80, congestion_level="moderate")

        tasks = engine.store.get_all("task")
        congestion_tasks = [
            t for t in tasks.values() if t.task_type == "manage_congestion"
        ]
        assert len(congestion_tasks) == 0

    def test_cooldown_prevents_alert_spam(self):
        engine = _engine_with_floor()

        # First accepted
        for i in range(3):
            _dispatch_at(engine, "vision_kitchen_congestion", NOW + i * 10,
                         confidence=0.80, congestion_level="moderate")

        # Second batch within 60s cooldown
        for i in range(3):
            _dispatch_at(engine, "vision_kitchen_congestion", NOW + 35 + i * 10,
                         confidence=0.80, congestion_level="moderate")

        alerts = [
            e for e in engine.bus.event_log
            if e.event_type == "kitchen_congestion_alert"
        ]
        assert len(alerts) == 1


# ── Observability ──

class TestFilterLogging:
    def test_every_vision_event_emits_filtered_log(self):
        engine = _engine_with_floor()
        engine.dispatch("seat_table", table_id="t1", party_size=2)

        _dispatch_at(engine, "vision_hand_raise", NOW,
                     table_id="t1", confidence=0.50)  # rejected

        filtered = [
            e for e in engine.bus.event_log if e.event_type == "vision_filtered"
        ]
        assert len(filtered) == 1
        assert filtered[0].payload["verdict"] == "reject_low_confidence"
        assert filtered[0].payload["entity_id"] == "t1"

    def test_accepted_event_also_logged(self):
        engine = _engine_with_floor()
        engine.dispatch("seat_table", table_id="t1", party_size=2)

        _dispatch_at(engine, "vision_hand_raise", NOW,
                     table_id="t1", confidence=0.85)
        _dispatch_at(engine, "vision_hand_raise", NOW + 2,
                     table_id="t1", confidence=0.85)

        filtered = [
            e for e in engine.bus.event_log if e.event_type == "vision_filtered"
        ]
        accepted = [f for f in filtered if f.payload["verdict"] == "accept"]
        assert len(accepted) == 1


# ── End-to-End: Camera → Decision Engine ──

class TestEndToEnd:
    def test_camera_to_decision_suggestion(self):
        """Full pipeline: vision → filter → state → task → decision suggestion."""
        engine = _engine_with_floor()
        engine.dispatch("seat_table", table_id="t1", party_size=2)

        # Two corroborated hand-raise detections
        _dispatch_at(engine, "vision_hand_raise", NOW,
                     table_id="t1", confidence=0.85)
        _dispatch_at(engine, "vision_hand_raise", NOW + 2,
                     table_id="t1", confidence=0.80)

        # Table transitioned
        table = engine.store.get("table", "t1")
        assert table.state == TableState.NEEDS_ATTENTION

        # Task created
        tasks = engine.store.get_all("task")
        attend_tasks = [t for t in tasks.values() if t.task_type == "attend_table"]
        assert len(attend_tasks) == 1

        # Decision engine produced a suggestion
        suggestions = [
            e for e in engine.bus.event_log if e.event_type == "task_suggestion"
        ]
        assert len(suggestions) >= 1
        # Alice (server, zone A) should be suggested
        assert suggestions[0].payload["suggested_staff_id"] == "s1"
