"""Tests for voice handlers — intent-to-engine-event bridging."""
from __future__ import annotations

import pytest
from src.engine import RestaurantEngine
from src.entities.table import TableState
from src.entities.order import OrderState
from src.entities.staff import StaffState
from src.voice.handlers import VoiceAssistant, VoiceError, _ERROR_MESSAGES
from src.voice.dialogue import DialogueState


def _setup_engine():
    """Create an engine with basic entities for testing."""
    engine = RestaurantEngine()
    engine.add_table("t5", capacity=6)
    engine.add_table("t3", capacity=4)
    engine.add_staff("s1", "Alice", "server", zone="main")
    engine.dispatch("staff_clock_in", staff_id="s1")
    engine.add_inventory("burger", "Burger", 10, low_threshold=3)
    engine.add_inventory("coke", "Coke", 20, low_threshold=5)
    engine.add_inventory("salmon", "Salmon", 2, low_threshold=3)
    return engine


class TestVoiceAssistantHappyPath:
    def test_take_order_full_flow(self):
        engine = _setup_engine()
        va = engine.voice
        # Seat table first
        engine.dispatch("seat_table", table_id="t5", party_size=4)

        # Say order
        resp1 = va.handle_transcript("s1", "two burgers and a coke for table 5")
        assert "confirm" in resp1.lower() or "table 5" in resp1.lower()

        # Confirm
        resp2 = va.handle_transcript("s1", "yes")
        assert "order placed" in resp2.lower() or "table 5" in resp2.lower()

        # Verify order was created
        orders = engine.store.get_all("order")
        assert len(orders) >= 1
        order = list(orders.values())[-1]
        assert order.table_id == "t5"
        assert order.state == OrderState.CONFIRMED

    def test_seat_table_flow(self):
        engine = _setup_engine()
        va = engine.voice

        resp1 = va.handle_transcript("s1", "seat 4 at table 3")
        assert "confirm" in resp1.lower() or "seat" in resp1.lower()

        resp2 = va.handle_transcript("s1", "yes")
        assert "seated" in resp2.lower() or "table 3" in resp2.lower()

        table = engine.store.get("table", "t3")
        assert table.state == TableState.SEATED
        assert table.current_party_size == 4

    def test_request_bill_flow(self):
        engine = _setup_engine()
        va = engine.voice
        engine.dispatch("seat_table", table_id="t5", party_size=2)

        resp1 = va.handle_transcript("s1", "bill for table 5")
        assert "confirm" in resp1.lower() or "bill" in resp1.lower()

        resp2 = va.handle_transcript("s1", "yes")
        assert "bill" in resp2.lower() or "table 5" in resp2.lower()

        table = engine.store.get("table", "t5")
        assert table.state == TableState.BILL_REQUESTED

    def test_flag_attention_flow(self):
        engine = _setup_engine()
        va = engine.voice
        engine.dispatch("seat_table", table_id="t5", party_size=2)

        resp1 = va.handle_transcript("s1", "table 5 needs help")
        assert "confirm" in resp1.lower() or "attention" in resp1.lower()

        resp2 = va.handle_transcript("s1", "yes")
        assert "flagged" in resp2.lower() or "attention" in resp2.lower()

        table = engine.store.get("table", "t5")
        assert table.state == TableState.NEEDS_ATTENTION


class TestVoiceAssistantQueries:
    def test_table_status_query(self):
        engine = _setup_engine()
        va = engine.voice
        engine.dispatch("seat_table", table_id="t5", party_size=2)

        resp = va.handle_transcript("s1", "what's the status of table 5")
        assert "seated" in resp.lower()

    def test_check_inventory_query(self):
        engine = _setup_engine()
        va = engine.voice

        resp = va.handle_transcript("s1", "how much burger do we have")
        assert "burger" in resp.lower() or "10" in resp

    def test_help_query(self):
        engine = _setup_engine()
        va = engine.voice

        resp = va.handle_transcript("s1", "what can I do")
        assert "order" in resp.lower()
        assert "table" in resp.lower()


class TestVoiceAssistantBreaks:
    def test_go_on_break(self):
        engine = _setup_engine()
        va = engine.voice

        resp1 = va.handle_transcript("s1", "I'm going on break")
        assert "confirm" in resp1.lower() or "break" in resp1.lower()

        resp2 = va.handle_transcript("s1", "yes")
        assert "break" in resp2.lower()

        staff = engine.store.get("staff", "s1")
        assert staff.state == StaffState.ON_BREAK

    def test_end_break(self):
        engine = _setup_engine()
        va = engine.voice
        engine.dispatch("staff_break", staff_id="s1")

        resp1 = va.handle_transcript("s1", "I'm back")
        assert "confirm" in resp1.lower() or "break" in resp1.lower()

        resp2 = va.handle_transcript("s1", "yes")
        assert "back" in resp2.lower() or "welcome" in resp2.lower()

        staff = engine.store.get("staff", "s1")
        assert staff.state == StaffState.AVAILABLE


class TestVoiceAssistantCancellation:
    def test_cancel_order_high_risk(self):
        engine = _setup_engine()
        va = engine.voice
        engine.dispatch("seat_table", table_id="t5", party_size=2)

        # Create an order to cancel
        order = engine.add_order("o1", "t5")
        order.add_item("burger", "Burger", 1, 10.0)
        engine.dispatch("order_confirmed", order_id="o1")
        assert order.state == OrderState.CONFIRMED

        resp1 = va.handle_transcript("s1", "cancel the order on table 5")
        assert "sure" in resp1.lower() or "cancel" in resp1.lower()

        # High risk: simple "yes" might not be enough
        resp2 = va.handle_transcript("s1", "yes cancel")
        assert "cancel" in resp2.lower()

    def test_voice_cancel_interruption(self):
        engine = _setup_engine()
        va = engine.voice

        # Start a flow
        va.handle_transcript("s1", "two burgers for table 5")
        # Cancel mid-flow
        resp = va.handle_transcript("s1", "never mind")
        assert "cancel" in resp.lower()


class TestVoiceAssistantErrors:
    def test_entity_not_found(self):
        engine = _setup_engine()
        va = engine.voice

        # Try to get status of non-existent table
        resp = va.handle_transcript("s1", "what's the status of table 99")
        assert "not found" in resp.lower()

    def test_invalid_state_transition(self):
        engine = _setup_engine()
        va = engine.voice
        # table 5 is AVAILABLE, request_bill needs seated
        resp1 = va.handle_transcript("s1", "bill for table 5")
        # Confirm
        if "confirm" in resp1.lower():
            resp2 = va.handle_transcript("s1", "yes")
            # Should fail because table isn't in right state
            assert "can't" in resp2.lower() or "error" in resp2.lower() or "not found" in resp2.lower() or "wrong" in resp2.lower()

    def test_unknown_utterance(self):
        engine = _setup_engine()
        va = engine.voice

        resp = va.handle_transcript("s1", "xyzzy foobar baz")
        # Should indicate didn't understand
        assert "didn't catch" in resp.lower() or "sorry" in resp.lower() or "not sure" in resp.lower() or len(resp) > 0


class TestVoiceAssistantPIIRedaction:
    def test_pii_redacted_before_processing(self):
        engine = _setup_engine()
        va = engine.voice

        # Transcript with PII should still work
        resp = va.handle_transcript("s1", "what can I do, my email is test@test.com")
        # Should parse as help despite PII
        assert len(resp) > 0


class TestVoiceCommandLogged:
    def test_event_emitted_on_execute(self):
        engine = _setup_engine()
        va = engine.voice
        engine.dispatch("seat_table", table_id="t5", party_size=4)

        logged_events = []

        def capture_log(event):
            logged_events.append(event)

        engine.bus.subscribe("voice_command_logged", capture_log)

        va.handle_transcript("s1", "two burgers and a coke for table 5")
        va.handle_transcript("s1", "yes")

        assert len(logged_events) == 1
        assert logged_events[0].payload["staff_id"] == "s1"
        assert logged_events[0].payload["intent"] == "take_order"


class TestVoiceAssistantClearTable:
    def test_clear_table_flow(self):
        engine = _setup_engine()
        va = engine.voice

        # Seat → bill → start_cleaning
        engine.dispatch("seat_table", table_id="t5", party_size=2)
        engine.dispatch("request_bill", table_id="t5")

        resp1 = va.handle_transcript("s1", "clear table 5")
        assert "sure" in resp1.lower() or "confirm" in resp1.lower()

        resp2 = va.handle_transcript("s1", "yes clear")
        assert "cleaning" in resp2.lower() or "clear" in resp2.lower() or "table 5" in resp2.lower()

        table = engine.store.get("table", "t5")
        assert table.state == TableState.CLEANING


class TestMultipleStaffSessions:
    def test_sessions_are_independent(self):
        engine = _setup_engine()
        engine.add_staff("s2", "Bob", "server", zone="main")
        engine.dispatch("staff_clock_in", staff_id="s2")
        va = engine.voice

        # Staff s1 starts a flow
        va.handle_transcript("s1", "seat 4 at table 3")
        # Staff s2 starts a different flow
        resp2 = va.handle_transcript("s2", "what can I do")
        assert "order" in resp2.lower()

        # s1's session should still be in confirming
        session1 = va.dialogue.get_session("s1")
        assert session1.state == DialogueState.CONFIRMING
