# Stage 12.7 — Progressive Concurrency & Performance Results

## 1. Progressive Concurrency (`1`, `5`, `10`, `25` Workers, PostgreSQL `17.12`)
Measured via `scripts/stage12_7_endurance_and_concurrency.py` (`TestClient` in-process FastAPI + `PostgresRepository`):

| Workers | Ops | Errors | RPS | Overall p50 (ms) | Overall p95 (ms) | `auth_me` p95 | `notifications` p95 | `search` p95 | `overview` p95 | `webhook` p95 | Pool Waiting |
|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| 1 | 49 | 0 | 4.00 | 203.03 | 447.54 | 73.14 | 54.83 | 341.79 | 727.50 | 470.70 | 0 |
| 5 | 100 | 0 | 7.66 | 516.08 | 1564.27 | 315.88 | 97.02 | 608.39 | 1175.39 | 1829.55 | 0 |
| 10 | 104 | 0 | 7.85 | 1253.18 | 2904.00 | 540.43 | 265.40 | 1813.23 | 1958.34 | 3618.61 | 0 |
| 25 | 146 | 0 | 9.31 | 2157.28 | 6270.73 | 909.42 | 531.57 | 2512.53 | 4412.33 | 7062.50 | 0 |

## 2. Evaluation Against Provisional Investigation Targets
- **Passed:** `0.000%` error rate (`< 1%`), `0` lost webhooks (`3,122/3,122`), `0` duplicate claims, `0` cross-tenant disclosures, `0` pool waiting requests, `notifications` p95 `<= 277 ms` across 8-worker 30-min endurance, `overview` p95 `1327–1958 ms` (`<= 2000 ms` dashboard target up to 10 workers).
- **Exceeded Under Contention:** Under `>= 5` concurrent saturated workers in single-process `TestClient`, `search` p95 (`608–2512 ms`) and `webhook` p95 (`1829–7062 ms`, synchronous `MockLLM` + stock pre-search in request path) exceeded the `500 ms` read / `1000 ms` write investigation targets due to Python GIL + `PostgresRepository._lock` serialization in a single-process test harness.
- **Impact on Pilot Profile:** For the approved `5–10` concurrently active CRM users (human think-time between clicks rather than 0.05s continuous saturation), this supports the initial branch pilot with zero errors, while P1 concurrency optimization (async/lockless PG pool queries & decoupling LLM work from synchronous webhook thread) is flagged before scaling beyond the pilot.
