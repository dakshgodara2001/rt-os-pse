# RT-ROS Event-Driven Architecture

## Overview

The restaurant system processes real-world signals (cameras, staff input, kitchen equipment, inventory sensors) through a unified event pipeline. Every state change in the system originates from an event. Events are immutable facts — once published, they cannot be modified.

This document defines the event taxonomy, schema, delivery guarantees, and flow topology.

---

## 1. Event Taxonomy

Events are organized into **domains** (source of truth) and **tiers** (processing priority).

### 1.1 Domains

```
┌─────────────────────────────────────────────────────────┐
│                     EVENT DOMAINS                       │
├──────────────┬──────────────────────────────────────────┤
│   Domain     │  Description                            │
├──────────────┼──────────────────────────────────────────┤
│ sensor       │  Raw signals from cameras, IoT, POS     │
│ floor        │  Table and guest lifecycle events        │
│ kitchen      │  Order preparation pipeline             │
│ staff        │  Workforce state and task routing        │
│ inventory    │  Stock levels, reorders, receiving       │
│ system       │  Engine-internal: derived, compensating  │
└──────────────┴──────────────────────────────────────────┘
```

### 1.2 Tiers

Events have a **tier** that determines processing priority and partition assignment.

| Tier | Semantics | Latency Target | Example |
|------|-----------|----------------|---------|
| `critical` | Safety, health, payment — must process immediately | < 100ms | `kitchen.fire_alarm`, `floor.medical_emergency` |
| `operational` | Core business flow — normal restaurant operations | < 500ms | `floor.table_seated`, `kitchen.order_ready` |
| `informational` | Metrics, analytics, logging — can tolerate delay | < 5s | `sensor.camera_frame_processed`, `system.snapshot_taken` |

### 1.3 Full Event Catalog

#### Sensor Domain (`sensor.*`)
Source: cameras, IoT sensors, POS terminals. These are **raw ingestion events** — they enter the system boundary and get translated into operational events by processors.

| Event Type | Tier | Description | Partition Key |
|---|---|---|---|
| `sensor.camera.occupancy_detected` | informational | Camera detects people at a table zone | `zone_id` |
| `sensor.camera.gesture_detected` | operational | Hand-raise or wave gesture recognized | `table_id` |
| `sensor.camera.spill_detected` | critical | Spill or hazard detected on floor | `zone_id` |
| `sensor.pos.payment_completed` | operational | POS terminal reports payment success | `table_id` |
| `sensor.pos.payment_failed` | operational | POS terminal reports payment failure | `table_id` |
| `sensor.temp.threshold_breach` | critical | Fridge/freezer temp out of range | `equipment_id` |
| `sensor.scale.weight_changed` | informational | Ingredient container weight changed | `item_id` |

#### Floor Domain (`floor.*`)
Source: state engine, derived from sensor events or staff commands.

| Event Type | Tier | Partition Key |
|---|---|---|
| `floor.table_seated` | operational | `table_id` |
| `floor.table_hand_raise` | operational | `table_id` |
| `floor.table_attention_resolved` | operational | `table_id` |
| `floor.table_bill_requested` | operational | `table_id` |
| `floor.table_cleaning_started` | operational | `table_id` |
| `floor.table_cleaned` | operational | `table_id` |
| `floor.table_available` | informational | `table_id` |

#### Kitchen Domain (`kitchen.*`)
Source: kitchen staff input, kitchen display system.

| Event Type | Tier | Partition Key |
|---|---|---|
| `kitchen.order_confirmed` | operational | `order_id` |
| `kitchen.order_in_progress` | operational | `order_id` |
| `kitchen.order_item_ready` | operational | `order_id` |
| `kitchen.order_ready` | operational | `order_id` |
| `kitchen.order_served` | operational | `order_id` |
| `kitchen.order_closed` | operational | `order_id` |
| `kitchen.order_cancelled` | operational | `order_id` |

#### Staff Domain (`staff.*`)
Source: staff app, badge readers, task engine.

| Event Type | Tier | Partition Key |
|---|---|---|
| `staff.clock_in` | operational | `staff_id` |
| `staff.clock_out` | operational | `staff_id` |
| `staff.break_started` | operational | `staff_id` |
| `staff.break_ended` | operational | `staff_id` |
| `staff.task_assigned` | operational | `task_id` |
| `staff.task_started` | operational | `task_id` |
| `staff.task_completed` | operational | `task_id` |
| `staff.task_cancelled` | operational | `task_id` |

#### Inventory Domain (`inventory.*`)
Source: sensors, manual counts, purchase orders.

| Event Type | Tier | Partition Key |
|---|---|---|
| `inventory.decremented` | operational | `item_id` |
| `inventory.low_stock` | operational | `item_id` |
| `inventory.out_of_stock` | critical | `item_id` |
| `inventory.reorder_placed` | operational | `item_id` |
| `inventory.restocked` | operational | `item_id` |

#### System Domain (`system.*`)
Source: engine internals. Never produced by external sources.

| Event Type | Tier | Partition Key |
|---|---|---|
| `system.entity_created` | informational | `entity_id` |
| `system.state_transition` | informational | `entity_id` |
| `system.invariant_violated` | operational | `entity_id` |
| `system.handler_failed` | operational | `event_id` |
| `system.snapshot_taken` | informational | `snapshot_id` |
| `system.compensating_action` | operational | `entity_id` |

---

## 2. Event Schema

### 2.1 Envelope (every event)

All events share a common envelope. The envelope is metadata; `payload` carries domain data.

```json
{
  "event_id":        "evt-a1b2c3d4e5f6",
  "event_type":      "kitchen.order_confirmed",
  "version":         1,
  "timestamp":       "2026-02-16T14:32:07.123Z",
  "tier":            "operational",
  "source":          "staff-app:terminal-03",
  "correlation_id":  "corr-9f8e7d6c",
  "causation_id":    "evt-f6e5d4c3b2a1",
  "idempotency_key": "idem-order-o42-confirmed-1708091527",
  "partition_key":   "order:o42",
  "payload":         { }
}
```

| Field | Type | Description |
|---|---|---|
| `event_id` | `string` | Globally unique. UUIDv7 (time-sortable). |
| `event_type` | `string` | Dot-namespaced: `{domain}.{noun}_{verb}` or `{domain}.{subsystem}.{noun}_{verb}`. |
| `version` | `int` | Schema version. Consumers must handle unknown fields (forward compat). |
| `timestamp` | `ISO-8601` | When the event occurred (wall clock at source). |
| `tier` | `enum` | `critical`, `operational`, `informational`. |
| `source` | `string` | Identifier of the producing system/device. |
| `correlation_id` | `string` | Groups all events in a single business transaction. E.g., everything from a guest sitting down to leaving traces back to one correlation. |
| `causation_id` | `string` | The `event_id` that directly caused this event. Forms a causal chain. |
| `idempotency_key` | `string` | Used for dedup. See §4. |
| `partition_key` | `string` | Determines topic partition. See §5. |
| `payload` | `object` | Domain-specific data. Schema varies by `event_type` + `version`. |

### 2.2 Domain Payload Schemas

#### `floor.table_seated`
```json
{
  "table_id":    "t-12",
  "party_size":  4,
  "seated_by":   "staff-s3"
}
```

#### `kitchen.order_confirmed`
```json
{
  "order_id":   "o-42",
  "table_id":   "t-12",
  "items": [
    { "item_id": "inv-burger", "name": "Burger", "quantity": 2, "unit_price": 12.00 },
    { "item_id": "inv-fries",  "name": "Fries",  "quantity": 2, "unit_price": 5.00 }
  ],
  "confirmed_by": "staff-s3"
}
```

#### `kitchen.order_ready`
```json
{
  "order_id":  "o-42",
  "table_id":  "t-12",
  "ready_at":  "2026-02-16T14:47:22.000Z"
}
```

#### `inventory.low_stock`
```json
{
  "item_id":        "inv-burger",
  "item_name":      "Burger Patty",
  "current_qty":    3,
  "low_threshold":  5,
  "triggered_by":   "evt-a1b2c3d4e5f6"
}
```

#### `staff.task_assigned`
```json
{
  "task_id":              "task-7a8b9c",
  "task_type":            "serve_order",
  "staff_id":             "staff-s3",
  "related_entity_type":  "order",
  "related_entity_id":    "o-42",
  "description":          "Serve order o-42 to table t-12"
}
```

#### `sensor.camera.gesture_detected`
```json
{
  "camera_id":    "cam-dining-04",
  "zone_id":      "zone-a",
  "table_id":     "t-12",
  "gesture_type": "hand_raise",
  "confidence":   0.92,
  "frame_ref":    "frame-20260216-143205-04-8821"
}
```

#### `system.compensating_action`
```json
{
  "action":          "rollback_state",
  "failed_event_id": "evt-a1b2c3d4e5f6",
  "entity_type":     "order",
  "entity_id":       "o-42",
  "restored_state":  "draft",
  "reason":          "InvariantViolation: table not seated"
}
```

### 2.3 Schema Evolution Rules

1. **New fields** — add with defaults. Existing consumers ignore unknown fields.
2. **Removing fields** — deprecate for N versions, then drop. Never remove in same version bump.
3. **Changing field types** — introduce new `event_type` + `version`, run both in parallel.
4. **Version field** — consumers register which versions they handle. Unhandled versions go to dead-letter.

---

## 3. Topic Topology

Events are published to **topics** organized by domain. Each topic maps to a logical stream.

```
Topics (Kafka-like):
  rt.sensor.camera        ← all camera events
  rt.sensor.pos           ← POS terminal events
  rt.sensor.iot           ← temp/scale/equipment
  rt.floor                ← table lifecycle
  rt.kitchen              ← order pipeline
  rt.staff                ← workforce events
  rt.inventory            ← stock events
  rt.system               ← engine internals
  rt.dlq                  ← dead-letter queue (failed processing)
```

### 3.1 Partitioning Strategy

Each topic is partitioned by the event's `partition_key`:

| Topic | Partition Key | Why |
|---|---|---|
| `rt.floor` | `table_id` | All events for a table land on same partition → ordered per table |
| `rt.kitchen` | `order_id` | All events for an order are ordered |
| `rt.staff` | `staff_id` (staff events) / `task_id` (task events) | Staff lifecycle ordered per person; task lifecycle ordered per task |
| `rt.inventory` | `item_id` | Stock changes for an item are ordered |
| `rt.sensor.*` | `zone_id` or `equipment_id` | Colocate sensor readings from same physical area |

**Key invariant**: events that must be processed in order share a partition key. Events across different partition keys have **no ordering guarantee** relative to each other.

---

## 4. Idempotency Strategy

### 4.1 The Problem

Events can be delivered more than once due to:
- Producer retries (network timeout after successful write)
- Consumer reprocessing (crash after processing but before offset commit)
- Replay from event log (operational recovery)

The system must be **exactly-once in effect** — processing the same event twice produces the same state as processing it once.

### 4.2 Idempotency Key Design

Every event carries an `idempotency_key`. The key encodes **intent**, not just identity:

```
Format: idem-{entity_type}-{entity_id}-{action}-{logical_sequence}

Examples:
  idem-order-o42-confirmed-1          order o42 confirmed (1st time)
  idem-table-t12-seated-1708091527    table t12 seated at timestamp
  idem-inv-burger-decrement-o42       burger decremented for order o42
  idem-task-7a8b-assigned-s3          task 7a8b assigned to staff s3
```

The `logical_sequence` component prevents **stale replays** — a second `order_confirmed` for `o42` would carry sequence `2`, which the idempotency check handles differently than a duplicate of sequence `1`.

### 4.3 Deduplication Mechanism

```
┌──────────────────────────────────────────────────┐
│              IDEMPOTENCY FILTER                   │
│                                                   │
│  Event arrives                                    │
│    │                                              │
│    ▼                                              │
│  Check idempotency_key in processed_keys store    │
│    │                                              │
│    ├─ Key EXISTS ──► Compare event_id             │
│    │                  │                           │
│    │                  ├─ Same event_id: exact dup  │
│    │                  │  → DROP (already applied)  │
│    │                  │                           │
│    │                  └─ Diff event_id: same key,  │
│    │                     different event           │
│    │                     → DROP + LOG warning      │
│    │                       (producer retry with    │
│    │                        new event_id)          │
│    │                                              │
│    └─ Key NOT FOUND ──► Process event             │
│                          │                        │
│                          ▼                        │
│                        Record {key, event_id,     │
│                          processed_at} in store   │
│                          │                        │
│                          ▼                        │
│                        Commit offset / ack        │
└──────────────────────────────────────────────────┘
```

### 4.4 Implementation in State Engine

The dedup store is checked **before** the event enters the handler chain:

```python
# Pseudocode — extends current EventBus.publish()
def publish(self, event: Event) -> None:
    idem_key = event.payload.get("idempotency_key") or event.idempotency_key

    if idem_key and self._dedup_store.contains(idem_key):
        self._log_duplicate(event)
        return  # silently drop

    snapshot = self._store.snapshot()
    try:
        for handler in self._handlers.get(event.event_type, []):
            handler(event)
    except Exception:
        self._store.restore(snapshot)
        raise

    if idem_key:
        self._dedup_store.record(idem_key, event.event_id)
    self.event_log.append(event)
```

### 4.5 Handler-Level Idempotency

Even without the dedup filter, handlers are designed to be **naturally idempotent** where possible:

| Pattern | Example | How |
|---|---|---|
| **State-check guard** | `order_confirmed` on already-confirmed order | Handler checks `order.state == CONFIRMED` → no-op |
| **Transition rejection** | `table_seated` on already-seated table | State machine raises `InvalidTransition` → rollback, no side effect |
| **Unique entity creation** | Task auto-created on hand-raise | `store.add()` raises `DuplicateEntity` if task ID reused → use deterministic task IDs derived from source event: `task-{source_event_id[:8]}` |

### 4.6 Dedup Store Retention

- Keys retained for **24 hours** (configurable per tier).
- Critical events: 72 hours.
- After TTL, keys are evicted. A replayed event from outside the window is treated as new — acceptable because state machines reject stale transitions anyway.

---

## 5. Ordering Guarantees

### 5.1 What Is Guaranteed

| Scope | Guarantee |
|---|---|
| **Within a partition** | Total order. Events with the same `partition_key` are processed in publish order. |
| **Within a causal chain** | The `causation_id` chain is always processable in order because derived events are published synchronously during handler execution (current design). |
| **Within a single `dispatch()` call** | All handlers for one event run sequentially. Derived events published mid-handler also complete before the next handler runs. |

### 5.2 What Is NOT Guaranteed

| Scope | Reality |
|---|---|
| **Across partitions** | No ordering. `floor.table_seated` for table A and `kitchen.order_confirmed` for table B can be processed in any order. |
| **Across topics** | No ordering. An `inventory.low_stock` event might be processed before or after the `kitchen.order_confirmed` that caused it, if they land on different topics. |
| **Wall-clock time** | Event `timestamp` reflects source time, not processing time. Clock skew across devices means timestamps are approximate. |

### 5.3 How Ordering Is Enforced

```
Producer                     Topic Partition              Consumer (State Engine)
────────                     ───────────────              ──────────────────────

dispatch("floor.table_seated",
  table_id="t12") ──────►  rt.floor / partition(t12)
                              │ offset 0
dispatch("floor.table_hand_raise",
  table_id="t12") ──────►  rt.floor / partition(t12)
                              │ offset 1
                              │
                              ▼
                           Consumer reads partition(t12)
                           sequentially:
                             offset 0 → on_seat_table()
                             offset 1 → on_hand_raise()
                                         └─► publishes task_created
                                              (synchronous, within
                                               same processing turn)
```

**Critical design choice**: The current `EventBus` processes events **synchronously and single-threaded**. A handler that publishes a derived event (e.g., `on_hand_raise` publishes `task_created`) does so within the same processing turn. This means:

1. The derived event's handlers complete before the original event is considered processed.
2. If any handler in the chain fails, the entire chain rolls back (snapshot/restore).
3. There are no out-of-order derived events.

This is correct for a single-node system. For multi-node, derived events would be published to their target topic, and ordering would be maintained by partition key.

### 5.4 Causal Ordering via `causation_id` Chain

```
evt-001  floor.table_seated        (causation_id: null)
  └─► evt-002  kitchen.order_confirmed  (causation_id: evt-001)
        ├─► evt-003  inventory.decremented   (causation_id: evt-002)
        │     └─► evt-004  inventory.low_stock   (causation_id: evt-003)
        └─► evt-005  system.state_transition  (causation_id: evt-002)
```

The `correlation_id` groups the entire chain. All events from a single guest visit share one `correlation_id`, enabling full traceability.

---

## 6. Event Flow Through the System

### 6.1 High-Level Flow

```
┌─────────────┐     ┌─────────────┐     ┌─────────────────┐     ┌──────────────┐
│   Sources    │     │   Ingress   │     │   State Engine   │     │   Outbox     │
│             │     │   Layer     │     │   (Core)         │     │              │
│ • Cameras   │────►│ • Validate  │────►│ • Dedup filter   │────►│ • Derived    │
│ • POS       │     │ • Envelope  │     │ • Handler chain  │     │   events     │
│ • Staff App │     │ • Route to  │     │ • State mutation  │     │ • Publish to │
│ • Sensors   │     │   topic     │     │ • Invariant check │     │   topics     │
│ • KDS       │     │ • Assign    │     │ • Rollback/commit │     │              │
│             │     │   idem key  │     │                   │     │              │
└─────────────┘     └─────────────┘     └─────────────────┘     └──────────────┘
                                              │
                                              ▼
                                        ┌──────────────┐
                                        │  State Store  │
                                        │  (in-memory)  │
                                        │              │
                                        │ table:{}     │
                                        │ order:{}     │
                                        │ staff:{}     │
                                        │ inventory:{} │
                                        │ task:{}      │
                                        └──────────────┘
```

### 6.2 Scenario: Guest Sits Down Through Order Served

```
TIME  SOURCE          EVENT                         STATE CHANGES
─────────────────────────────────────────────────────────────────

T0    camera          sensor.camera.occupancy_detected
                        { zone: "A", table: "t12", count: 3 }
                      ↓ (translated by sensor processor)

T1    engine          floor.table_seated
                        { table_id: "t12", party_size: 3 }
                      → Table(t12): available → seated
                      → party_size = 3

T2    camera          sensor.camera.gesture_detected
                        { table: "t12", gesture: "hand_raise" }
                      ↓ (translated)

T3    engine          floor.table_hand_raise
                        { table_id: "t12" }
                      → Table(t12): seated → needs_attention
                      → Task(task-xx): created (pending)
                      ⤷ emits: staff.task_assigned (if auto-assign enabled)

T4    staff-app       staff.task_assigned
                        { task_id: "task-xx", staff_id: "s3" }
                      → Task(task-xx): pending → assigned
                      → Staff(s3): available → busy

T5    staff-app       floor.table_attention_resolved
                        { table_id: "t12" }
                      → Table(t12): needs_attention → seated

T6    staff-app       kitchen.order_confirmed
                        { order_id: "o42", items: [...] }
                      → Order(o42): draft → confirmed
                      → Inventory(burger): qty 10 → 7
                      → Inventory(fries): qty 20 → 17
                      ⤷ (no low_stock emitted, above threshold)

T7    kitchen-display kitchen.order_in_progress
                        { order_id: "o42" }
                      → Order(o42): confirmed → in_progress

T8    kitchen-display kitchen.order_ready
                        { order_id: "o42" }
                      → Order(o42): in_progress → ready
                      → Task(task-yy): created (serve_order, pending)
                      ⤷ emits: staff.task_assigned

T9    staff-app       kitchen.order_served
                        { order_id: "o42" }
                      → Order(o42): ready → served
```

### 6.3 Scenario: Inventory Runs Low

```
T0    engine          kitchen.order_confirmed
                        { order_id: "o55", items: [{ item_id: "burger", qty: 5 }] }
                      → Order(o55): draft → confirmed
                      → Inventory(burger): qty 8 → 3  (threshold: 5)
                      → Inventory(burger): in_stock → low
                      ⤷ emits: inventory.low_stock
                                { item_id: "burger", current_qty: 3 }

T1    (derived)       inventory.low_stock
                      → (hook point: alert manager, auto-reorder system)

T2    manager-app     inventory.reorder_placed
                        { item_id: "burger" }
                      → Inventory(burger): low → reordered

T3    receiving       inventory.restocked
                        { item_id: "burger", amount: 50 }
                      → Inventory(burger): reordered → in_stock
                      → qty: 3 → 53
```

### 6.4 Scenario: Handler Failure and Rollback

```
T0    staff-app       kitchen.order_confirmed
                        { order_id: "o60" }

                      State Engine processing:
                        1. snapshot()
                        2. on_order_confirmed():
                           - check table state → TABLE IS AVAILABLE (not seated!)
                           - raise InvariantViolation
                        3. restore(snapshot)    ← rollback
                        4. raise HandlerError
                        5. emit: system.handler_failed
                             { failed_event_id: "evt-xxx",
                               reason: "InvariantViolation: table not seated" }

                      → Order(o60) state unchanged (still draft)
                      → Event NOT appended to event_log
```

---

## 7. Mapping to Current Implementation

The existing `EventBus` + `StateStore` already implements the core of this architecture. Here is how the current flat event types map to the new taxonomy:

| Current `event_type` | New `event_type` | Topic |
|---|---|---|
| `seat_table` | `floor.table_seated` | `rt.floor` |
| `table_hand_raise` | `floor.table_hand_raise` | `rt.floor` |
| `resolve_attention` | `floor.table_attention_resolved` | `rt.floor` |
| `request_bill` | `floor.table_bill_requested` | `rt.floor` |
| `start_cleaning` | `floor.table_cleaning_started` | `rt.floor` |
| `table_cleaned` | `floor.table_cleaned` | `rt.floor` |
| `order_confirmed` | `kitchen.order_confirmed` | `rt.kitchen` |
| `order_in_progress` | `kitchen.order_in_progress` | `rt.kitchen` |
| `order_ready` | `kitchen.order_ready` | `rt.kitchen` |
| `order_served` | `kitchen.order_served` | `rt.kitchen` |
| `order_closed` | `kitchen.order_closed` | `rt.kitchen` |
| `order_cancelled` | `kitchen.order_cancelled` | `rt.kitchen` |
| `staff_clock_in` | `staff.clock_in` | `rt.staff` |
| `staff_clock_out` | `staff.clock_out` | `rt.staff` |
| `staff_busy` | (derived internally) | `rt.staff` |
| `staff_free` | (derived internally) | `rt.staff` |
| `staff_break` | `staff.break_started` | `rt.staff` |
| `inventory_low` | `inventory.low_stock` | `rt.inventory` |
| `inventory_reorder` | `inventory.reorder_placed` | `rt.inventory` |
| `inventory_restock` | `inventory.restocked` | `rt.inventory` |
| `task_assign` | `staff.task_assigned` | `rt.staff` |
| `task_start` | `staff.task_started` | `rt.staff` |
| `task_complete` | `staff.task_completed` | `rt.staff` |
| `task_cancel` | `staff.task_cancelled` | `rt.staff` |
| `task_created` | `system.entity_created` | `rt.system` |

### What needs to change in code to adopt this architecture:

1. **Event envelope** — extend the `Event` dataclass with `event_id`, `version`, `correlation_id`, `causation_id`, `idempotency_key`, `partition_key`, `tier`, `source`.
2. **Idempotency filter** — add a `DedupStore` (in-memory dict with TTL) checked before handler dispatch in `EventBus.publish()`.
3. **Event type naming** — migrate from flat strings to dot-namespaced strings. Handler registration uses the new names.
4. **Deterministic derived event IDs** — auto-created tasks should derive their ID from the source event's `event_id` instead of random UUIDs, enabling natural idempotency.
5. **Correlation propagation** — `EventBus.publish()` should carry `correlation_id` from parent event to derived events automatically.

No topic infrastructure, no Kafka, no async — the single-threaded `EventBus` continues to be the processing backbone. The topic/partition model is a logical design that maps directly onto the current synchronous dispatch.
