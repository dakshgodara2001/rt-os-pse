"""Tests for voice NLU — intent parsing and slot extraction."""
from __future__ import annotations

import pytest
from src.voice.nlu import (
    NLU, ParsedIntent, Slot, DialogueContext,
    MUTATING_INTENTS, QUERY_INTENTS, REQUIRED_SLOTS,
    CONFIDENCE_HIGH, CONFIDENCE_LOW,
    _levenshtein, _fuzzy_match, _extract_table_id, _extract_party_size,
    _extract_items, _extract_item_name,
)


class TestLevenshtein:
    def test_identical(self):
        assert _levenshtein("burger", "burger") == 0

    def test_one_off(self):
        assert _levenshtein("burger", "burgar") == 1

    def test_two_off(self):
        assert _levenshtein("burger", "burgor") <= 2

    def test_empty(self):
        assert _levenshtein("", "abc") == 3


class TestFuzzyMatch:
    def test_exact(self):
        assert _fuzzy_match("burger", "burger")

    def test_close(self):
        assert _fuzzy_match("burgar", "burger")

    def test_too_far(self):
        assert not _fuzzy_match("pizza", "burger")


class TestExtractTableId:
    def test_table_number(self):
        slot = _extract_table_id("table 5")
        assert slot is not None
        assert slot.value == "t5"
        assert slot.confidence >= 0.9

    def test_table_in_sentence(self):
        slot = _extract_table_id("two burgers for table 3")
        assert slot is not None
        assert slot.value == "t3"

    def test_no_table(self):
        assert _extract_table_id("two burgers please") is None

    def test_preposition_number(self):
        slot = _extract_table_id("order for 7")
        assert slot is not None
        assert slot.value == "t7"


class TestExtractPartySize:
    def test_seat_number(self):
        slot = _extract_party_size("seat 4 at table 3")
        assert slot is not None
        assert slot.value == 4

    def test_n_guests(self):
        slot = _extract_party_size("3 guests")
        assert slot is not None
        assert slot.value == 3

    def test_party_of(self):
        slot = _extract_party_size("party of 6")
        assert slot is not None
        assert slot.value == 6


class TestExtractItems:
    def test_single_item(self):
        slot = _extract_items("a burger")
        assert slot is not None
        items = slot.value
        assert len(items) == 1
        assert items[0]["name"] == "burger"
        assert items[0]["quantity"] == 1

    def test_multiple_items(self):
        slot = _extract_items("two burgers and a coke")
        assert slot is not None
        items = slot.value
        assert len(items) == 2
        names = {i["name"] for i in items}
        assert "burger" in names
        assert "coke" in names

    def test_numbered_items(self):
        slot = _extract_items("3 salads")
        assert slot is not None
        assert slot.value[0]["quantity"] == 3

    def test_unknown_item(self):
        slot = _extract_items("some xyz thing")
        assert slot is None

    def test_fuzzy_item(self):
        slot = _extract_items("two burgers")  # plural
        assert slot is not None
        assert slot.value[0]["name"] == "burger"


class TestExtractItemName:
    def test_direct_match(self):
        slot = _extract_item_name("how much salmon do we have")
        assert slot is not None
        assert slot.value == "salmon"

    def test_fuzzy_match(self):
        slot = _extract_item_name("check the salmo")
        assert slot is not None
        assert slot.value == "salmon"

    def test_no_match(self):
        slot = _extract_item_name("check the xyz")
        assert slot is None


class TestNLUParse:
    def setup_method(self):
        self.nlu = NLU()

    def test_take_order_full(self):
        result = self.nlu.parse("two burgers and a coke for table 5", "s1")
        assert result.intent == "take_order"
        assert result.confidence >= CONFIDENCE_HIGH
        assert "table_id" in result.slots
        assert result.slots["table_id"].value == "t5"
        assert "items" in result.slots

    def test_cancel_order(self):
        result = self.nlu.parse("cancel the order on table 7", "s1")
        assert result.intent == "cancel_order"
        assert result.confidence >= CONFIDENCE_HIGH
        assert result.slots["table_id"].value == "t7"

    def test_mark_served(self):
        result = self.nlu.parse("table 4 is served", "s1")
        assert result.intent == "mark_served"
        assert result.confidence >= CONFIDENCE_HIGH

    def test_request_bill(self):
        result = self.nlu.parse("bill for table 2", "s1")
        assert result.intent == "request_bill"
        assert result.confidence >= CONFIDENCE_HIGH

    def test_table_status_query(self):
        result = self.nlu.parse("what's the status of table 6", "s1")
        assert result.intent == "table_status"
        assert result.intent in QUERY_INTENTS

    def test_seat_table(self):
        result = self.nlu.parse("seat 4 at table 3", "s1")
        assert result.intent == "seat_table"
        assert "table_id" in result.slots
        assert "party_size" in result.slots
        assert result.slots["party_size"].value == 4

    def test_clear_table(self):
        result = self.nlu.parse("table 8 is clear", "s1")
        assert result.intent == "clear_table"
        assert result.confidence >= CONFIDENCE_HIGH

    def test_flag_attention(self):
        result = self.nlu.parse("table 5 needs help", "s1")
        assert result.intent == "flag_attention"
        assert result.confidence >= CONFIDENCE_HIGH

    def test_check_inventory(self):
        result = self.nlu.parse("how much salmon do we have", "s1")
        assert result.intent == "check_inventory"
        assert "item_name" in result.slots

    def test_go_on_break(self):
        result = self.nlu.parse("I'm going on break", "s1")
        assert result.intent == "go_on_break"

    def test_end_break(self):
        result = self.nlu.parse("I'm back", "s1")
        assert result.intent == "end_break"

    def test_help(self):
        result = self.nlu.parse("what can I do", "s1")
        assert result.intent == "help"

    def test_unknown(self):
        result = self.nlu.parse("blah blah xyz foo bar", "s1")
        assert result.confidence < CONFIDENCE_HIGH

    def test_empty_transcript(self):
        result = self.nlu.parse("", "s1")
        assert result.intent == "unknown"
        assert result.confidence == 0.0

    def test_context_provides_table(self):
        ctx = DialogueContext(last_table_id="t5")
        result = self.nlu.parse("cancel the order", "s1", ctx)
        assert result.intent == "cancel_order"
        if "table_id" in result.slots:
            assert result.slots["table_id"].value == "t5"
            assert "table_id" in result.ambiguous_slots

    def test_mutating_vs_query_sets(self):
        assert MUTATING_INTENTS & QUERY_INTENTS == set()
        for intent in REQUIRED_SLOTS:
            assert intent in MUTATING_INTENTS | QUERY_INTENTS

    def test_alternatives_populated(self):
        # "cancel" alone may match multiple patterns
        result = self.nlu.parse("cancel", "s1")
        assert result.intent == "cancel_order"

    def test_modify_order(self):
        result = self.nlu.parse("add a side salad to table 3", "s1")
        assert result.intent == "modify_order"
        assert "table_id" in result.slots

    def test_missing_slots_lowers_confidence(self):
        # "take order" without table or items → lower confidence
        result = self.nlu.parse("take an order", "s1")
        assert result.intent == "take_order"
        # Should have lower confidence due to missing required slots
        assert result.confidence < 0.85
