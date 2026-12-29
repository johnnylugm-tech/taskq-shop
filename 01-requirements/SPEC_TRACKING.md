# Specification Tracking Matrix — `taskq-api`

## Project Info
- Project Name: taskq-api
- Version: v1.0.0
- Created: 2026-12-28
- Canonical source: `SPEC.md` v1.0.0
- Requirements baseline: `SRS.md` (FR-01..FR-10, NFR-01..NFR-12)

## Specification Status

> **The Status column is machine-refreshed** — `advance-phase` overwrites each
> FR's Status from `build_traceability`'s live code/test scan (IN_PROGRESS once
> code/module exists, VERIFIED once code+test exist). The authoritative status is
> that scan / `quality_manifest.json`, NOT this hand-filled cell. Fill the
> semantic columns (Spec Description / Intent Class / Decision Framework / Notes);
> leave Status to refresh itself (a hand-edit is overwritten on the next advance).

Intent Class is a descriptive label for this view (Functional, Security, Data, Reliability, Observability, Contract). Decision Framework names the sources that settle the behaviour of each FR; stakeholder answers are those recorded in `SRS.md` §7. "Owner" in Notes is the implementing module named in the `SRS.md` FR block.

| FR ID | Spec Description | Intent Class | Decision Framework | Status | Notes |
|-------|-----------------|--------------|-------------------|--------|-------|
| FR-01 | 任務資源 CRUD API: create, get, list (cursor-based pagination) and delete tasks, with input validation | Functional | `SPEC.md` §3 FR-01, §8 #4/#7/#8; stakeholder answers FR-01-deferred to FR-01-deferred-6 | VERIFIED | Owner: `taskq_api.api.tasks`, `taskq_api.service.tasks`. AC-1.1..AC-1.10 |
| FR-02 | 任務執行端點: asynchronous run returning 202 with `run_id`, result persistence, run history | Functional | `SPEC.md` §3 FR-02, §5.1, §7; stakeholder answers FR-02-deferred, FR-02-deferred-2 | VERIFIED | Owner: `taskq_api.api.runs`, `taskq_api.service.runner`. AC-2.1..AC-2.7 |
| FR-03 | API Key 認證: `X-API-Key` on all `/v1/*` endpoints, SHA-256 hashed storage, revocation | Security | `SPEC.md` §3 FR-03, §8 #5/#18 | VERIFIED | Owner: `taskq_api.service.auth`. AC-3.1..AC-3.6 |
| FR-04 | Scope 授權: hierarchical `read` / `write` / `admin` scopes enforced by a single dependency | Security | `SPEC.md` §3 FR-04, §8 #6, §9 R4 | VERIFIED | Owner: `taskq_api.service.auth`. AC-4.1..AC-4.5 |
| FR-05 | 流量控制: per-token bucket stored in the database, 429 with `Retry-After` | Security | `SPEC.md` §3 FR-05, §5.1, §8 #9 | VERIFIED | Owner: `taskq_api.service.rate_limit`. AC-5.1..AC-5.4 |
| FR-06 | 持久化層與交易邊界: repository-only data access, one `Session` per request, explicit preloading, `seed` | Data | `SPEC.md` §3 FR-06, §1, §2, §5.1; stakeholder answer FR-06-deferred | VERIFIED | Owner: `taskq_api.repository.session`. AC-6.1..AC-6.8 |
| FR-07 | Schema Migration: three reversible Alembic revisions including the `task_results` data move | Data | `SPEC.md` §3 FR-07, §5.2, §5.3, §8 #12/#13; stakeholder answer FR-07-deferred | VERIFIED | Owner: `migrations/versions/v3_split_results.py`. AC-7.1..AC-7.10 |
| FR-08 | 非同步執行器: `asyncio.TaskGroup` execution, concurrency limit, timeout kill, graceful drain | Reliability | `SPEC.md` §3 FR-08, §5.1, §8 #25 | VERIFIED | Owner: `taskq_api.service.runner`. AC-8.1..AC-8.5 |
| FR-09 | 健康檢查與可觀測性: `/healthz`, `/readyz` (fail closed), `/v1/metrics`, `healthcheck` | Observability | `SPEC.md` §3 FR-09, §1, §5.1, §8 #10/#11; stakeholder answer FR-09-deferred | VERIFIED | Owner: `taskq_api.api.health`, `taskq_api.service.metrics`. AC-9.1..AC-9.8 |
| FR-10 | 錯誤契約(RFC 7807): `application/problem+json` for every non-2xx response, no internal details, correlation id | Contract | `SPEC.md` §3 FR-10, §7, §8 #19 | VERIFIED | Owner: `taskq_api.errors`. AC-10.1..AC-10.6 |

## Non-Functional Requirements

| NFR ID | Spec Description | Quality dimension | Acceptance criteria | Notes |
|--------|------------------|-------------------|---------------------|-------|
| NFR-01 | 效能與查詢效率 | `performance` | AC-N1.1..AC-N1.4 | SQL statement count needs its own test |
| NFR-02 | HTTP 與資料層安全 | `security` | AC-N2.1..AC-N2.7 | Ambiguity recorded as NFR-99 (a) in `SRS.md` §7 |
| NFR-03 | 錯誤處理、交易與非同步正確性 | `error_handling` | AC-N3.1..AC-N3.6 | Runtime behaviours need their own tests |
| NFR-04 | 敏感資料遮蔽 | `security` | AC-N4.1..AC-N4.3 | Redaction needs its own tests |
| NFR-05 | 文件覆蓋 | `documentation` | AC-N5.1..AC-N5.2 | FR/NFR references and OpenAPI text need their own checks |
| NFR-06 | 架構分層契約 | `architecture_constraints` | AC-N6.1..AC-N6.5 | The forbidden contract needs its own check |
| NFR-07 | 依賴與授權合規 | `license_compliance` | AC-N7.1..AC-N7.5 | Ambiguity recorded as NFR-99 (b) in `SRS.md` §7 |
| NFR-08 | 變異測試 | `mutation_testing` | AC-N8.1..AC-N8.3 | Scope: `service/` and `repository/` |
| NFR-09 | 驗證真實性(零 skip 鐵律) | `test_assertion_quality` | AC-N9.1..AC-N9.7 | Skip count and exclusions need their own checks |
| NFR-10 | 整合覆蓋 | `integration_coverage` | AC-N10.1..AC-N10.4 | Required scenarios need their own checks |
| NFR-11 | 可讀性 | `readability` | AC-N11.1..AC-N11.4 | CC and size limits need their own checks |
| NFR-12 | 系統驗證目標 | `execute_verification_target` | AC-N12.1..AC-N12.3 | `make verify-system` |

## Completeness

- Functional requirements: 10 of 10 from `SRS.md` tracked (FR-01..FR-10).
- Non-functional requirements: 12 of 12 from `SRS.md` listed (NFR-01..NFR-12).

## Update log

| Date | Change | By |
|------|--------|----|
| 2026-12-28 | Initial creation from `SRS.md` | Agent A |
