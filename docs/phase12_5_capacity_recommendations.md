# Stage 12.5 — Capacity & Sizing Recommendations

## 1. Proposed Deployment Profiles (Estimates Grounded in Measured Baseline)
*Note: Single authoritative backend instance per Decision #3; external LLM/STT/TTS/Meta latencies dominate real-world WA turn times and must be verified against actual provider quotas.*

| Profile | Backend vCPU / RAM | PostgreSQL vCPU / RAM / Storage | Pool (`min` / `max`) | Safe Concurrent CRM Activity | Scaling Trigger |
|---|---|---|---|---|---|
| **Small Dealership** (1–2 branches, <50k msgs) | `1 vCPU` / `1 GB` | `1 vCPU` / `1 GB` / `20 GB SSD` | `2` / `10` | `5–10` concurrent active users (`p95 < 1.5s` on mixed load) | `p95 > 1.5s` or pool wait `> 50ms` |
| **Moderate Multi-Branch** (4–6 branches, 100k–500k msgs) | `2 vCPU` / `2 GB` | `2 vCPU` / `4 GB` / `50 GB SSD` | `4` / `20` | `10–25` concurrent active users | Sustained CPU `> 70%` or `analytics/overview` `p95 > 2s` |
| **Higher-Growth** (>500k msgs) | `4 vCPU` / `4 GB` | `4 vCPU` / `8 GB` / `100+ GB SSD` | `5` / `30` | `25+` concurrent users + dedicated worker split (future stage) | Queue depth growth or single-process GIL saturation |

## 2. External Provider Dependencies Requiring Quota Verification
- LLM API rate limits (RPM/TPM) & p95 latency (DeepSeek / OpenRouter / Anthropic).
- Sarvam STT/TTS concurrency & audio transcoding CPU (FFmpeg).
- Meta WhatsApp Cloud API tier messaging limits & webhook burst rate.
- Google Sheets / Carlet inventory sync latency.
