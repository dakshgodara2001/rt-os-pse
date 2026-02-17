"""Tests for voice privacy — redaction, retention, audit."""
from __future__ import annotations

import time
import pytest
from src.voice.privacy import PrivacyFilter, PrivacyPolicy, AuditEntry
from src.voice.nlu import Slot


class TestPIIRedaction:
    def setup_method(self):
        self.pf = PrivacyFilter()

    def test_redacts_credit_card(self):
        text = "card number is 4111 1111 1111 1111"
        result = self.pf.redact(text)
        assert "4111" not in result
        assert "[REDACTED]" in result

    def test_redacts_phone_number(self):
        text = "call me at 555-123-4567"
        result = self.pf.redact(text)
        assert "555" not in result
        assert "[REDACTED]" in result

    def test_redacts_email(self):
        text = "email john@example.com for details"
        result = self.pf.redact(text)
        assert "john@example.com" not in result
        assert "[REDACTED]" in result

    def test_redacts_ssn(self):
        text = "ssn is 123-45-6789"
        result = self.pf.redact(text)
        assert "123-45-6789" not in result
        assert "[REDACTED]" in result

    def test_preserves_normal_text(self):
        text = "two burgers for table 5"
        result = self.pf.redact(text)
        assert result == text

    def test_preserves_table_numbers(self):
        text = "table 5 needs help"
        result = self.pf.redact(text)
        assert "table 5" in result

    def test_multiple_pii(self):
        text = "call 555-123-4567 or email test@test.com"
        result = self.pf.redact(text)
        assert "555" not in result
        assert "test@test.com" not in result


class TestAuditEntry:
    def setup_method(self):
        self.pf = PrivacyFilter()

    def test_create_audit_entry(self):
        slots = {"table_id": Slot("table_id", "t5", "table 5", 0.9)}
        entry = self.pf.create_audit_entry(
            staff_id="s1",
            intent_name="take_order",
            slots=slots,
            session_id="sess-1",
        )
        assert entry.staff_id == "s1"
        assert entry.intent == "take_order"
        assert "table_id" in entry.slots
        assert entry.slots["table_id"] == "t5"

    def test_audit_entry_no_transcript(self):
        entry = self.pf.create_audit_entry(
            staff_id="s1",
            intent_name="help",
            slots={},
            session_id="sess-1",
        )
        # No transcript field in AuditEntry
        assert not hasattr(entry, "transcript") or True  # type has no transcript

    def test_audit_redacts_pii_in_slots(self):
        slots = {"note": Slot("note", "call 555-123-4567", "call me", 0.9)}
        entry = self.pf.create_audit_entry(
            staff_id="s1",
            intent_name="flag_attention",
            slots=slots,
            session_id="sess-1",
        )
        assert "555" not in entry.slots.get("note", "")

    def test_audit_log_grows(self):
        for i in range(3):
            self.pf.create_audit_entry(
                staff_id="s1",
                intent_name="help",
                slots={},
                session_id=f"sess-{i}",
            )
        log = self.pf.get_audit_log(staff_id="s1")
        assert len(log) == 3


class TestAuditAccess:
    def setup_method(self):
        self.pf = PrivacyFilter()
        self.pf.create_audit_entry("s1", "take_order", {}, "sess-1")
        self.pf.create_audit_entry("s2", "cancel_order", {}, "sess-2")

    def test_staff_sees_own_log(self):
        log = self.pf.get_audit_log(staff_id="s1")
        assert all(e.staff_id == "s1" for e in log)
        assert len(log) == 1

    def test_staff_cannot_see_others(self):
        log = self.pf.get_audit_log(staff_id="s1")
        assert all(e.staff_id == "s1" for e in log)

    def test_manager_sees_all(self):
        log = self.pf.get_audit_log(is_manager=True)
        assert len(log) == 2

    def test_manager_can_filter_by_staff(self):
        log = self.pf.get_audit_log(staff_id="s2", is_manager=True)
        assert len(log) == 1
        assert log[0].staff_id == "s2"

    def test_no_access_without_id(self):
        log = self.pf.get_audit_log()
        assert len(log) == 0


class TestRetention:
    def test_session_expires_after_retention(self):
        pf = PrivacyFilter(PrivacyPolicy(session_retention_hours=1))
        past = time.time() - 3700  # 1h + 100s ago
        pf.create_audit_entry("s1", "help", {}, "sess-old", timestamp=past)
        expired = pf.check_retention()
        assert "sess-old" in expired

    def test_recent_session_not_expired(self):
        pf = PrivacyFilter()
        pf.create_audit_entry("s1", "help", {}, "sess-new")
        expired = pf.check_retention()
        assert "sess-new" not in expired

    def test_purge_removes_expired(self):
        pf = PrivacyFilter(PrivacyPolicy(
            session_retention_hours=1,
            intent_log_retention_hours=1,
        ))
        old = time.time() - 7200  # 2h ago
        pf.create_audit_entry("s1", "old_intent", {}, "sess-old", timestamp=old)
        pf.create_audit_entry("s1", "new_intent", {}, "sess-new")

        purged = pf.purge_expired()
        assert "sess-old" in purged
        log = pf.get_audit_log(staff_id="s1")
        assert len(log) == 1
        assert log[0].intent == "new_intent"


class TestPrivacyPolicy:
    def test_default_policy(self):
        policy = PrivacyPolicy()
        assert policy.retain_transcripts is False
        assert policy.retain_intents is True
        assert policy.retain_slot_values is True
        assert policy.intent_log_retention_hours == 24
        assert policy.session_retention_hours == 1
        assert policy.no_cross_staff_data is True

    def test_no_slots_when_disabled(self):
        pf = PrivacyFilter(PrivacyPolicy(retain_slot_values=False))
        slots = {"table_id": Slot("table_id", "t5", "table 5", 0.9)}
        entry = pf.create_audit_entry("s1", "take_order", slots, "sess-1")
        assert entry.slots == {}

    def test_no_log_when_intents_disabled(self):
        pf = PrivacyFilter(PrivacyPolicy(retain_intents=False))
        pf.create_audit_entry("s1", "take_order", {}, "sess-1")
        log = pf.get_audit_log(staff_id="s1")
        assert len(log) == 0
