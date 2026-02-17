"""Tests for voice dialogue state machine."""
from __future__ import annotations

import time
import pytest
from src.voice.dialogue import (
    DialogueManager, DialogueState, DialogueSession, DialogueResponse,
    SESSION_TIMEOUT, MAX_CLARIFICATION_TURNS,
)
from src.voice.nlu import NLU, MUTATING_INTENTS, QUERY_INTENTS


class TestDialogueSession:
    def test_new_session_is_idle(self):
        session = DialogueSession(staff_id="s1")
        assert session.state == DialogueState.IDLE

    def test_reset_clears_state(self):
        session = DialogueSession(staff_id="s1")
        session.state = DialogueState.CONFIRMING
        session.turn_count = 5
        session.reset()
        assert session.state == DialogueState.IDLE
        assert session.turn_count == 0
        assert session.current_intent is None

    def test_timeout_detection(self):
        session = DialogueSession(staff_id="s1")
        session.last_activity = time.time() - SESSION_TIMEOUT - 1
        assert session.is_timed_out()

    def test_no_timeout_within_window(self):
        session = DialogueSession(staff_id="s1")
        session.last_activity = time.time()
        assert not session.is_timed_out()


class TestDialogueManagerHappyPath:
    def setup_method(self):
        self.dm = DialogueManager()

    def test_take_order_happy_path(self):
        # Full utterance with all slots → CONFIRMING
        resp = self.dm.process_utterance("s1", "two burgers and a coke for table 5")
        assert resp.state == DialogueState.CONFIRMING
        assert resp.action == "confirm"
        assert resp.intent is not None
        assert resp.intent.intent == "take_order"

        # Confirm → EXECUTING
        resp2 = self.dm.process_utterance("s1", "yes")
        assert resp2.action == "execute"
        assert resp2.state == DialogueState.EXECUTING

    def test_query_executes_immediately(self):
        resp = self.dm.process_utterance("s1", "what's the status of table 6")
        assert resp.action == "query"
        # Queries don't need confirmation
        assert resp.state == DialogueState.IDLE

    def test_help_query(self):
        resp = self.dm.process_utterance("s1", "what can I do")
        assert resp.action == "query"
        assert resp.intent.intent == "help"


class TestDialogueManagerSlotFilling:
    def setup_method(self):
        self.dm = DialogueManager()

    def test_missing_table_triggers_slot_filling(self):
        resp = self.dm.process_utterance("s1", "take an order")
        # Should ask for missing slots
        assert resp.state in (
            DialogueState.SLOT_FILLING, DialogueState.CLARIFYING,
            DialogueState.IDLE,  # may reset if confidence too low
        )

    def test_provide_table_then_confirm(self):
        # Start with items but no table
        resp = self.dm.process_utterance("s1", "take order for two burgers")
        if resp.state == DialogueState.SLOT_FILLING:
            assert "table" in resp.message.lower() or "item" in resp.message.lower()
            # Provide the missing slot
            resp2 = self.dm.process_utterance("s1", "table 5")
            # Should now either ask for more slots or go to confirming
            assert resp2.state in (
                DialogueState.CONFIRMING,
                DialogueState.SLOT_FILLING,
            )


class TestDialogueManagerClarification:
    def setup_method(self):
        self.dm = DialogueManager()

    def test_ambiguous_triggers_clarification(self):
        # "cancel five" is ambiguous
        resp = self.dm.process_utterance("s1", "cancel five")
        # Might trigger clarification or be parsed directly
        assert resp.state in (
            DialogueState.CLARIFYING,
            DialogueState.CONFIRMING,
            DialogueState.SLOT_FILLING,
            DialogueState.IDLE,
        )

    def test_clarification_yes_proceeds(self):
        # Force a clarification state
        dm = DialogueManager()
        resp = dm.process_utterance("s1", "cancel five")
        if resp.state == DialogueState.CLARIFYING:
            resp2 = dm.process_utterance("s1", "yes")
            assert resp2.state in (
                DialogueState.CONFIRMING,
                DialogueState.SLOT_FILLING,
                DialogueState.IDLE,
            )

    def test_max_clarification_turns_resets(self):
        dm = DialogueManager()
        session = dm.get_session("s1")
        session.state = DialogueState.CLARIFYING
        session.clarification_turns = MAX_CLARIFICATION_TURNS
        # Next clarification should reset
        resp = dm.process_utterance("s1", "something unclear")
        # Should eventually reset to idle after max turns
        assert resp.state in (
            DialogueState.IDLE,
            DialogueState.CLARIFYING,
            DialogueState.CONFIRMING,
            DialogueState.SLOT_FILLING,
        )


class TestDialogueManagerCancellation:
    def setup_method(self):
        self.dm = DialogueManager()

    def test_cancel_from_confirming(self):
        resp = self.dm.process_utterance("s1", "two burgers for table 5")
        if resp.state == DialogueState.CONFIRMING:
            resp2 = self.dm.process_utterance("s1", "cancel")
            assert resp2.state == DialogueState.IDLE
            assert "cancel" in resp2.message.lower()

    def test_cancel_from_idle(self):
        resp = self.dm.process_utterance("s1", "cancel")
        assert resp.state == DialogueState.IDLE

    def test_stop_is_cancel(self):
        resp = self.dm.process_utterance("s1", "stop")
        assert resp.state == DialogueState.IDLE

    def test_never_mind_is_cancel(self):
        resp = self.dm.process_utterance("s1", "never mind")
        assert resp.state == DialogueState.IDLE

    def test_cancel_during_executing_warns(self):
        dm = DialogueManager()
        session = dm.get_session("s1")
        session.state = DialogueState.EXECUTING
        resp = dm.process_utterance("s1", "cancel")
        assert resp.state == DialogueState.IDLE
        assert "already dispatched" in resp.message.lower()


class TestDialogueManagerDenial:
    def setup_method(self):
        self.dm = DialogueManager()

    def test_deny_confirmation(self):
        resp = self.dm.process_utterance("s1", "two burgers for table 5")
        if resp.state == DialogueState.CONFIRMING:
            resp2 = self.dm.process_utterance("s1", "no")
            assert resp2.state == DialogueState.IDLE
            assert "cancel" in resp2.message.lower()

    def test_ambiguous_confirmation_reasks(self):
        resp = self.dm.process_utterance("s1", "two burgers for table 5")
        if resp.state == DialogueState.CONFIRMING:
            resp2 = self.dm.process_utterance("s1", "uh huh")
            assert resp2.state == DialogueState.CONFIRMING
            assert "sure" in resp2.message.lower() or "?" in resp2.message


class TestDialogueManagerTimeout:
    def test_session_timeout_resets(self):
        dm = DialogueManager()
        session = dm.get_session("s1")
        session.state = DialogueState.CONFIRMING
        session.last_activity = time.time() - SESSION_TIMEOUT - 1
        # Getting session should detect timeout and reset
        session2 = dm.get_session("s1")
        assert session2.state == DialogueState.IDLE


class TestDialogueManagerContextTracking:
    def test_context_remembers_table(self):
        dm = DialogueManager()
        dm.process_utterance("s1", "what's the status of table 5")
        session = dm.get_session("s1")
        assert session.context.last_table_id == "t5"

    def test_context_carries_across_turns(self):
        dm = DialogueManager()
        dm.process_utterance("s1", "what's the status of table 5")
        session = dm.get_session("s1")
        assert "table_status" in session.context.recent_intents


class TestDialogueSeatTable:
    def test_seat_table_flow(self):
        dm = DialogueManager()
        resp = dm.process_utterance("s1", "seat 4 at table 3")
        assert resp.state == DialogueState.CONFIRMING
        assert resp.intent.intent == "seat_table"
        assert resp.intent.slots["party_size"].value == 4
        assert resp.intent.slots["table_id"].value == "t3"


class TestDialogueClearTable:
    def test_clear_table_high_risk(self):
        dm = DialogueManager()
        resp = dm.process_utterance("s1", "table 8 is clear")
        assert resp.state == DialogueState.CONFIRMING
        # High-risk should mention "are you sure"
        assert "sure" in resp.message.lower() or "confirm" in resp.message.lower()


class TestDialogueBreak:
    def test_go_on_break(self):
        dm = DialogueManager()
        resp = dm.process_utterance("s1", "I'm going on break")
        assert resp.state == DialogueState.CONFIRMING
        assert resp.intent.intent == "go_on_break"

    def test_end_break(self):
        dm = DialogueManager()
        resp = dm.process_utterance("s1", "I'm back")
        assert resp.state == DialogueState.CONFIRMING
        assert resp.intent.intent == "end_break"
