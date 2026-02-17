"""Tests for urgency computation."""

import pytest
from src.entities.task import Task
from src.entities.table import Table, TableState
from src.decision.urgency import (
    compute_urgency,
    urgency_level,
    UrgencyLevel,
    AGE_CAP_SECONDS,
    AGE_MAX_BOOST,
)


NOW = 1000000.0  # fixed reference time


class TestBaseUrgency:
    def test_attend_table_base(self):
        task = Task("t1", "attend_table", "Attend table", created_at=NOW)
        score = compute_urgency(task, now=NOW)
        assert score == pytest.approx(0.5)

    def test_serve_order_base(self):
        task = Task("t1", "serve_order", "Serve order", created_at=NOW)
        score = compute_urgency(task, now=NOW)
        assert score == pytest.approx(0.6)

    def test_clean_table_base(self):
        task = Task("t1", "clean_table", "Clean table", created_at=NOW)
        score = compute_urgency(task, now=NOW)
        assert score == pytest.approx(0.2)

    def test_unknown_type_gets_default(self):
        task = Task("t1", "unknown_thing", "Something", created_at=NOW)
        score = compute_urgency(task, now=NOW)
        assert score == pytest.approx(0.3)


class TestAgeBoost:
    def test_no_age_no_boost(self):
        task = Task("t1", "clean_table", "Clean", created_at=NOW)
        score = compute_urgency(task, now=NOW)
        assert score == pytest.approx(0.2)

    def test_2_minutes_age(self):
        task = Task("t1", "clean_table", "Clean", created_at=NOW - 120)
        score = compute_urgency(task, now=NOW)
        expected_boost = AGE_MAX_BOOST * (120 / AGE_CAP_SECONDS)
        assert score == pytest.approx(0.2 + expected_boost)

    def test_5_minutes_age(self):
        task = Task("t1", "clean_table", "Clean", created_at=NOW - 300)
        score = compute_urgency(task, now=NOW)
        expected_boost = AGE_MAX_BOOST * (300 / AGE_CAP_SECONDS)
        assert score == pytest.approx(0.2 + expected_boost)

    def test_age_caps_at_10_minutes(self):
        task = Task("t1", "clean_table", "Clean", created_at=NOW - 9999)
        score = compute_urgency(task, now=NOW)
        assert score == pytest.approx(0.2 + AGE_MAX_BOOST)

    def test_future_created_at_no_negative_boost(self):
        task = Task("t1", "clean_table", "Clean", created_at=NOW + 100)
        score = compute_urgency(task, now=NOW)
        assert score == pytest.approx(0.2)


class TestTableStateBoost:
    def test_needs_attention_boost(self):
        task = Task("t1", "attend_table", "Attend", created_at=NOW,
                     related_entity_type="table", related_entity_id="tbl")
        table = Table("tbl", capacity=4)
        table.seat(2)
        table.transition(TableState.NEEDS_ATTENTION)
        score = compute_urgency(task, table=table, now=NOW)
        assert score == pytest.approx(0.5 + 0.15)

    def test_bill_requested_boost(self):
        task = Task("t1", "process_payment", "Process", created_at=NOW,
                     related_entity_type="table", related_entity_id="tbl")
        table = Table("tbl", capacity=4)
        table.seat(2)
        table.transition(TableState.BILL_REQUESTED)
        score = compute_urgency(task, table=table, now=NOW)
        assert score == pytest.approx(0.5 + 0.20)

    def test_seated_no_boost(self):
        task = Task("t1", "attend_table", "Attend", created_at=NOW)
        table = Table("tbl", capacity=4)
        table.seat(2)
        score = compute_urgency(task, table=table, now=NOW)
        assert score == pytest.approx(0.5)

    def test_no_table_no_boost(self):
        task = Task("t1", "attend_table", "Attend", created_at=NOW)
        score = compute_urgency(task, table=None, now=NOW)
        assert score == pytest.approx(0.5)


class TestCombinedUrgency:
    def test_all_factors_combined(self):
        """attend_table (0.5) + 5min age (0.15) + needs_attention (0.15) = 0.8"""
        task = Task("t1", "attend_table", "Attend", created_at=NOW - 300)
        table = Table("tbl", capacity=4)
        table.seat(2)
        table.transition(TableState.NEEDS_ATTENTION)
        score = compute_urgency(task, table=table, now=NOW)
        assert score == pytest.approx(0.8)

    def test_score_capped_at_1(self):
        """serve_order (0.6) + 10min (0.3) + bill_requested (0.2) → capped at 1.0"""
        task = Task("t1", "serve_order", "Serve", created_at=NOW - 9999)
        table = Table("tbl", capacity=4)
        table.seat(2)
        table.transition(TableState.BILL_REQUESTED)
        score = compute_urgency(task, table=table, now=NOW)
        assert score == pytest.approx(1.0)


class TestUrgencyLevel:
    def test_low(self):
        assert urgency_level(0.0) == UrgencyLevel.LOW
        assert urgency_level(0.29) == UrgencyLevel.LOW

    def test_medium(self):
        assert urgency_level(0.3) == UrgencyLevel.MEDIUM
        assert urgency_level(0.59) == UrgencyLevel.MEDIUM

    def test_high(self):
        assert urgency_level(0.6) == UrgencyLevel.HIGH
        assert urgency_level(0.79) == UrgencyLevel.HIGH

    def test_critical(self):
        assert urgency_level(0.8) == UrgencyLevel.CRITICAL
        assert urgency_level(1.0) == UrgencyLevel.CRITICAL
