"""Tests for the VisionFilter — confidence, corroboration, cooldown, state suppression."""

import pytest
from src.vision.filter import (
    VisionFilter,
    FilterVerdict,
    EventTypeConfig,
    DEFAULT_CONFIGS,
)


NOW = 1000000.0


class TestConfidenceGate:
    """Layer 1: events below the confidence threshold are dropped."""

    def test_hand_raise_below_threshold_rejected(self):
        f = VisionFilter()
        result = f.evaluate("vision_hand_raise", "t1", confidence=0.50, now=NOW)
        assert result.verdict == FilterVerdict.REJECT_LOW_CONFIDENCE
        assert not result.accepted

    def test_hand_raise_at_threshold_passes_to_corroboration(self):
        f = VisionFilter()
        result = f.evaluate("vision_hand_raise", "t1", confidence=0.70, now=NOW)
        # Passes confidence but needs corroboration (only 1 of 2)
        assert result.verdict == FilterVerdict.REJECT_NEEDS_CORROBORATION

    def test_idle_lower_threshold(self):
        f = VisionFilter()
        # idle threshold is 0.50
        result = f.evaluate("vision_idle_too_long", "t1", confidence=0.49, now=NOW)
        assert result.verdict == FilterVerdict.REJECT_LOW_CONFIDENCE

        result = f.evaluate("vision_idle_too_long", "t1", confidence=0.50, now=NOW)
        assert result.verdict != FilterVerdict.REJECT_LOW_CONFIDENCE

    def test_kitchen_congestion_threshold(self):
        f = VisionFilter()
        result = f.evaluate("vision_kitchen_congestion", "kitchen", confidence=0.59, now=NOW)
        assert result.verdict == FilterVerdict.REJECT_LOW_CONFIDENCE

    def test_unknown_event_type_passes_through(self):
        f = VisionFilter()
        result = f.evaluate("vision_unknown", "x", confidence=0.01, now=NOW)
        assert result.accepted


class TestCorroboration:
    """Layer 2: need N detections within M seconds."""

    def test_hand_raise_needs_2_in_5s(self):
        f = VisionFilter()
        r1 = f.evaluate("vision_hand_raise", "t1", 0.85, now=NOW)
        assert r1.verdict == FilterVerdict.REJECT_NEEDS_CORROBORATION

        r2 = f.evaluate("vision_hand_raise", "t1", 0.85, now=NOW + 2.0)
        assert r2.accepted

    def test_hand_raise_second_detection_too_late(self):
        f = VisionFilter()
        f.evaluate("vision_hand_raise", "t1", 0.85, now=NOW)
        # 6 seconds later — outside 5s window
        r2 = f.evaluate("vision_hand_raise", "t1", 0.85, now=NOW + 6.0)
        # First detection expired, this is detection 1 again
        assert r2.verdict == FilterVerdict.REJECT_NEEDS_CORROBORATION

    def test_idle_needs_3_in_60s(self):
        f = VisionFilter()
        r1 = f.evaluate("vision_idle_too_long", "t1", 0.70, now=NOW)
        assert r1.verdict == FilterVerdict.REJECT_NEEDS_CORROBORATION

        r2 = f.evaluate("vision_idle_too_long", "t1", 0.70, now=NOW + 20)
        assert r2.verdict == FilterVerdict.REJECT_NEEDS_CORROBORATION

        r3 = f.evaluate("vision_idle_too_long", "t1", 0.70, now=NOW + 40)
        assert r3.accepted

    def test_kitchen_congestion_needs_3_in_30s(self):
        f = VisionFilter()
        for i in range(2):
            r = f.evaluate("vision_kitchen_congestion", "kitchen", 0.80, now=NOW + i * 10)
            assert not r.accepted

        r3 = f.evaluate("vision_kitchen_congestion", "kitchen", 0.80, now=NOW + 20)
        assert r3.accepted

    def test_different_entities_independent(self):
        """Detections for t1 don't count toward t2."""
        f = VisionFilter()
        f.evaluate("vision_hand_raise", "t1", 0.85, now=NOW)
        r = f.evaluate("vision_hand_raise", "t2", 0.85, now=NOW + 1)
        assert r.verdict == FilterVerdict.REJECT_NEEDS_CORROBORATION

    def test_corroboration_window_clears_after_accept(self):
        """After acceptance, the detection window resets."""
        f = VisionFilter()
        f.evaluate("vision_hand_raise", "t1", 0.85, now=NOW)
        f.evaluate("vision_hand_raise", "t1", 0.85, now=NOW + 2)  # accepted

        # Now in cooldown — but after cooldown, need fresh corroboration
        r = f.evaluate("vision_hand_raise", "t1", 0.85, now=NOW + 35)
        assert r.verdict == FilterVerdict.REJECT_NEEDS_CORROBORATION


class TestCooldown:
    """Layer 3: suppress duplicates after acceptance."""

    def test_cooldown_blocks_immediate_repeat(self):
        f = VisionFilter()
        # Get accepted
        f.evaluate("vision_hand_raise", "t1", 0.85, now=NOW)
        f.evaluate("vision_hand_raise", "t1", 0.85, now=NOW + 2)  # accept

        # Immediate repeat during cooldown
        r = f.evaluate("vision_hand_raise", "t1", 0.85, now=NOW + 5)
        assert r.verdict == FilterVerdict.REJECT_COOLDOWN

    def test_cooldown_expires(self):
        f = VisionFilter()
        f.evaluate("vision_hand_raise", "t1", 0.85, now=NOW)
        f.evaluate("vision_hand_raise", "t1", 0.85, now=NOW + 2)  # accept

        # After 30s cooldown, new corroboration needed
        r = f.evaluate("vision_hand_raise", "t1", 0.85, now=NOW + 33)
        assert r.verdict == FilterVerdict.REJECT_NEEDS_CORROBORATION

        # Second detection → accepted again
        r2 = f.evaluate("vision_hand_raise", "t1", 0.85, now=NOW + 35)
        assert r2.accepted

    def test_idle_120s_cooldown(self):
        f = VisionFilter()
        # Accept idle
        for i in range(3):
            f.evaluate("vision_idle_too_long", "t1", 0.70, now=NOW + i * 10)

        # During cooldown
        r = f.evaluate("vision_idle_too_long", "t1", 0.70, now=NOW + 60)
        assert r.verdict == FilterVerdict.REJECT_COOLDOWN

        # After 120s cooldown
        r2 = f.evaluate("vision_idle_too_long", "t1", 0.70, now=NOW + 145)
        assert r2.verdict == FilterVerdict.REJECT_NEEDS_CORROBORATION  # needs fresh corroboration


class TestStateAwareSuppression:
    """Layer 4: suppress if entity already in the detected state."""

    def test_hand_raise_suppressed_if_already_needs_attention(self):
        f = VisionFilter()
        r = f.evaluate(
            "vision_hand_raise", "t1", 0.90, now=NOW,
            current_state="needs_attention",
        )
        assert r.verdict == FilterVerdict.REJECT_STATE_REDUNDANT

    def test_hand_raise_suppressed_if_bill_requested(self):
        f = VisionFilter()
        r = f.evaluate(
            "vision_hand_raise", "t1", 0.90, now=NOW,
            current_state="bill_requested",
        )
        assert r.verdict == FilterVerdict.REJECT_STATE_REDUNDANT

    def test_hand_raise_allowed_if_seated(self):
        f = VisionFilter()
        r = f.evaluate(
            "vision_hand_raise", "t1", 0.90, now=NOW,
            current_state="seated",
        )
        # Not state-redundant (passes to corroboration)
        assert r.verdict != FilterVerdict.REJECT_STATE_REDUNDANT

    def test_idle_suppressed_if_already_needs_attention(self):
        f = VisionFilter()
        r = f.evaluate(
            "vision_idle_too_long", "t1", 0.70, now=NOW,
            current_state="needs_attention",
        )
        assert r.verdict == FilterVerdict.REJECT_STATE_REDUNDANT

    def test_kitchen_congestion_no_state_suppression(self):
        """Kitchen congestion has no per-entity state to check."""
        f = VisionFilter()
        # Should pass confidence, go to corroboration (not state suppressed)
        r = f.evaluate(
            "vision_kitchen_congestion", "kitchen", 0.80, now=NOW,
            current_state="anything",
        )
        assert r.verdict != FilterVerdict.REJECT_STATE_REDUNDANT


class TestReset:
    def test_reset_clears_history(self):
        f = VisionFilter()
        f.evaluate("vision_hand_raise", "t1", 0.85, now=NOW)
        f.reset("vision_hand_raise", "t1")
        r = f.evaluate("vision_hand_raise", "t1", 0.85, now=NOW + 1)
        # Should need fresh corroboration (count=1, need 2)
        assert r.verdict == FilterVerdict.REJECT_NEEDS_CORROBORATION


class TestCustomConfig:
    def test_override_thresholds(self):
        custom = {
            "vision_hand_raise": EventTypeConfig(
                confidence_threshold=0.90,
                corroboration_count=1,
                corroboration_window=10.0,
                cooldown_seconds=5.0,
            ),
        }
        f = VisionFilter(configs=custom)

        # 0.85 below custom 0.90 threshold
        r = f.evaluate("vision_hand_raise", "t1", 0.85, now=NOW)
        assert r.verdict == FilterVerdict.REJECT_LOW_CONFIDENCE

        # 0.95 above, and count=1 means single detection is enough
        r = f.evaluate("vision_hand_raise", "t1", 0.95, now=NOW)
        assert r.accepted
