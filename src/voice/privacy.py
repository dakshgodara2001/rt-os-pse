"""Privacy rules — redaction, retention, audit.

Raw transcripts are ephemeral. Only parsed intents stored for audit.
PII is stripped before any storage.
"""
from __future__ import annotations

import re
import time
from dataclasses import dataclass, field
from typing import Dict, List, Optional


@dataclass(frozen=True)
class PrivacyPolicy:
    retain_transcripts: bool = False
    retain_intents: bool = True
    retain_slot_values: bool = True
    intent_log_retention_hours: int = 24
    session_retention_hours: int = 1
    staff_can_view_own_log: bool = True
    manager_can_view_all: bool = True
    no_cross_staff_data: bool = True


@dataclass(frozen=True)
class AuditEntry:
    staff_id: str
    intent: str
    slots: Dict[str, str]  # slot_name → string value (no raw transcript)
    timestamp: float
    session_id: str


# ── PII patterns ─────────────────────────────────────────────────

# Credit card: 13-19 digit sequences with optional separators
_CC_PATTERN = re.compile(
    r'\b(?:\d[ -]*?){13,19}\b'
)

# Phone numbers: various formats
_PHONE_PATTERN = re.compile(
    r'\b(?:\+?\d{1,3}[-.\s]?)?\(?\d{3}\)?[-.\s]?\d{3}[-.\s]?\d{4}\b'
)

# Email addresses
_EMAIL_PATTERN = re.compile(
    r'\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Z|a-z]{2,}\b'
)

# SSN pattern
_SSN_PATTERN = re.compile(
    r'\b\d{3}[-.\s]?\d{2}[-.\s]?\d{4}\b'
)

_REDACTION = "[REDACTED]"


class PrivacyFilter:
    """Handles PII redaction, audit logging, and retention."""

    def __init__(self, policy: Optional[PrivacyPolicy] = None) -> None:
        self.policy = policy or PrivacyPolicy()
        self._audit_log: List[AuditEntry] = []
        self._session_timestamps: Dict[str, float] = {}

    def redact(self, transcript: str) -> str:
        """Strip PII: credit card numbers, phone numbers, emails, SSNs."""
        text = transcript
        text = _CC_PATTERN.sub(_REDACTION, text)
        text = _PHONE_PATTERN.sub(_REDACTION, text)
        text = _EMAIL_PATTERN.sub(_REDACTION, text)
        text = _SSN_PATTERN.sub(_REDACTION, text)
        return text

    def create_audit_entry(
        self,
        staff_id: str,
        intent_name: str,
        slots: Dict[str, object],
        session_id: str,
        timestamp: Optional[float] = None,
    ) -> AuditEntry:
        """Create a privacy-safe audit log entry: intent + slots, no raw transcript."""
        if timestamp is None:
            timestamp = time.time()

        # Convert slot values to strings, redact any PII
        safe_slots: Dict[str, str] = {}
        if self.policy.retain_slot_values:
            for name, slot in slots.items():
                val = str(getattr(slot, "value", slot))
                safe_slots[name] = self.redact(val)

        entry = AuditEntry(
            staff_id=staff_id,
            intent=intent_name,
            slots=safe_slots,
            timestamp=timestamp,
            session_id=session_id,
        )

        if self.policy.retain_intents:
            self._audit_log.append(entry)

        self._session_timestamps[session_id] = timestamp
        return entry

    def get_audit_log(
        self, staff_id: Optional[str] = None, is_manager: bool = False,
    ) -> List[AuditEntry]:
        """Retrieve audit entries respecting access rules."""
        if is_manager and self.policy.manager_can_view_all:
            if staff_id:
                return [e for e in self._audit_log if e.staff_id == staff_id]
            return list(self._audit_log)

        if staff_id and self.policy.staff_can_view_own_log:
            if self.policy.no_cross_staff_data:
                return [e for e in self._audit_log if e.staff_id == staff_id]
            return list(self._audit_log)

        return []

    def check_retention(self, now: Optional[float] = None) -> List[str]:
        """Return expired session IDs for purging."""
        if now is None:
            now = time.time()
        cutoff = now - (self.policy.session_retention_hours * 3600)
        expired = [
            sid for sid, ts in self._session_timestamps.items()
            if ts < cutoff
        ]
        return expired

    def purge_expired(self, now: Optional[float] = None) -> List[str]:
        """Purge expired sessions and old audit entries."""
        if now is None:
            now = time.time()

        # Purge sessions
        expired_sessions = self.check_retention(now)
        for sid in expired_sessions:
            del self._session_timestamps[sid]

        # Purge old audit entries
        intent_cutoff = now - (self.policy.intent_log_retention_hours * 3600)
        self._audit_log = [e for e in self._audit_log if e.timestamp >= intent_cutoff]

        return expired_sessions
