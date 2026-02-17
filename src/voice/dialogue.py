"""Dialogue state machine for per-staff voice sessions.

Manages conversation flow: idle → processing → confirming → executing.
Handles slot filling, clarification, timeouts, and interruptions.
"""
from __future__ import annotations

import time
from dataclasses import dataclass, field
from enum import Enum
from typing import Dict, List, Optional

from .nlu import (
    NLU, ParsedIntent, DialogueContext, MUTATING_INTENTS, QUERY_INTENTS,
    REQUIRED_SLOTS, CONFIDENCE_HIGH, CONFIDENCE_LOW,
)
from .confirmation import ConfirmationGate, ConfirmationResult


class DialogueState(Enum):
    IDLE = "idle"
    LISTENING = "listening"
    PROCESSING = "processing"
    CLARIFYING = "clarifying"
    SLOT_FILLING = "slot_filling"
    CONFIRMING = "confirming"
    EXECUTING = "executing"
    RESPONDING = "responding"
    ERROR = "error"


# Cancel/interrupt phrases
CANCEL_PHRASES = frozenset({
    "cancel", "stop", "never mind", "nevermind", "forget it", "abort",
})

SESSION_TIMEOUT = 30.0
MAX_CLARIFICATION_TURNS = 3


@dataclass
class DialogueSession:
    staff_id: str
    state: DialogueState = DialogueState.IDLE
    current_intent: Optional[ParsedIntent] = None
    pending_slots: List[str] = field(default_factory=list)
    confirmation_summary: Optional[str] = None
    turn_count: int = 0
    clarification_turns: int = 0
    last_activity: float = field(default_factory=time.time)
    context: DialogueContext = field(default_factory=DialogueContext)

    def reset(self) -> None:
        self.state = DialogueState.IDLE
        self.current_intent = None
        self.pending_slots = []
        self.confirmation_summary = None
        self.turn_count = 0
        self.clarification_turns = 0
        self.last_activity = time.time()

    def is_timed_out(self, now: Optional[float] = None) -> bool:
        if now is None:
            now = time.time()
        return (now - self.last_activity) > SESSION_TIMEOUT

    def update_context(self, intent: ParsedIntent) -> None:
        recent = list(self.context.recent_intents[-4:])
        recent.append(intent.intent)
        table_id = self.context.last_table_id
        order_id = self.context.last_order_id
        if "table_id" in intent.slots:
            table_id = intent.slots["table_id"].value
        if "order_id" in intent.slots:
            order_id = intent.slots["order_id"].value
        self.context = DialogueContext(
            recent_intents=recent,
            last_table_id=table_id,
            last_order_id=order_id,
        )


@dataclass
class DialogueResponse:
    """What the voice assistant says back + next expected action."""
    message: str
    state: DialogueState
    intent: Optional[ParsedIntent] = None
    action: Optional[str] = None  # "confirm", "clarify", "execute", "error", "query"


class DialogueManager:
    """Manages dialogue sessions for all staff members."""

    def __init__(self, nlu: Optional[NLU] = None) -> None:
        self.nlu = nlu or NLU()
        self.confirmation_gate = ConfirmationGate()
        self._sessions: Dict[str, DialogueSession] = {}

    def get_session(self, staff_id: str) -> DialogueSession:
        if staff_id not in self._sessions:
            self._sessions[staff_id] = DialogueSession(staff_id=staff_id)
        session = self._sessions[staff_id]
        # Check timeout
        if session.is_timed_out():
            session.reset()
        return session

    def process_utterance(self, staff_id: str, transcript: str) -> DialogueResponse:
        """Main entry point: staff says something → dialogue response."""
        session = self.get_session(staff_id)
        session.last_activity = time.time()
        session.turn_count += 1

        text = transcript.strip().lower()

        # Global interrupt: cancel at any state
        if self._is_cancel(text):
            return self._handle_cancel(session)

        # Route based on current state
        if session.state == DialogueState.CONFIRMING:
            return self._handle_confirmation_response(session, text)
        elif session.state == DialogueState.SLOT_FILLING:
            return self._handle_slot_response(session, transcript)
        elif session.state == DialogueState.CLARIFYING:
            return self._handle_clarification_response(session, transcript)
        else:
            # IDLE, LISTENING, RESPONDING, ERROR → parse fresh
            return self._handle_new_utterance(session, staff_id, transcript)

    def _is_cancel(self, text: str) -> bool:
        return text.strip().lower() in CANCEL_PHRASES

    def _handle_cancel(self, session: DialogueSession) -> DialogueResponse:
        was_executing = session.state == DialogueState.EXECUTING
        session.reset()
        if was_executing:
            return DialogueResponse(
                message="Action was already dispatched. Say 'cancel order' if you need to undo it.",
                state=DialogueState.IDLE,
            )
        return DialogueResponse(
            message="Cancelled.",
            state=DialogueState.IDLE,
        )

    def _handle_new_utterance(
        self, session: DialogueSession, staff_id: str, transcript: str,
    ) -> DialogueResponse:
        intent = self.nlu.parse(transcript, staff_id, session.context)
        session.current_intent = intent
        session.update_context(intent)

        # Low confidence → can't understand
        if intent.confidence < CONFIDENCE_LOW:
            session.state = DialogueState.ERROR
            msg = "Sorry, I didn't catch that. Could you repeat?"
            session.reset()
            return DialogueResponse(message=msg, state=DialogueState.IDLE)

        # Ambiguous → clarify
        if intent.confidence < CONFIDENCE_HIGH:
            session.state = DialogueState.CLARIFYING
            session.clarification_turns = 1
            summary = self._summarize_intent(intent)
            return DialogueResponse(
                message=f"Did you mean {summary}?",
                state=DialogueState.CLARIFYING,
                intent=intent,
                action="clarify",
            )

        # Check for missing required slots
        required = REQUIRED_SLOTS.get(intent.intent, [])
        missing = [s for s in required if s not in intent.slots]
        if missing:
            session.state = DialogueState.SLOT_FILLING
            session.pending_slots = missing
            prompt = self._slot_prompt(missing[0])
            return DialogueResponse(
                message=prompt,
                state=DialogueState.SLOT_FILLING,
                intent=intent,
                action="clarify",
            )

        # Query intents → execute immediately (no confirmation)
        if intent.intent in QUERY_INTENTS:
            session.state = DialogueState.IDLE
            return DialogueResponse(
                message="",  # handlers will fill the actual response
                state=DialogueState.IDLE,
                intent=intent,
                action="query",
            )

        # Mutating intent → confirmation
        return self._request_confirmation(session, intent)

    def _handle_confirmation_response(
        self, session: DialogueSession, text: str,
    ) -> DialogueResponse:
        result = self.confirmation_gate.parse_response(text, session.current_intent)

        if result == ConfirmationResult.CONFIRMED:
            session.state = DialogueState.EXECUTING
            intent = session.current_intent
            return DialogueResponse(
                message="",
                state=DialogueState.EXECUTING,
                intent=intent,
                action="execute",
            )
        elif result == ConfirmationResult.DENIED:
            session.reset()
            return DialogueResponse(
                message="Cancelled.",
                state=DialogueState.IDLE,
            )
        else:  # AMBIGUOUS
            summary = self._summarize_intent(session.current_intent)
            return DialogueResponse(
                message=f"Just to be sure \u2014 {summary}?",
                state=DialogueState.CONFIRMING,
                intent=session.current_intent,
                action="confirm",
            )

    def _handle_slot_response(
        self, session: DialogueSession, transcript: str,
    ) -> DialogueResponse:
        if not session.pending_slots or not session.current_intent:
            session.reset()
            return DialogueResponse(message="Let's start over.", state=DialogueState.IDLE)

        slot_name = session.pending_slots[0]
        slot_value = self._extract_slot_from_response(slot_name, transcript)

        if slot_value is None:
            session.clarification_turns += 1
            if session.clarification_turns >= MAX_CLARIFICATION_TURNS:
                session.reset()
                return DialogueResponse(
                    message="Let's start over. What do you need?",
                    state=DialogueState.IDLE,
                )
            prompt = self._slot_prompt(slot_name)
            return DialogueResponse(
                message=prompt,
                state=DialogueState.SLOT_FILLING,
                intent=session.current_intent,
                action="clarify",
            )

        # Fill the slot
        from .nlu import Slot
        new_slots = dict(session.current_intent.slots)
        new_slots[slot_name] = slot_value
        session.current_intent = ParsedIntent(
            intent=session.current_intent.intent,
            slots=new_slots,
            confidence=session.current_intent.confidence,
            transcript=session.current_intent.transcript,
            ambiguous_slots=session.current_intent.ambiguous_slots,
            alternatives=session.current_intent.alternatives,
        )
        session.pending_slots = session.pending_slots[1:]

        # More slots needed?
        if session.pending_slots:
            prompt = self._slot_prompt(session.pending_slots[0])
            return DialogueResponse(
                message=prompt,
                state=DialogueState.SLOT_FILLING,
                intent=session.current_intent,
                action="clarify",
            )

        # All slots filled → query or confirm
        if session.current_intent.intent in QUERY_INTENTS:
            session.state = DialogueState.IDLE
            return DialogueResponse(
                message="",
                state=DialogueState.IDLE,
                intent=session.current_intent,
                action="query",
            )

        return self._request_confirmation(session, session.current_intent)

    def _handle_clarification_response(
        self, session: DialogueSession, transcript: str,
    ) -> DialogueResponse:
        session.clarification_turns += 1
        if session.clarification_turns > MAX_CLARIFICATION_TURNS:
            session.reset()
            return DialogueResponse(
                message="Let's start over. What do you need?",
                state=DialogueState.IDLE,
            )

        text_lower = transcript.strip().lower()
        # "yes" confirms the clarification
        if text_lower in ("yes", "yeah", "yep", "correct", "that's right", "right"):
            intent = session.current_intent
            if not intent:
                session.reset()
                return DialogueResponse(
                    message="Let's start over.", state=DialogueState.IDLE,
                )
            # Check missing slots
            required = REQUIRED_SLOTS.get(intent.intent, [])
            missing = [s for s in required if s not in intent.slots]
            if missing:
                session.state = DialogueState.SLOT_FILLING
                session.pending_slots = missing
                prompt = self._slot_prompt(missing[0])
                return DialogueResponse(
                    message=prompt,
                    state=DialogueState.SLOT_FILLING,
                    intent=intent,
                    action="clarify",
                )
            if intent.intent in QUERY_INTENTS:
                session.state = DialogueState.IDLE
                return DialogueResponse(
                    message="",
                    state=DialogueState.IDLE,
                    intent=intent,
                    action="query",
                )
            return self._request_confirmation(session, intent)
        else:
            # Re-parse the new utterance
            return self._handle_new_utterance(session, session.staff_id, transcript)

    def _request_confirmation(
        self, session: DialogueSession, intent: ParsedIntent,
    ) -> DialogueResponse:
        session.state = DialogueState.CONFIRMING
        summary = self._summarize_intent(intent)
        tier = self.confirmation_gate.get_risk_tier(intent.intent)

        from .confirmation import RiskTier
        if tier == RiskTier.HIGH:
            msg = f"Are you sure? {summary}. Say 'yes cancel' to confirm."
        else:
            msg = f"{summary}. Confirm?"
        session.confirmation_summary = msg

        return DialogueResponse(
            message=msg,
            state=DialogueState.CONFIRMING,
            intent=intent,
            action="confirm",
        )

    def _summarize_intent(self, intent: ParsedIntent) -> str:
        """Build a human-readable summary of an intent."""
        slots = intent.slots
        table_str = ""
        if "table_id" in slots:
            tid = slots["table_id"].value
            # Convert t5 → Table 5
            num = tid[1:] if tid.startswith("t") else tid
            table_str = f"table {num}"

        if intent.intent == "take_order":
            items_str = self._format_items(slots.get("items"))
            if table_str and items_str:
                return f"{table_str}: {items_str}"
            elif table_str:
                return f"take an order for {table_str}"
            return "take an order"

        if intent.intent == "modify_order":
            items_str = self._format_items(slots.get("items"))
            if items_str and table_str:
                return f"modify order for {table_str}: {items_str}"
            return f"modify order for {table_str}" if table_str else "modify an order"

        if intent.intent == "cancel_order":
            return f"cancel the order for {table_str}" if table_str else "cancel an order"

        if intent.intent == "mark_served":
            return f"{table_str} is served" if table_str else "mark order as served"

        if intent.intent == "request_bill":
            return f"bill for {table_str}" if table_str else "request a bill"

        if intent.intent == "seat_table":
            ps = slots.get("party_size")
            ps_str = f"{ps.value} guests" if ps else "guests"
            return f"seat {ps_str} at {table_str}" if table_str else f"seat {ps_str}"

        if intent.intent == "clear_table":
            return f"clear {table_str}" if table_str else "clear a table"

        if intent.intent == "flag_attention":
            return f"{table_str} needs attention" if table_str else "flag a table"

        if intent.intent == "go_on_break":
            return "go on break"

        if intent.intent == "end_break":
            return "end break"

        if intent.intent == "table_status":
            return f"check status of {table_str}" if table_str else "check table status"

        if intent.intent == "check_inventory":
            item = slots.get("item_name")
            return f"check {item.value} inventory" if item else "check inventory"

        if intent.intent == "help":
            return "show help"

        return intent.intent

    def _format_items(self, items_slot) -> str:
        if not items_slot:
            return ""
        items = items_slot.value
        parts = []
        for item in items:
            qty = item["quantity"]
            name = item["name"]
            parts.append(f"{qty} {name}" if qty > 1 else name)
        return ", ".join(parts)

    def _slot_prompt(self, slot_name: str) -> str:
        prompts = {
            "table_id": "Which table?",
            "party_size": "How many guests?",
            "items": "What items?",
            "item_name": "Which item?",
        }
        return prompts.get(slot_name, f"What is the {slot_name}?")

    def _extract_slot_from_response(self, slot_name: str, transcript: str):
        from .nlu import _extract_table_id, _extract_party_size, _extract_items, _extract_item_name, Slot
        if slot_name == "table_id":
            slot = _extract_table_id(transcript)
            if slot:
                return slot
            # Try bare number
            m = re.search(r'\b(\d+)\b', transcript)
            if m:
                return Slot("table_id", f"t{m.group(1)}", m.group(0), 0.80)
            return None
        elif slot_name == "party_size":
            slot = _extract_party_size(transcript)
            if slot:
                return slot
            m = re.search(r'\b(\d+)\b', transcript)
            if m:
                return Slot("party_size", int(m.group(1)), m.group(0), 0.80)
            return None
        elif slot_name == "items":
            return _extract_items(transcript)
        elif slot_name == "item_name":
            return _extract_item_name(transcript)
        return None


# Need re for _extract_slot_from_response
import re
