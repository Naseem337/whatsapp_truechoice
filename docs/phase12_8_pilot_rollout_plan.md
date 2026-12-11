# Stage 12.8 — Controlled Production Pilot Rollout Plan

## 1. Pilot Scope
- **Scale:** 1 owner-selected branch, small authorized staff group (`5–10` concurrently active CRM users), controlled WhatsApp traffic, single authoritative FastAPI backend (`PostgreSQL 17.12`), Next.js `16.5.1` frontend, verified independent `TCBG` backups.
- **No Unapproved Features:** No financial incentive calculations, no customer-facing reminder blasts, no sale reversal, no booking/payment flows.

## 2. Pilot Success Criteria
1. Stable login/logout/session revocation across all 4 roles.
2. Correct WhatsApp number routing & zero lost acknowledged inbound webhooks.
3. Accurate AI qualification, MM direct assignment, BM branch visibility, and Executive follow-up/sale submission.
4. Zero duplicate active inventory claims and zero cross-tenant/cross-branch data exposure.
5. Error rate `< 1%` and response latencies within provisional investigation targets.

## 3. Immediate Pilot Stop Conditions
Halt or restrict pilot traffic immediately if ANY of the following occur:
- Cross-tenant or cross-branch data exposure.
- Authentication/authorization bypass or stale session replay.
- Lost acknowledged webhook event or duplicate active vehicle claim.
- Database reconciliation failure, suspected corruption, or unavailable backup restoration.
- Unbounded queue backlog or unexpected error rate materially above `1%`.
