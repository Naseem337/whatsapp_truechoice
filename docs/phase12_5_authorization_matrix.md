# Stage 12.5 — Role, Route & Object Authorization Matrix

## 1. Canonical Roles (4 Business Roles)
1. `admin` (legacy `boss` normalized to `admin`)
2. `marketing_manager`
3. `branch_manager`
4. `sales_executive`

*(No separate `sales_manager` role exists.)*

## 2. Route-by-Role Matrix
| Endpoint / Capability | Unauth | `sales_executive` | `branch_manager` | `marketing_manager` | `admin` |
|---|---|---|---|---|---|
| `GET /health`, `GET /health/ready` | 200/503 | 200/503 | 200/503 | 200/503 | 200/503 |
| `POST /api/v1/{cid}/auth/login` | 200/401/429 | 200/401/429 | 200/401/429 | 200/401/429 | 200/401/429 |
| `GET /api/v1/{cid}/inbox/conversations` | 401 | **403** | **403** | Assigned WA numbers (+ active handover) | All tenant WA numbers |
| `POST /api/v1/{cid}/opportunities/assign-hot` | 401 | **403** | **403** | Assigned WA numbers only | Tenant-wide |
| `GET /api/v1/{cid}/branch/opportunities` | 401 | **403** | Own branch only | **403** | Tenant-wide |
| `GET /api/v1/{cid}/exec/opportunities` | 401 | Own assigned only | **403** (uses branch) | **403** | **403** (uses admin) |
| `POST /api/v1/{cid}/opportunities/{id}/sales/submit` | 401 | Assigned executive only | **403** | **403** | **403** |
| `POST /api/v1/{cid}/sales/{id}/verify` / `reject` | 401 | **403** | Responsible branch BM only | **403** | **403** (Decision #16) |
| `GET /api/v1/{cid}/analytics/overview` | 401 | **403** | **403** (uses branch) | **403** | Tenant-wide |
| `GET /api/v1/{cid}/search` | 401 | Own opps/sales/alerts | Own branch opps/sales/execs | Assigned WA convs/quals/forwarded | Tenant-wide |
| `POST /api/v1/{cid}/whatsapp/accounts/{nid}/assign` | 401 | **403** | **403** | **403** | Tenant-wide |
| `GET /api/v1/{cid}/notifications/stream` | 401 | Own `employee_id` | Own `employee_id` | Own `employee_id` | Tenant-wide |

## 3. Database Privilege Isolation (`tc_app_runtime`)
Verified in `test_tc_app_runtime_negative_privilege_checks`: `tc_app_runtime` is restricted to `USAGE` on `public` and `SELECT, INSERT, UPDATE, DELETE` on application tables, and receives `psycopg.errors.InsufficientPrivilege` on `DROP TABLE`, `ALTER TABLE`, and `CREATE ROLE`.
