# Stage 12.8 — Production Capacity Assessment

## 1. Verified Pilot Profile
- **Approved Pilot Scale:** Single branch, `5–10` concurrently active CRM users, single authoritative FastAPI backend + single PostgreSQL `17.12` instance.
- **Measured Saturated Ceiling (In-Process TestClient):** `~7.66–9.31 rps` sustained (`15,360` ops in `30.02` min at `0` errors, `pool_size=6`, `requests_waiting=0`).
- **Bottleneck Identified:** `PostgresRepository._lock` + synchronous LLM/stock calls in request path increase `search` and `webhook` p95 above `1s` when `>= 5` workers saturate simultaneously (`0.05s` think-time).

## 2. Initial Production Sizing Recommendation
- **FastAPI Backend:** `1` instance, `2 vCPU / 2–4 GB RAM` (single authoritative scheduler + webhook worker).
- **Next.js `16.5.1` Frontend:** Vercel or `1 vCPU / 1 GB RAM` Node runtime.
- **PostgreSQL `17.12`:** `2 vCPU / 2–4 GB RAM`, SSD persistent volume, `min_size=2, max_size=20` pool.
- **Persistent Storage:** `>= 10 GB` for `DATA_DIR` media + off-host encrypted backup storage (`>= 20 GB`).

*Claims Scope: Capacity above is validated for the `5–10` concurrent user pilot; scaling to `50–500` concurrent users requires P1 lockless async pool refactoring and production-scale load testing.*
