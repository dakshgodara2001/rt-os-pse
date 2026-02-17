"""Confirmation gate — all mutating actions require explicit confirmation.

Risk tiers control confirmation style.
No mutating action passes without explicit confirm.
"""
from __future__ import annotations

import time
from enum import Enum
from typing import Optional

from .nlu import ParsedIntent


class RiskTier(Enum):
    NONE = "none"           # query intents — execute immediately
    STANDARD = "standard"   # read-back + "Confirm?"
    HIGH = "high"           # "Are you sure? Say 'yes cancel' to confirm."


class ConfirmationResult(Enum):
    CONFIRMED = "confirmed"
    DENIED = "denied"
    AMBIGUOUS = "ambiguous"


# ── Phrase sets ──────────────────────────────────────────────────

CONFIRM_PHRASES = frozenset({
    "yes", "confirm", "do it", "that's right", "correct", "go ahead",
    "yeah", "yep", "affirmative", "right",
})

DENY_PHRASES = frozenset({
    "no", "cancel", "stop", "never mind", "nevermind", "wait", "hold on",
    "nope", "don't", "abort",
})

AMBIGUOUS_PHRASES = frozenset({
    "sure", "uh huh", "mm", "okay", "ok", "hmm",
})

# High-risk intents require stronger confirmation
HIGH_RISK_CONFIRM = frozenset({
    "yes cancel", "yes clear", "confirm cancel", "confirm clear",
    "yes do it", "yes i'm sure",
})

CONFIRMATION_TIMEOUT = 10.0  # seconds

# ── Risk tier mapping ────────────────────────────────────────────

_RISK_TIERS = {
    # None — queries
    "table_status": RiskTier.NONE,
    "check_inventory": RiskTier.NONE,
    "help": RiskTier.NONE,
    # Standard — normal mutations
    "take_order": RiskTier.STANDARD,
    "modify_order": RiskTier.STANDARD,
    "seat_table": RiskTier.STANDARD,
    "mark_served": RiskTier.STANDARD,
    "request_bill": RiskTier.STANDARD,
    "flag_attention": RiskTier.STANDARD,
    "go_on_break": RiskTier.STANDARD,
    "end_break": RiskTier.STANDARD,
    # High — destructive
    "cancel_order": RiskTier.HIGH,
    "clear_table": RiskTier.HIGH,
}


class ConfirmationGate:
    """Gates mutating actions behind explicit confirmation."""

    def get_risk_tier(self, intent_name: str) -> RiskTier:
        return _RISK_TIERS.get(intent_name, RiskTier.STANDARD)

    def needs_confirmation(self, intent_name: str) -> bool:
        return self.get_risk_tier(intent_name) != RiskTier.NONE

    def parse_response(
        self, text: str, intent: Optional[ParsedIntent] = None,
    ) -> ConfirmationResult:
        """Parse a user response as confirm/deny/ambiguous."""
        text = text.strip().lower()

        # Check deny first (stronger signal)
        if text in DENY_PHRASES:
            return ConfirmationResult.DENIED

        # High-risk intents need stronger confirmation
        tier = RiskTier.STANDARD
        if intent:
            tier = self.get_risk_tier(intent.intent)

        if tier == RiskTier.HIGH:
            if text in HIGH_RISK_CONFIRM:
                return ConfirmationResult.CONFIRMED
            if text in CONFIRM_PHRASES:
                # Simple "yes" isn't enough for high-risk
                return ConfirmationResult.AMBIGUOUS
            if text in AMBIGUOUS_PHRASES:
                return ConfirmationResult.AMBIGUOUS
            return ConfirmationResult.AMBIGUOUS

        # Standard tier
        if text in CONFIRM_PHRASES:
            return ConfirmationResult.CONFIRMED
        if text in AMBIGUOUS_PHRASES:
            return ConfirmationResult.AMBIGUOUS

        return ConfirmationResult.AMBIGUOUS

    def format_confirmation_prompt(
        self, intent: ParsedIntent, summary: str,
    ) -> str:
        tier = self.get_risk_tier(intent.intent)
        if tier == RiskTier.HIGH:
            return f"Are you sure? {summary}. Say 'yes cancel' to confirm."
        return f"{summary}. Confirm?"

    def check_timeout(
        self, last_activity: float, now: Optional[float] = None,
    ) -> bool:
        """Returns True if confirmation has timed out."""
        if now is None:
            now = time.time()
        return (now - last_activity) > CONFIRMATION_TIMEOUT
