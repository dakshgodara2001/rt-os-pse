"""Intent extraction and slot filling for voice commands.

Rule-based NLU: pattern matching + keyword extraction + fuzzy tolerance.
No ML — deterministic, testable, auditable.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional


@dataclass(frozen=True)
class Slot:
    name: str           # e.g. "table_id", "party_size"
    value: Any          # extracted value
    raw_text: str       # original text fragment
    confidence: float   # 0.0–1.0


@dataclass(frozen=True)
class ParsedIntent:
    intent: str                         # intent name from taxonomy
    slots: Dict[str, Slot]              # filled slots
    confidence: float                   # overall parse confidence
    transcript: str                     # original transcript
    ambiguous_slots: List[str] = field(default_factory=list)
    alternatives: List[str] = field(default_factory=list)


@dataclass(frozen=True)
class DialogueContext:
    """Recent dialogue history for context-aware parsing."""
    recent_intents: List[str] = field(default_factory=list)
    last_table_id: Optional[str] = None
    last_order_id: Optional[str] = None
    pending_slots: List[str] = field(default_factory=list)


# ── Intent taxonomy ──────────────────────────────────────────────

MUTATING_INTENTS = frozenset({
    "take_order", "modify_order", "cancel_order", "mark_served",
    "request_bill", "seat_table", "clear_table", "flag_attention",
    "go_on_break", "end_break",
})

QUERY_INTENTS = frozenset({
    "table_status", "check_inventory", "help",
})

ALL_INTENTS = MUTATING_INTENTS | QUERY_INTENTS

# Required slots per intent
REQUIRED_SLOTS: Dict[str, List[str]] = {
    "take_order": ["table_id", "items"],
    "modify_order": ["table_id", "items"],
    "cancel_order": ["table_id"],
    "mark_served": ["table_id"],
    "request_bill": ["table_id"],
    "table_status": ["table_id"],
    "seat_table": ["table_id", "party_size"],
    "clear_table": ["table_id"],
    "flag_attention": ["table_id"],
    "check_inventory": ["item_name"],
    "go_on_break": [],
    "end_break": [],
    "help": [],
}

# ── Confidence thresholds ────────────────────────────────────────

CONFIDENCE_HIGH = 0.7
CONFIDENCE_LOW = 0.4

# ── Pattern definitions ──────────────────────────────────────────

# Intent patterns: list of (pattern, intent, base_confidence)
_INTENT_PATTERNS: List[tuple] = [
    # take_order
    (r"\b(?:take|place|new)\s+(?:an?\s+)?order\b", "take_order", 0.85),
    (r"\border\b.*\bfor\s+table\b", "take_order", 0.80),
    (r"\btable\s+\d+.*(?:burger|coke|salad|salmon|fries|steak|soup|pizza|pasta|chicken|trout|water|beer|wine|sandwich|dessert)", "take_order", 0.75),
    (r"(?:burger|coke|salad|salmon|fries|steak|soup|pizza|pasta|chicken|trout|water|beer|wine|sandwich|dessert).*\bfor\s+table\s+\d+", "take_order", 0.75),
    (r"(?:\d+|a|an|two|three|four|five)\s+(?:burger|coke|salad|salmon|fries|steak|soup|pizza|pasta|chicken|trout|water|beer|wine|sandwich|dessert)s?\b.*\btable\s+\d+", "take_order", 0.80),
    # modify_order
    (r"\b(?:add|remove|change|modify|update)\b.*\b(?:order|table)\b", "modify_order", 0.80),
    (r"\badd\s+(?:a\s+)?(?:side\s+)?", "modify_order", 0.70),
    # cancel_order
    (r"\bcancel\b.*\b(?:order|table)\b", "cancel_order", 0.85),
    (r"\bcancel\b", "cancel_order", 0.60),
    # mark_served
    (r"\b(?:served|delivered)\b", "mark_served", 0.80),
    (r"\btable\s+\d+\s+is\s+served\b", "mark_served", 0.90),
    # request_bill
    (r"\bbill\b.*\btable\b", "request_bill", 0.85),
    (r"\bbill\s+for\b", "request_bill", 0.85),
    (r"\bcheck\s+(?:for|please)\b", "request_bill", 0.65),
    # table_status
    (r"\bstatus\b.*\btable\b", "table_status", 0.85),
    (r"\bwhat(?:'s|\s+is)\b.*\btable\b", "table_status", 0.80),
    (r"\bhow(?:'s|\s+is)\b.*\btable\b", "table_status", 0.80),
    # seat_table
    (r"\bseat\b.*\btable\b", "seat_table", 0.85),
    (r"\bseat\s+\d+\b", "seat_table", 0.75),
    (r"\btable\s+\d+.*\bseat\b", "seat_table", 0.75),
    # clear_table
    (r"\bclear\b.*\btable\b", "clear_table", 0.85),
    (r"\btable\s+\d+\s+is\s+clear\b", "clear_table", 0.90),
    (r"\bclean\b.*\btable\b", "clear_table", 0.75),
    # flag_attention
    (r"\bneeds?\s+(?:help|attention)\b", "flag_attention", 0.85),
    (r"\bflag\b.*\btable\b", "flag_attention", 0.80),
    # check_inventory
    (r"\bhow\s+(?:much|many)\b.*\bhave\b", "check_inventory", 0.85),
    (r"\bcheck\s+(?:inventory|stock)\b", "check_inventory", 0.85),
    (r"\binventory\b.*\bcheck\b", "check_inventory", 0.80),
    # go_on_break
    (r"\b(?:going\s+on|take\s+a|on)\s+break\b", "go_on_break", 0.90),
    (r"\bi'?m\s+(?:going\s+on\s+)?break\b", "go_on_break", 0.85),
    # end_break
    (r"\bi'?m\s+back\b", "end_break", 0.85),
    (r"\bback\s+from\s+break\b", "end_break", 0.90),
    (r"\bend\s+break\b", "end_break", 0.85),
    # help
    (r"\bwhat\s+can\s+i\s+do\b", "help", 0.90),
    (r"\bhelp\b", "help", 0.80),
]

# ── Levenshtein helper ───────────────────────────────────────────

def _levenshtein(a: str, b: str) -> int:
    if len(a) < len(b):
        return _levenshtein(b, a)
    if not b:
        return len(a)
    prev = list(range(len(b) + 1))
    for i, ca in enumerate(a):
        curr = [i + 1]
        for j, cb in enumerate(b):
            cost = 0 if ca == cb else 1
            curr.append(min(curr[j] + 1, prev[j + 1] + 1, prev[j] + cost))
        prev = curr
    return prev[-1]


def _fuzzy_match(word: str, target: str, max_dist: int = 2) -> bool:
    return _levenshtein(word.lower(), target.lower()) <= max_dist


# ── Slot extractors ──────────────────────────────────────────────

def _extract_table_id(text: str) -> Optional[Slot]:
    m = re.search(r'\btable\s+(\d+)', text, re.IGNORECASE)
    if m:
        return Slot("table_id", f"t{m.group(1)}", m.group(0), 0.95)
    # Just a number after certain keywords
    m = re.search(r'\b(?:for|on|at)\s+(\d+)\b', text, re.IGNORECASE)
    if m:
        return Slot("table_id", f"t{m.group(1)}", m.group(0), 0.70)
    return None


def _extract_party_size(text: str) -> Optional[Slot]:
    m = re.search(r'\bseat\s+(\d+)', text, re.IGNORECASE)
    if m:
        return Slot("party_size", int(m.group(1)), m.group(0), 0.90)
    m = re.search(r'(\d+)\s+(?:people|guests?|persons?|party)', text, re.IGNORECASE)
    if m:
        return Slot("party_size", int(m.group(1)), m.group(0), 0.90)
    m = re.search(r'\bparty\s+(?:of\s+)?(\d+)', text, re.IGNORECASE)
    if m:
        return Slot("party_size", int(m.group(1)), m.group(0), 0.90)
    # "seat X at table Y" pattern
    m = re.search(r'\bseat\s+(\d+)\s+at\b', text, re.IGNORECASE)
    if m:
        return Slot("party_size", int(m.group(1)), m.group(0), 0.85)
    return None


# Common menu items for fuzzy matching
KNOWN_ITEMS = [
    "burger", "coke", "salad", "salmon", "fries", "steak", "soup",
    "pizza", "pasta", "chicken", "trout", "water", "beer", "wine",
    "sandwich", "dessert",
]

# Number words
_NUMBER_WORDS = {
    "a": 1, "an": 1, "one": 1, "two": 2, "three": 3, "four": 4,
    "five": 5, "six": 6, "seven": 7, "eight": 8, "nine": 9, "ten": 10,
}


def _extract_items(text: str) -> Optional[Slot]:
    """Extract food/drink items with quantities from transcript."""
    items: List[Dict[str, Any]] = []
    text_lower = text.lower()

    # Pattern: "N item" or "number-word item" (e.g., "two burgers", "a coke")
    # Split on "and" / commas first
    parts = re.split(r'\band\b|,', text_lower)

    for part in parts:
        part = part.strip()
        if not part:
            continue

        # Try "quantity item" pattern
        m = re.match(r'(\d+|a|an|one|two|three|four|five|six|seven|eight|nine|ten)\s+(.+)', part)
        if m:
            qty_str, item_text = m.group(1), m.group(2).strip()
            qty = _NUMBER_WORDS.get(qty_str, None)
            if qty is None:
                try:
                    qty = int(qty_str)
                except ValueError:
                    qty = 1
            item_name = _match_item(item_text)
            if item_name:
                items.append({"name": item_name, "quantity": qty})
                continue

        # Try just an item name
        item_name = _match_item(part)
        if item_name:
            items.append({"name": item_name, "quantity": 1})

    if items:
        return Slot("items", items, text, 0.80)
    return None


def _match_item(text: str) -> Optional[str]:
    """Match text against known items with fuzzy tolerance."""
    text = text.strip().rstrip("s")  # simple depluralize
    for item in KNOWN_ITEMS:
        if _fuzzy_match(text, item, max_dist=2):
            return item
    return None


def _extract_item_name(text: str) -> Optional[Slot]:
    """Extract a single item name for inventory checks."""
    text_lower = text.lower()
    # Exact substring match first
    for item in KNOWN_ITEMS:
        if item in text_lower:
            return Slot("item_name", item, item, 0.90)
    # Fuzzy match individual words — pick closest match
    for word in text_lower.split():
        word = word.strip("?.,!")
        best_item = None
        best_dist = 3  # max_dist + 1
        for item in KNOWN_ITEMS:
            dist = _levenshtein(word.lower(), item.lower())
            if dist <= 2 and dist < best_dist:
                best_dist = dist
                best_item = item
        if best_item is not None:
            return Slot("item_name", best_item, word, 0.75)
    return None


# ── NLU class ────────────────────────────────────────────────────

class NLU:
    """Rule-based intent parser.

    No ML — pattern matching + keyword extraction.
    Handles noisy ASR: missing words, wrong homophones, partial utterances.
    When unsure, returns low confidence + alternatives rather than guessing.
    """

    def parse(
        self,
        transcript: str,
        staff_id: str,
        context: Optional[DialogueContext] = None,
    ) -> ParsedIntent:
        if context is None:
            context = DialogueContext()

        text = transcript.strip()
        if not text:
            return ParsedIntent(
                intent="unknown",
                slots={},
                confidence=0.0,
                transcript=transcript,
            )

        text_lower = text.lower()

        # Score all intent patterns
        intent_scores: Dict[str, float] = {}
        for pattern, intent, base_conf in _INTENT_PATTERNS:
            if re.search(pattern, text_lower):
                current = intent_scores.get(intent, 0.0)
                intent_scores[intent] = max(current, base_conf)

        if not intent_scores:
            return ParsedIntent(
                intent="unknown",
                slots={},
                confidence=0.1,
                transcript=transcript,
            )

        # Pick best intent
        sorted_intents = sorted(intent_scores.items(), key=lambda x: x[1], reverse=True)
        best_intent, best_conf = sorted_intents[0]
        alternatives = [i for i, _ in sorted_intents[1:]]

        # Extract slots
        slots: Dict[str, Slot] = {}
        ambiguous: List[str] = []

        table_slot = _extract_table_id(text)
        if table_slot:
            slots["table_id"] = table_slot
        elif context.last_table_id and "table_id" in REQUIRED_SLOTS.get(best_intent, []):
            # Use context for table_id if missing
            slots["table_id"] = Slot(
                "table_id", context.last_table_id, "(from context)", 0.60,
            )
            ambiguous.append("table_id")

        if best_intent == "seat_table":
            ps = _extract_party_size(text)
            if ps:
                slots["party_size"] = ps

        if best_intent in ("take_order", "modify_order"):
            items_slot = _extract_items(text)
            if items_slot:
                slots["items"] = items_slot

        if best_intent == "check_inventory":
            item_slot = _extract_item_name(text)
            if item_slot:
                slots["item_name"] = item_slot

        # Check for missing required slots
        required = REQUIRED_SLOTS.get(best_intent, [])
        missing = [s for s in required if s not in slots]

        # Adjust confidence based on slot completeness
        if missing:
            best_conf *= 0.7  # penalize missing slots

        return ParsedIntent(
            intent=best_intent,
            slots=slots,
            confidence=round(best_conf, 2),
            transcript=transcript,
            ambiguous_slots=ambiguous,
            alternatives=alternatives,
        )
