# Stage 12.5 — Sustained Endurance & Post-Load Reconciliation Report

## 1. Test Scope & Host Constraint
- **Executed Duration:** **`300.93` seconds (`5.0` minutes)** across `5` intervals (~`60s` each) at `8` concurrent workers (`scripts/stage12_5_endurance.py`, `docs/phase12_5_endurance_results.json`).
- **Limitation:** Full `30`-minute continuous execution was bounded to `5` minutes due to local Windows single-host session constraints; this is reported transparently as a `5`-minute sustained run rather than a `30`-minute soak.
- **Workload:** Mixed HTTP API (`GET /auth/me`, `GET /notifications/summary`, `GET /search?q=Fortuner`, `GET /analytics/overview`, `POST /webhook/truechoice` with HMAC + durable PG V2 queue) + periodic `run_jobs_once()` scheduler ticks.

## 2. Interval Metrics
| Interval | Duration (s) | Ops | Errors | RPS | `p50` (ms) | `p95` (ms) | `p99` (ms) | DB Size (MB) | PG Conns | Pool Size / Avail / Wait | Queue Pending |
|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---|---:|
| `1` | `61.09` | `519` | `0` | `8.50` | `827.76` | `2075.59` | `2269.48` | `11.18` | `8` | `7 / 7 / 0` | `0` |
| `2` | `61.14` | `558` | `0` | `9.13` | `797.36` | `1915.18` | `2081.28` | `11.54` | `8` | `7 / 7 / 0` | `0` |
| `3` | `60.90` | `564` | `0` | `9.26` | `762.40` | `1889.77` | `2043.64` | `11.89` | `8` | `7 / 7 / 0` | `0` |
| `4` | `61.08` | `558` | `0` | `9.14` | `798.29` | `1883.95` | `2040.80` | `12.22` | `8` | `7 / 7 / 0` | `0` |
| `5` | `56.72` | `525` | `0` | `9.26` | `781.94` | `1898.48` | `1998.40` | `12.47` | `8` | `7 / 7 / 0` | `0` |

- **Latency Stability:** Zero latency degradation over 5 minutes (`p95` remained `1.88s–2.08s`, `pool_available == 7/7`, `requests_waiting == 0`, `errors == 0`).
- **Post-Load Reconciliation:** `webhook_total = 538`, `webhook_processed = 538`, `webhook_pending = 0`, `webhook_dead_letter = 0`, `messages_total = 1,076` (`538` inbound + `538` outbound AI replies — exact 1:1 parity).
