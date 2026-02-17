"""Voice handlers — bridges confirmed intents to engine events.

Maps voice intents to EventBus dispatches. Also handles query intents
by reading from the state store and formatting responses.
"""
from __future__ import annotations

import uuid
from typing import Optional

from src.core.event_bus import Event, EventBus
from src.core.state_store import StateStore
from src.core.exceptions import (
    EntityNotFound, InvalidTransition, InsufficientStock, HandlerError,
)
from src.entities.order import Order, OrderState
from src.entities.table import Table
from src.entities.staff import Staff

from .nlu import ParsedIntent, MUTATING_INTENTS, QUERY_INTENTS
from .dialogue import DialogueManager, DialogueResponse, DialogueState
from .privacy import PrivacyFilter
from .confirmation import RiskTier


class VoiceError:
    """Structured voice error with user-friendly message."""
    ASR_FAILURE = "asr_failure"
    INTENT_UNKNOWN = "intent_unknown"
    SLOT_MISSING = "slot_missing"
    ENTITY_NOT_FOUND = "entity_not_found"
    INVALID_STATE = "invalid_state"
    INSUFFICIENT_STOCK = "insufficient_stock"
    STAFF_NOT_AUTHORIZED = "staff_not_auth"
    CONFIRMATION_TIMEOUT = "confirm_timeout"
    MAX_RETRIES = "max_retries"
    ENGINE_ERROR = "engine_error"


_ERROR_MESSAGES = {
    VoiceError.ASR_FAILURE: "Didn't catch that. Try again?",
    VoiceError.INTENT_UNKNOWN: "Not sure what you need. Try 'take order for table 5'.",
    VoiceError.SLOT_MISSING: "Missing information.",
    VoiceError.ENTITY_NOT_FOUND: "That doesn't exist. Please check and try again.",
    VoiceError.INVALID_STATE: "Can't do that right now.",
    VoiceError.INSUFFICIENT_STOCK: "Insufficient stock.",
    VoiceError.STAFF_NOT_AUTHORIZED: "That needs a manager.",
    VoiceError.CONFIRMATION_TIMEOUT: "No confirmation received. Cancelled.",
    VoiceError.MAX_RETRIES: "Let's start over. What do you need?",
    VoiceError.ENGINE_ERROR: "Something went wrong. Try again or do it manually.",
}


class VoiceAssistant:
    """Top-level voice assistant that wires dialogue → engine events."""

    def __init__(
        self,
        bus: EventBus,
        store: StateStore,
        dialogue: Optional[DialogueManager] = None,
        privacy: Optional[PrivacyFilter] = None,
    ) -> None:
        self.bus = bus
        self.store = store
        self.dialogue = dialogue or DialogueManager()
        self.privacy = privacy or PrivacyFilter()

    def handle_transcript(self, staff_id: str, transcript: str) -> str:
        """Process a raw transcript from ASR → return response text."""
        # Redact PII before any processing
        clean = self.privacy.redact(transcript)

        response = self.dialogue.process_utterance(staff_id, clean)

        if response.action == "execute" and response.intent:
            return self._execute_intent(staff_id, response.intent)

        if response.action == "query" and response.intent:
            return self._handle_query(staff_id, response.intent)

        # For confirm/clarify/error states, return the dialogue message
        return response.message

    def _execute_intent(self, staff_id: str, intent: ParsedIntent) -> str:
        """Dispatch a confirmed mutating intent to the engine."""
        try:
            result = _dispatch_intent(self.bus, self.store, staff_id, intent)
            # Log audit entry
            session = self.dialogue.get_session(staff_id)
            self.privacy.create_audit_entry(
                staff_id=staff_id,
                intent_name=intent.intent,
                slots=intent.slots,
                session_id=f"session-{staff_id}",
            )
            # Emit voice_command_logged event
            table_id = intent.slots.get("table_id")
            self.bus.publish(Event(
                event_type="voice_command_logged",
                payload={
                    "staff_id": staff_id,
                    "intent": intent.intent,
                    "table_id": table_id.value if table_id else None,
                },
            ))
            session.reset()
            return result
        except EntityNotFound as exc:
            session = self.dialogue.get_session(staff_id)
            session.reset()
            return f"Not found: {exc}"
        except InvalidTransition as exc:
            session = self.dialogue.get_session(staff_id)
            session.reset()
            return f"Can't do that: {exc}"
        except InsufficientStock as exc:
            session = self.dialogue.get_session(staff_id)
            session.reset()
            alt_str = ""
            if exc.alternatives:
                names = [a["name"] for a in exc.alternatives]
                alt_str = f" {', '.join(names)} available."
            return (
                f"Only {exc.available} {exc.item_name} left.{alt_str} "
                f"Want to substitute?"
            )
        except (HandlerError, Exception) as exc:
            session = self.dialogue.get_session(staff_id)
            session.reset()
            return _ERROR_MESSAGES[VoiceError.ENGINE_ERROR]

    def _handle_query(self, staff_id: str, intent: ParsedIntent) -> str:
        """Handle query intents by reading from state store."""
        try:
            return _handle_query(self.store, intent)
        except EntityNotFound as exc:
            return f"Not found: {exc}"
        except Exception:
            return _ERROR_MESSAGES[VoiceError.ENGINE_ERROR]


def _dispatch_intent(
    bus: EventBus, store: StateStore, staff_id: str, intent: ParsedIntent,
) -> str:
    """Map confirmed intent → engine event(s). Returns success message."""
    slots = intent.slots

    if intent.intent == "take_order":
        table_id = slots["table_id"].value
        items = slots["items"].value
        order_id = f"order-{uuid.uuid4().hex[:8]}"
        order = Order(order_id, table_id)
        for item in items:
            order.add_item(
                item_id=item["name"],
                name=item["name"],
                quantity=item["quantity"],
                price=0.0,
            )
        store.add("order", order_id, order)
        bus.publish(Event(
            event_type="order_confirmed",
            payload={"order_id": order_id},
        ))
        return f"Order placed for table {table_id[1:] if table_id.startswith('t') else table_id}."

    if intent.intent == "cancel_order":
        table_id = slots["table_id"].value
        # Find active order for this table
        order_id = _find_order_for_table(store, table_id)
        if not order_id:
            return f"No active order for table {table_id}."
        bus.publish(Event(
            event_type="order_cancelled",
            payload={"order_id": order_id},
        ))
        return f"Order cancelled for table {table_id[1:] if table_id.startswith('t') else table_id}."

    if intent.intent == "mark_served":
        table_id = slots["table_id"].value
        order_id = _find_order_for_table(store, table_id, states={OrderState.READY})
        if not order_id:
            return f"No ready order for table {table_id}."
        bus.publish(Event(
            event_type="order_served",
            payload={"order_id": order_id},
        ))
        return f"Order served for table {table_id[1:] if table_id.startswith('t') else table_id}."

    if intent.intent == "request_bill":
        table_id = slots["table_id"].value
        bus.publish(Event(
            event_type="request_bill",
            payload={"table_id": table_id},
        ))
        return f"Bill requested for table {table_id[1:] if table_id.startswith('t') else table_id}."

    if intent.intent == "seat_table":
        table_id = slots["table_id"].value
        party_size = slots["party_size"].value
        bus.publish(Event(
            event_type="seat_table",
            payload={"table_id": table_id, "party_size": party_size},
        ))
        return f"Seated {party_size} at table {table_id[1:] if table_id.startswith('t') else table_id}."

    if intent.intent == "clear_table":
        table_id = slots["table_id"].value
        bus.publish(Event(
            event_type="start_cleaning",
            payload={"table_id": table_id},
        ))
        return f"Table {table_id[1:] if table_id.startswith('t') else table_id} marked for cleaning."

    if intent.intent == "flag_attention":
        table_id = slots["table_id"].value
        bus.publish(Event(
            event_type="table_hand_raise",
            payload={"table_id": table_id},
        ))
        return f"Table {table_id[1:] if table_id.startswith('t') else table_id} flagged for attention."

    if intent.intent == "go_on_break":
        bus.publish(Event(
            event_type="staff_break",
            payload={"staff_id": staff_id},
        ))
        return "Break started."

    if intent.intent == "end_break":
        bus.publish(Event(
            event_type="staff_free",
            payload={"staff_id": staff_id},
        ))
        return "Welcome back."

    if intent.intent == "modify_order":
        table_id = slots["table_id"].value
        items = slots["items"].value
        order_id = _find_order_for_table(
            store, table_id, states={OrderState.DRAFT},
        )
        if not order_id:
            return f"No draft order for table {table_id} to modify."
        order: Order = store.get("order", order_id)
        for item in items:
            order.add_item(
                item_id=item["name"],
                name=item["name"],
                quantity=item["quantity"],
                price=0.0,
            )
        return f"Order modified for table {table_id[1:] if table_id.startswith('t') else table_id}."

    return "Action not recognized."


def _handle_query(store: StateStore, intent: ParsedIntent) -> str:
    """Handle query intents by reading state."""
    if intent.intent == "table_status":
        table_id = intent.slots["table_id"].value
        table: Table = store.get("table", table_id)
        return f"Table {table_id[1:] if table_id.startswith('t') else table_id} is {table.state.value}."

    if intent.intent == "check_inventory":
        item_name = intent.slots["item_name"].value
        # Search by name across inventory
        all_inv = store.get_all("inventory")
        for inv in all_inv.values():
            if inv.name.lower() == item_name.lower() or inv.id.lower() == item_name.lower():
                return f"{inv.name}: {inv.available} available ({inv.quantity} total, {inv.reserved} reserved)."
        return f"No inventory record for '{item_name}'."

    if intent.intent == "help":
        return (
            "I can help with: take order, cancel order, seat table, "
            "clear table, mark served, request bill, check inventory, "
            "go on break, end break."
        )

    return "Query not recognized."


def _find_order_for_table(
    store: StateStore,
    table_id: str,
    states: Optional[set] = None,
) -> Optional[str]:
    """Find an active order for a given table."""
    if states is None:
        states = {
            OrderState.DRAFT, OrderState.CONFIRMED,
            OrderState.IN_PROGRESS, OrderState.READY,
        }
    all_orders = store.get_all("order")
    for oid, order in all_orders.items():
        if order.table_id == table_id and order.state in states:
            return oid
    return None


def register_voice_handlers(bus: EventBus, store: StateStore) -> VoiceAssistant:
    """Create and return a VoiceAssistant. No event subscriptions needed —
    voice is driven by handle_transcript(), not by events."""
    assistant = VoiceAssistant(bus, store)
    return assistant
