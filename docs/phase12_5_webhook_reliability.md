# Stage 12.5 — Durable Webhook Reliability & Recovery Report

## 1. Architecture & State Machine
```mermaid
stateDiagram-v2
  [*] --> pending: Valid HMAC + durable INSERT (before HTTP 200)
  pending --> processing: claim_inbound_webhook_event() sets lease_owner + lease_expires_at
  processing --> processed: _process_single_durable_event() succeeds
  processing --> pending: fail_inbound_webhook_event() sets next_retry_at (attempt < max_attempts)
  processing --> pending: Lease expired & recovered by scheduler.run_jobs_once()
  processing --> dead_letter: attempt_count >= max_attempts
```

## 2. Guarantees & Explicit Limitations
- **Before HTTP 200:** `POST /webhook/{client_id}` validates `X-Hub-Signature-256`, parses Meta events, and persists every `message`, `echo`, `status`, `history`, and `contacts` event into `inbound_webhook_events` (`PG V2`). If DB persistence fails, HTTP `503` is returned so Meta retries.
- **Deduplication:** `PRIMARY KEY (client_id, event_id)` + `ON CONFLICT DO NOTHING` prevents duplicate enqueueing on repeated Meta deliveries.
- **Crash & Lease Recovery:** Verified via real subprocess termination (`os._exit(0)` immediately after `200`, `test_durable_webhook_survives_real_subprocess_termination`): a fresh process recovers the `pending` event via `recover_pending_webhook_events()` and persists the message + AI reply. Lease expiration (`lease_expires_at <= now`) is recovered automatically by `scheduler.run_jobs_once()`.
- **External Delivery Ambiguity:** Outbound WhatsApp delivery is at-least-once when an HTTP timeout occurs after Meta accepts a request; DB transactions are never held open during external AI/WhatsApp calls.
