# Stage 12.5 — PostgreSQL Concurrency, Transaction & Locking Report

## 1. Transaction Ownership Architecture
```mermaid
flowchart TD
  Req["FastAPI Request / ThreadPool Worker"] --> Adapter["PgConnectionAdapter"]
  Adapter -->|SELECT / WITH| Ephemeral["Borrow Pool Conn -> Execute -> Release Immediately"]
  Adapter -->|BEGIN / Write / __enter__| Pin["Pin Pool Conn on threading.local()"]
  Pin -->|commit() / __exit__| Commit["conn.commit() -> Unpin to Pool"]
  Pin -->|rollback() / Exception| Rollback["conn.rollback() -> Unpin to Pool"]
```
- Read-only queries (`SELECT`, `WITH`) never pin a connection and never block SSE streams.
- Write transactions pin a single `psycopg_pool` connection per thread until `commit()`, `rollback()`, or `__exit__()`.

## 2. Concurrency & Atomicity Test Results (Independent PostgreSQL Pools)
| Race / Fault Scenario | Mechanism | Synchronization | Outcome |
|---|---|---|---|
| Duplicate active opportunity across WA numbers | Advisory lock + partial unique check | 2 independent `PostgresRepository` pools | **1 created, 1 `DuplicateOpportunityError`** |
| Concurrent sale claim on same vehicle | `threading.Barrier(2)` + `yard_cars` `LOWER(status)='available'` + `inventory_sale_claims` unique index | 2 independent `PostgresRepository` pools | **1 `pending_verification`, 1 `PgConflictError`**, `1` active claim |
| Concurrent WA account assignment (`mm1` vs `mm2`) | `SELECT ... FOR UPDATE` on `whatsapp_accounts` | 2 threads / independent pools | **1 active assignment**, consistent `whatsapp_number_assignments` |
| Notification deduplication race | `pg_advisory_xact_lock` + dedupe check | 2 threads | **1 deduped notification row** (`kind='k'`) |
| Duplicate inbound `wamid` delivery | `PRIMARY KEY (client_id, event_id)` + `ON CONFLICT DO NOTHING` | 2 pools + webhook POST | **1 `inbound_webhook_events` & 1 `messages` row** |
| Fault injection inside `with repo._connection:` | `__exit__` rollback + unpin | Exception mid-tx | **0 partial writes**, pinned conn released |
| Overlapping scheduler ticks | `pg_try_advisory_lock(918273645)` | Held by external PG session | **Overlapping tick skipped**, lock released on failure |

**Observed Deadlocks / Unexpected Failures:** `0`.
