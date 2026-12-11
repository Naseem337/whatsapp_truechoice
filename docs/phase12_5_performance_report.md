# Stage 12.5 — Performance & Load Benchmark Report

> **Test Environment Disclaimer:** Measurements below were captured on an isolated local Windows 11 host (`AMD Ryzen 7 170`, `8` cores / `16` logical processors, `16 GB` RAM, Docker `postgres:17.2-alpine`, Python `3.14.6`, `PgPoolManager(min_size=2, max_size=10)`, mocked LLM/WA). They are **not** production server SLAs.

## 1. Synthetic Dataset (`100,000` Messages)
- Seeded: `100,000` messages (`10k` in `2.17s`, `100k` in `11.06s`), `2,000` customers, `2,000` conversations; final DB size `108,006,547` bytes (`~103 MB`).
- **PG V2 Indexes Added (`run_pg_v2_migrations`):**
  - `inbound_webhook_events_poll_idx (client_id, status, next_retry_at, created_at)`
  - `messages_by_client_conv_ts (client_id, conversation_id, ts DESC)`
  - `sales_opp_by_client_branch_status (client_id, branch_id, status, updated_at DESC)`
  - `notifications_by_recip_read (client_id, recipient_employee_id, is_read, created_at DESC)`
- **`EXPLAIN (ANALYZE, BUFFERS)` at `100,000` Messages:**
  - `messages_page`: **Index Scan** (`messages_by_customer`) — `0.255 ms`
  - `conv_messages`: **Index Scan** (`messages_by_client_conv_ts`) — `0.097 ms`

## 2. Before vs After Optimization (`global_search_scoped` N+1 Fix)
Eliminated `2,000 × list_messages` N+1 loop in `global_search_scoped` (`phase12_5_benchmark_before.json` -> `phase12_5_benchmark_results.json`):

| Concurrency | Ops | Before `p50` / `p95` (ms) | After `p50` / `p95` (ms) | After `p99` (ms) | After RPS | Errors |
|---:|---:|---:|---:|---:|---:|---:|
| `1` | `25` | `254.55` / `33,838.09` | **`206.43` / `431.55`** | `629.19` | `4.96` | `0` |
| `5` | `100` | `1,069.43` / `106,557.89` | **`613.81` / `1,524.31`** | `1,759.50` | `7.41` | `0` |
| `10` | `150` | `2,308.43` / `305,107.37` | **`1,151.28` / `2,583.75`** | `2,658.97` | `8.22` | `0` |
| `25` | `250` | `5,840.15` / `726,993.71` | **`3,183.07` / `6,698.98`** | `7,250.39` | `7.73` | `0` |
| `50` | `400` | `9,559.67` / `1,140,422.65` | **`6,795.48` / `12,884.43`** | `13,281.03` | `8.87` | `0` |

- **SQL Queries Executed (`pool_stats.requests_num`):** Reduced **38x** (`1,384,453 -> 36,323`).
- **Pool Stats After Run:** `pool_min=2`, `pool_max=10`, `pool_size=6`, `pool_available=6`, `requests_waiting=0`, `requests_wait_ms=16`.
- **Bounded Endurance (`16.13s`, `10` workers):** `200` ops, `0` errors, `12.39 RPS`, `max_p95=2006.32 ms`.
- **Observed Bottleneck:** At `25–50` concurrent workers, synchronous FastAPI threadpool contention + `analytics/overview` aggregation CPU saturates single-process throughput (`~8.9 RPS`).
