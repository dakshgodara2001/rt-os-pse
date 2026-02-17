"""Tests for voice confirmation gate."""
from __future__ import annotations

import time
import pytest
from src.voice.confirmation import (
    ConfirmationGate, ConfirmationResult, RiskTier,
    CONFIRM_PHRASES, DENY_PHRASES, AMBIGUOUS_PHRASES,
    HIGH_RISK_CONFIRM, CONFIRMATION_TIMEOUT,
)
from src.voice.nlu import ParsedIntent, Slot, MUTATING_INTENTS, QUERY_INTENTS


class TestRiskTiers:
    def setup_method(self):
        self.gate = ConfirmationGate()

    def test_query_intents_are_none_tier(self):
        for intent in QUERY_INTENTS:
            assert self.gate.get_risk_tier(intent) == RiskTier.NONE

    def test_cancel_is_high_risk(self):
        assert self.gate.get_risk_tier("cancel_order") == RiskTier.HIGH

    def test_clear_table_is_high_risk(self):
        assert self.gate.get_risk_tier("clear_table") == RiskTier.HIGH

    def test_take_order_is_standard(self):
        assert self.gate.get_risk_tier("take_order") == RiskTier.STANDARD

    def test_all_mutating_need_confirmation(self):
        for intent in MUTATING_INTENTS:
            assert self.gate.needs_confirmation(intent)

    def test_query_intents_no_confirmation(self):
        for intent in QUERY_INTENTS:
            assert not self.gate.needs_confirmation(intent)


class TestConfirmationParsing:
    def setup_method(self):
        self.gate = ConfirmationGate()
        self.standard_intent = ParsedIntent(
            intent="take_order",
            slots={"table_id": Slot("table_id", "t5", "table 5", 0.9)},
            confidence=0.85,
            transcript="take order for table 5",
        )
        self.high_risk_intent = ParsedIntent(
            intent="cancel_order",
            slots={"table_id": Slot("table_id", "t7", "table 7", 0.9)},
            confidence=0.85,
            transcript="cancel order for table 7",
        )

    def test_yes_confirms_standard(self):
        result = self.gate.parse_response("yes", self.standard_intent)
        assert result == ConfirmationResult.CONFIRMED

    def test_confirm_confirms_standard(self):
        result = self.gate.parse_response("confirm", self.standard_intent)
        assert result == ConfirmationResult.CONFIRMED

    def test_go_ahead_confirms_standard(self):
        result = self.gate.parse_response("go ahead", self.standard_intent)
        assert result == ConfirmationResult.CONFIRMED

    def test_no_denies(self):
        result = self.gate.parse_response("no", self.standard_intent)
        assert result == ConfirmationResult.DENIED

    def test_cancel_denies(self):
        result = self.gate.parse_response("cancel", self.standard_intent)
        assert result == ConfirmationResult.DENIED

    def test_wait_denies(self):
        result = self.gate.parse_response("wait", self.standard_intent)
        assert result == ConfirmationResult.DENIED

    def test_ambiguous_standard(self):
        result = self.gate.parse_response("uh huh", self.standard_intent)
        assert result == ConfirmationResult.AMBIGUOUS

    def test_okay_is_ambiguous(self):
        result = self.gate.parse_response("okay", self.standard_intent)
        assert result == ConfirmationResult.AMBIGUOUS

    def test_high_risk_simple_yes_is_ambiguous(self):
        """Simple 'yes' is not enough for high-risk actions."""
        result = self.gate.parse_response("yes", self.high_risk_intent)
        assert result == ConfirmationResult.AMBIGUOUS

    def test_high_risk_yes_cancel_confirms(self):
        result = self.gate.parse_response("yes cancel", self.high_risk_intent)
        assert result == ConfirmationResult.CONFIRMED

    def test_high_risk_confirm_cancel_confirms(self):
        result = self.gate.parse_response("confirm cancel", self.high_risk_intent)
        assert result == ConfirmationResult.CONFIRMED

    def test_high_risk_no_denies(self):
        result = self.gate.parse_response("no", self.high_risk_intent)
        assert result == ConfirmationResult.DENIED

    def test_all_confirm_phrases_work_standard(self):
        for phrase in CONFIRM_PHRASES:
            result = self.gate.parse_response(phrase, self.standard_intent)
            assert result == ConfirmationResult.CONFIRMED, f"'{phrase}' should confirm"

    def test_all_deny_phrases_work(self):
        for phrase in DENY_PHRASES:
            result = self.gate.parse_response(phrase, self.standard_intent)
            assert result == ConfirmationResult.DENIED, f"'{phrase}' should deny"


class TestConfirmationTimeout:
    def setup_method(self):
        self.gate = ConfirmationGate()

    def test_timeout_detected(self):
        past = time.time() - CONFIRMATION_TIMEOUT - 1
        assert self.gate.check_timeout(past)

    def test_no_timeout_within_window(self):
        recent = time.time()
        assert not self.gate.check_timeout(recent)


class TestConfirmationPromptFormat:
    def setup_method(self):
        self.gate = ConfirmationGate()

    def test_standard_prompt(self):
        intent = ParsedIntent(
            intent="take_order", slots={}, confidence=0.8, transcript="",
        )
        prompt = self.gate.format_confirmation_prompt(intent, "order for table 5")
        assert "Confirm?" in prompt

    def test_high_risk_prompt(self):
        intent = ParsedIntent(
            intent="cancel_order", slots={}, confidence=0.8, transcript="",
        )
        prompt = self.gate.format_confirmation_prompt(intent, "cancel order for table 7")
        assert "sure" in prompt.lower()
        assert "yes cancel" in prompt.lower()
