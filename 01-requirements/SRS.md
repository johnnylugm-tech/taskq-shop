# Software Requirements Specification (SRS) — taskq-api

## 1. Introduction

- **Project**: `taskq-api`
- **Canonical source**: `SPEC.md` v1.0.0 (project root). 「**所有實作以此文件為準。**」
- **Purpose**: 「任務佇列的 HTTP 服務化 — 以 REST API 提交、查詢、執行任務;資料持久化於關聯式資料庫;schema 隨版本演進;支援認證、授權與流量控制」 (SPEC.md §1)
- **Scope of this document**: FR-01..FR-10 and NFR-01..NFR-12 of SPEC.md. Quoted text in 「」 is verbatim canonical wording.

## 2. Constraints

- **Language**: Python 3.11 (SPEC.md §1)
- **Form**: 「ASGI 服務,`uvicorn taskq_api.app:app` 啟動;另提供 `python -m taskq_api` 管理入口(migrate / seed / healthcheck)」 (SPEC.md §1)
- **Stack** (SPEC.md §2): FastAPI(ASGI); `pydantic` v2 request/response models; SQLAlchemy 2.x (declarative + `Session`); SQLite (開發/測試) and PostgreSQL (生產) with 「同一份 ORM 模型」; Alembic; `async def` endpoints + `asyncio.TaskGroup`; `X-API-Key`; RFC 7807; `asyncio.create_subprocess_exec`; `import-linter` layers contract.

## 3. Functional Requirements

### FR-01: 任務資源 CRUD API

Citation: SPEC.md §3 FR-01; §8 #4, #7, #8.

**Acceptance criteria**

DERIVED: SPEC.md:88 — FR-01 bullets and table quoted; the added behaviour is the stakeholder answers FR-01-deferred to FR-01-deferred-6 of §7

- **AC-1.1** `POST /v1/tasks` (scope `write`): 「建立任務;body 由 `TaskCreate` pydantic 模型驗證」; with a valid write key it returns 「201 + task id」. `TaskCreate` is a `pydantic` v2 model. The body fields covered by the validation rules are `command` (required) and the optional `name` (AC-1.5, FR-01-deferred-2); `TaskCreate` accepts no tags (FR-01-deferred-6).
- **AC-1.2** `GET /v1/tasks/{id}` (scope `read`): 「取得單一任務全欄位」. The response carries no tags (FR-01-deferred-6).
- **AC-1.3** `GET /v1/tasks` (scope `read`): 「分頁列表,支援 `?status=`、`?limit=`、`?cursor=`」. Tasks are listed newest first (FR-01-deferred-5); list items carry no tags (FR-01-deferred-6).
- **AC-1.4** `DELETE /v1/tasks/{id}` (scope `admin`): 「刪除任務(連同結果列,同一交易)」. A successful delete returns 204 with no body (FR-01-deferred-3). A `running` task is not deleted (AC-1.10).
- **AC-1.5** 「驗證規則同第 1 輪 FR-01(非空 / ≤1000 字元 / 不得含 NUL 或無法以 UTF-8 編碼的字元 / 注入字元黑名單 / 名稱唯一);違反 → **HTTP 422** + problem+json」. The rules apply to `command`; `name` is optional and must be unique when given (FR-01-deferred-2). The command injection blacklist is `;` `|` `&` `$` `>` `<` and backtick; newline is not part of it (FR-01-deferred).
- **AC-1.6** 「名稱重複為 **HTTP 409**」. Uniqueness applies only when `name` is given; `name` may be omitted (FR-01-deferred-2).
- **AC-1.7** 「未知 id → **HTTP 404** + problem+json」.
- **AC-1.8** 「分頁為 **cursor-based**(不得用 offset —— 大表 offset 掃描是 N+1 的親戚)」.
- **AC-1.9** 「列表端點的預設 `limit` 為 50,上限 200;超過上限 → 422」.
- **AC-1.10** `DELETE /v1/tasks/{id}` on a task whose status is `running` is rejected with HTTP 409 + problem+json (FR-01-deferred-4).

### FR-02: 任務執行端點

Citation: SPEC.md §3 FR-02; §5.1; §7.

**Acceptance criteria**

DERIVED: SPEC.md:97 — FR-02 bullets quoted; the added behaviour is the stakeholder answers FR-02-deferred and FR-02-deferred-2 of §7

- **AC-2.1** 「`POST /v1/tasks/{id}/run`(scope `write`)→ **HTTP 202 Accepted**,body 含 `run_id`」. Any task that is not `running` is accepted as a new run; a `running` task is rejected with HTTP 409 + problem+json (FR-02-deferred).
- **AC-2.2** 「實際執行以 `asyncio.create_subprocess_exec(*shlex.split(command))` 進行,**禁 `shell=True`**」.
- **AC-2.3** 「timeout 為 `TASKQ_TASK_TIMEOUT`」; `TASKQ_TASK_TIMEOUT` is read by `config.py`, default `10.0` (秒).
- **AC-2.4** 「狀態機:`pending → running → done | failed | timeout`」. The additional mark `interrupted` is specified by FR-08 (AC-8.2). A new run may start from any status other than `running` (FR-02-deferred).
- **AC-2.5** 「執行結果寫入 `task_results` 表(FR-07 的 v3 schema),欄位:`exit_code` / `stdout_tail` / `stderr_tail` / `duration_ms` / `finished_at`」. `stdout_tail` and `stderr_tail` each keep the last 2000 characters (FR-02-deferred-2).
- **AC-2.6** 「`GET /v1/tasks/{id}/runs`(scope `read`)→ 該任務的歷史執行紀錄,新到舊排序」.
- **AC-2.7** A task timeout is reported as HTTP 「200(任務狀態 `timeout`)」, not as an error response (SPEC.md §7).

### FR-03: API Key 認證

Citation: SPEC.md §3 FR-03; §8 #5, #18.

**Acceptance criteria**

- **AC-3.1** 「全部 `/v1/*` 端點要求 `X-API-Key` header;缺少或無效 → **HTTP 401** + problem+json」.
- **AC-3.2** 「金鑰**以 SHA-256 雜湊儲存**於 `api_keys` 表,**不得存明文**」; `key_hash` 「為 64 hex」.
- **AC-3.3** 「比對用 `hmac.compare_digest`(常數時間)」.
- **AC-3.4** 「金鑰由 `python -m taskq_api key create --scope <scope>` 產生,明文**只在建立當下印出一次**」.
- **AC-3.5** 「停用金鑰:`revoked_at` 非空的金鑰一律視為無效」.
- **AC-3.6** 「`/healthz`、`/readyz` 不要求認證」.

### FR-04: Scope 授權

Citation: SPEC.md §3 FR-04; §8 #6; §9 R4.

**Acceptance criteria**

- **AC-4.1** 「每把金鑰帶一個 scope:`read` < `write` < `admin`(階層包含)」.
- **AC-4.2** Each endpoint requires the scope listed for it: `POST /v1/tasks` `write`; `GET /v1/tasks/{id}` `read`; `GET /v1/tasks` `read`; `DELETE /v1/tasks/{id}` `admin`; `POST /v1/tasks/{id}/run` `write`; `GET /v1/tasks/{id}/runs` `read`; `GET /v1/metrics` `admin`.
- **AC-4.3** Insufficient scope → 「**HTTP 403** + problem+json,且 **body 不得洩漏該資源是否存在**」.
- DERIVED: SPEC.md §9 R4 — the mitigation column fixes the ordering of the authorization decision relative to the resource lookup.
- **AC-4.4** 「授權判定在資源查詢之前」.
- **AC-4.5** 「授權判定必須在**單一中介層(dependency)**完成,不得散落於各 handler —— 以測試斷言「每個 `/v1` 路由都經過同一個 dependency」」.

### FR-05: 流量控制

Citation: SPEC.md §3 FR-05; §5.1; §8 #9.

**Acceptance criteria**

- **AC-5.1** 「per-token 令牌桶:容量 `TASKQ_RATE_BURST`,補充速率 `TASKQ_RATE_PER_SEC`」; defaults `20` and `5.0`, read by `config.py`.
- **AC-5.2** 「超限 → **HTTP 429** + problem+json + `Retry-After` header(秒)」.
- **AC-5.3** 「令牌桶狀態存於資料庫(跨 worker 一致),更新必須在單一交易內以 row-level lock 進行」. The table is `rate_buckets` with `key_id`(FK)、`tokens`、`updated_at` (SPEC.md §5.2).
- **AC-5.4** 「`/healthz`、`/readyz` 不受限」.

### FR-06: 持久化層與交易邊界

Citation: SPEC.md §3 FR-06; §1; §2; §5.1.

**Acceptance criteria**

DERIVED: SPEC.md:122 — FR-06 bullets quoted; AC-6.6 to AC-6.8 collect the values of §5.1, §2 and §1 that belong to persistence

- **AC-6.1** 「全部資料存取經由 `repository/` 層,**業務層不得直接持有 `Session`**」.
- **AC-6.2** 「每個 API 請求一個 `Session`,交易邊界明確:成功 commit、例外 rollback(以 context manager 保證)」.
- **AC-6.3** 「**禁止字串拼接 SQL**;一律使用 ORM 或參數化查詢」.
- **AC-6.4** 「關聯查詢必須用 `selectinload` / `joinedload` 顯式預載 —— **N+1 為驗收失敗條件**」.
- **AC-6.5** 「連線池:`pool_size=TASKQ_DB_POOL_SIZE`,`pool_pre_ping=True`」; default `5`.
- **AC-6.6** The database connection string is `TASKQ_DB_URL`, read by `config.py`, default `sqlite:///./taskq.db`.
- **AC-6.7** 「SQLite(開發/測試)、PostgreSQL(生產)——同一份 ORM 模型」, using SQLAlchemy 2.x (declarative + `Session`).
- **AC-6.8** The management entry `python -m taskq_api` provides `seed`. `seed` inserts sample tasks only, no API keys (FR-06-deferred).

### FR-07: Schema Migration(Alembic 三步演進)

Citation: SPEC.md §3 FR-07; §5.2; §5.3; §8 #12, #13.

**Acceptance criteria**

DERIVED: SPEC.md:136 — FR-07 table quoted; the three-table v1 is the stakeholder answer FR-07-deferred of §7

- **AC-7.1** Three Alembic revisions under `migrations/versions/` (with `alembic.ini`), 「每一步都必須有可運作的 `downgrade`」.
- **AC-7.2** v1 upgrade creates three tables, `tasks`, `api_keys`, `rate_buckets`, and v1 downgrade drops the same three (FR-07-deferred; SPEC.md §3 FR-07 names only `tasks`, `api_keys`).
- **AC-7.3** v2 upgrade: 「新增 `tags`、`task_tags`(多對多)+ `tasks.name` 唯一索引」; downgrade: 「drop 新表與索引,不影響 v1 資料」.
- **AC-7.4** v3 upgrade: 「**含資料搬遷**:把 `tasks.result_json` 拆為獨立的 `task_results` 表,搬遷既有資料後移除原欄位」; downgrade: 「反向搬遷回 `tasks.result_json` 後 drop `task_results`,**資料不得遺失**」.
- **AC-7.5** 「`alembic upgrade head` 與 `alembic downgrade base` 必須都成功」; `downgrade base` gives 「exit 0,無殘留表」.
- **AC-7.6** 「**往返可逆性驗收**:`upgrade head` → 寫入樣本資料 → `downgrade -1` → `upgrade head`,樣本資料的欄位值必須逐欄相同」.
- **AC-7.7** 「禁止以 `op.execute("DROP TABLE ...")` 之類的破壞性捷徑取代真正的 downgrade」.
- **AC-7.8** 「migration 檔本身納入測試覆蓋(以 `alembic` 的 offline SQL 產生 + 斷言)」.
- **AC-7.9** The schema carries the columns of SPEC.md §5.2: `tasks` (v1): `id`(uuid)、`command`、`name`、`status`、`created_at`, plus `result_json` (「在 v1 建立、v3 移除」); `api_keys` (v1): `id`、`key_hash`(sha256)、`scope`、`created_at`、`revoked_at`; `tags` (v2): `id`、`label`; `task_tags` (v2): `task_id`、`tag_id`(複合主鍵); `task_results` (v3): `id`、`task_id`(FK)、`exit_code`、`stdout_tail`、`stderr_tail`、`duration_ms`、`finished_at`; `rate_buckets`: `key_id`(FK)、`tokens`、`updated_at`. `tags` and `task_tags` exist in the schema only and are not exposed through the API (FR-01-deferred-6).
- **AC-7.10** The management entry `python -m taskq_api` provides `migrate`.

### FR-08: 非同步執行器

Citation: SPEC.md §3 FR-08; §5.1; §8 #25.

**Acceptance criteria**

- **AC-8.1** 「背景執行以 `asyncio.TaskGroup` 管理」, with `async def` 端點 (SPEC.md §2).
- **AC-8.2** 「服務關閉時必須 **graceful drain**(等待進行中的任務至 `TASKQ_DRAIN_TIMEOUT`,逾時則標記 `interrupted`)」; `TASKQ_DRAIN_TIMEOUT` default `30.0` (秒).
- **AC-8.3** 「併發上限 `TASKQ_MAX_CONCURRENT`;超過時新任務排隊,不得無限制生成 coroutine」; default `8`.
- **AC-8.4** 「任務 timeout 以 `asyncio.wait_for` 實作;逾時必須**確實終止子進程**(`process.kill()` 後 `await process.wait()`),不得留下孤兒進程」.
- **AC-8.5** 「取消語意:`asyncio.CancelledError` 必須向上傳播,**不得被 `except Exception` 吞掉**」.

### FR-09: 健康檢查與可觀測性

Citation: SPEC.md §3 FR-09; §1; §5.1; §8 #10, #11.

**Acceptance criteria**

- **AC-9.1** `GET /healthz`, no authentication: 「進程存活 → 200 `{"status":"ok"}`」.
- **AC-9.2** `GET /readyz`, no authentication: 「DB 連線可用 **且** `alembic current` == head → 200;否則 **503** 並在 body 說明哪一項失敗」.
- **AC-9.3** With the database stopped, `GET /readyz` returns 「**503**,detail 指明 DB 不可用」.
- **AC-9.4** After `alembic downgrade -1`, `GET /readyz` returns 「**503**,detail 指明 migration 未到 head」 (「必須 **fail closed**」).
- **AC-9.5** `GET /v1/metrics` (scope `admin`): 「任務計數(按狀態)、執行延遲分位數、rate-limit 拒絕數」. The latency quantiles are p50, p95 and p99 (FR-09-deferred).
- **AC-9.6** The service runs on Python 3.11 and starts with `uvicorn taskq_api.app:app`; `TASKQ_HOST` (default `127.0.0.1`, 「預設**不**對外」) and `TASKQ_PORT` (default `8000`) set the listen address and port.
- **AC-9.7** `TASKQ_LOG_LEVEL` accepts `DEBUG` / `INFO` / `WARNING` / `ERROR` (default `INFO`); `TASKQ_LOG_FORMAT` accepts `json` / `text` (default `json`).
- **AC-9.8** The management entry `python -m taskq_api` provides `healthcheck`.

### FR-10: 錯誤契約(RFC 7807)

Citation: SPEC.md §3 FR-10; §7; §8 #19.

**Acceptance criteria**

- **AC-10.1** 「全部非 2xx 回應的 `Content-Type` 為 `application/problem+json`」.
- **AC-10.2** 「body 欄位:`type`(URI)、`title`、`status`、`detail`、`instance`、`correlation_id`」.
- **AC-10.3** 「**`detail` 不得洩漏內部細節**:不得含 SQL 陳述、堆疊追蹤、檔案路徑、資料庫結構描述」.
- **AC-10.4** 「`correlation_id` 同時出現在回應 header `X-Correlation-Id` 與伺服器日誌,可用於串接」.
- **AC-10.5** Status and `type` mapping (SPEC.md §7): 422 `/errors/validation`; 401 `/errors/unauthenticated`; 403 `/errors/forbidden`; 404 `/errors/not-found`; 409 `/errors/conflict`; 429 `/errors/rate-limited` (附 `Retry-After`); 503 `/errors/not-ready`; 500 `/errors/internal`.
  - DERIVED: SPEC.md:341 — the only 409 row of §7 has `type` `/errors/conflict`; the two 409 cases decided in §7 of this SRS use it.
  - The 409 responses for `DELETE` of a `running` task (AC-1.10, FR-01-deferred-4) and `run` on a `running` task (AC-2.1, FR-02-deferred) use `type` `/errors/conflict`.
- **AC-10.6** 「`asyncio.CancelledError` **不屬於**上表任何一列 —— 它必須向上傳播,不得轉成 500」.

## 4. Non-Functional Requirements

### NFR-01: 效能與查詢效率

dimension: `performance`. Citation: SPEC.md §4 NFR-01; §8 #14, #15; §11.

**Acceptance criteria**

DERIVED: SPEC.md:177 — NFR-01 bullets quoted; the coverage note records the scope of the harness dimension

- **AC-N1.1** 「`GET /v1/tasks/{id}` 在 10,000 筆資料下 **p95 < 30ms**(不含網路,以 ASGI transport 量測)」.
- **AC-N1.2** 「`GET /v1/tasks?limit=50` 在 10,000 筆資料下 **p95 < 80ms**」.
- **AC-N1.3** 「列表端點回應一次請求所發出的 SQL 陳述數必須是 **常數**(與回傳筆數無關),以 SQLAlchemy event listener 計數斷言」.
  - coverage note: the `performance` dimension scores benchmark latency only; the statement-count assertion needs its own test.
- **AC-N1.4** 「量測方式:`pytest-benchmark`」.

### NFR-02: HTTP 與資料層安全

dimension: `security`. Citation: SPEC.md §4 NFR-02; §8 #16, #17, #23; §5.1.

coverage note (all AC below): the `security` dimension runs bandit only and scores a weighted total; each criterion needs its own test or command.

**Acceptance criteria**

DERIVED: SPEC.md:185 — NFR-02 bullets quoted; the added grep command is §8 #16 and the coverage note records the scope of the harness dimension

- **AC-N2.1** 「全 codebase 禁用 `shell=True`、`eval(`、`exec(`(grep 0 命中)」; the §8 #16 command is `grep -rn "shell=True\|eval(\|exec(" 03-development/src/`. Measurement of `exec(`: see §7 NFR-99 (a).
- **AC-N2.2** 「**禁止字串拼接 SQL**:不得出現 f-string / `%` / `+` 組成的 SQL;一律 ORM 或參數化(以 grep + code review 雙重驗證)」.
- **AC-N2.3** 「API key **雜湊儲存**,比對用 `hmac.compare_digest`」.
- **AC-N2.4** 「403 回應不得洩漏資源存在性」.
- **AC-N2.5** 「錯誤 body 不得含堆疊/SQL/路徑」.
- **AC-N2.6** 「CORS 預設**拒絕所有來源**;允許清單由 `TASKQ_CORS_ORIGINS` 明示」 (逗號分隔; default empty string, 「空 = 全拒」).
- **AC-N2.7** 「`bandit -r 03-development/src/`:**0 HIGH、0 MEDIUM**」.

### NFR-03: 錯誤處理、交易與非同步正確性

dimension: `error_handling`. Citation: SPEC.md §4 NFR-03.

coverage note (all AC below): the `error_handling` dimension measures handler presence per file and static anti-patterns; the runtime behaviours need their own tests.

**Acceptance criteria**

- **AC-N3.1** 「每個請求的交易邊界明確:成功 commit、例外 rollback,以 context manager 保證」.
- **AC-N3.2** 「**不得**出現裸 `except:`、`except Exception: pass`」.
- **AC-N3.3** 「**`asyncio.CancelledError` 不得被吞掉** —— 必須重新拋出」.
- **AC-N3.4** 「資料庫連線失敗 → `/readyz` 503 + 明確 detail;不得靜默重試至無限」.
- **AC-N3.5** 「任務 timeout 必須確實終止子進程,不留孤兒」.
- **AC-N3.6** 「migration 失敗 → 交易 rollback,資料庫維持在前一個 revision」.

### NFR-04: 敏感資料遮蔽

dimension: `security`. Citation: SPEC.md §4 NFR-04; §8 #20.

coverage note (all AC below): bandit does not verify redaction; each criterion needs its own test.

**Acceptance criteria**

- **AC-N4.1** 「`stdout_tail` / `stderr_tail` / 日誌 / 錯誤 body 落盤或送出前,匹配 `(sk-[A-Za-z0-9_-]{8,}|token=\S+|Bearer\s+\S+|postgres(ql)?://[^\s]+)` 的行整行以 `[REDACTED]` 取代」.
- **AC-N4.2** 「**資料庫連線字串**(含密碼)不得出現在任何日誌、錯誤訊息或 `/v1/metrics` 回應中」.
- **AC-N4.3** 「API key 明文只在 `key create` 當下輸出一次,不得寫入任何持久化位置」.

### NFR-05: 文件覆蓋

dimension: `documentation`. Citation: SPEC.md §4 NFR-05.

**Acceptance criteria**

DERIVED: SPEC.md:214 — NFR-05 bullets quoted; the coverage notes record the scope of the harness dimension

- **AC-N5.1** 「全部公開函式/類別有 docstring 且含 `[FR-XX]` 或 `[NFR-XX]` 引用,覆蓋率 **100%**」.
  - coverage note: the `documentation` dimension checks docstring presence only, not the `[FR-XX]`/`[NFR-XX]` reference.
- **AC-N5.2** 「每個 API 端點在 OpenAPI schema 中有 `summary` 與 `description`(FastAPI 自動產生的 `/openapi.json` 以測試斷言)」.
  - coverage note: the `documentation` dimension does not read `/openapi.json`.

### NFR-06: 架構分層契約

dimension: `architecture_constraints`. Citation: SPEC.md §4 NFR-06; §8 #21; §10.

**Acceptance criteria**

DERIVED: SPEC.md:220 — NFR-06 bullets quoted; AC-N6.5 is the §10 CRG rule

- **AC-N6.1** 「專案根目錄**必須存在 `.importlinter`**,宣告 layers contract」: `api > service > repository > models`; 「上層可 import 下層,**下層不得 import 上層**;`config` 與 `errors` 為 independence 模組」.
- **AC-N6.2** 「**額外禁令(forbidden contract)**:`repository` 以外的任何層**不得 import `sqlalchemy`**」.
- **AC-N6.3** 「`lint-imports` 必須 **exit 0**」, and 「`service`/`api` 層 import `sqlalchemy` 會被擋」.
  - coverage note: the `architecture_constraints` dimension reads the exit code only; that the forbidden contract rejects such an import needs its own check.
- **AC-N6.4** 「禁止以刪除 `.importlinter`、萬用字元 `ignore_imports`、或降級 contract 的方式取得通過」.
- **AC-N6.5** 「`crg_cohesion_healthy` 保持預設值,不得為了讓專案通過而調降」.

### NFR-07: 依賴與授權合規

dimension: `license_compliance`. Citation: SPEC.md §4 NFR-07; §5.3; §8 #22.

coverage note (all AC below): the `license_compliance` dimension runs scancode over the source directory; it does not check pins, the lock file, the installed dependency tree or the SBOM.

**Acceptance criteria**

DERIVED: SPEC.md:234 — NFR-07 bullets quoted; AC-N7.5 is the §5.3 requirements-dev.txt row

- **AC-N7.1** 「全部 runtime 依賴在 `requirements.txt` 以 `==` 釘版;**transitive 依賴以 lock 檔(`requirements.lock`)完整鎖定**」.
- **AC-N7.2** 「允許的 license:MIT / MIT-0 / BSD-2-Clause / BSD-3-Clause / Apache-2.0 / PSF;出現其他 → 該依賴不得使用」.
- **AC-N7.3** 「**掃描範圍必須包含完整依賴樹**(直接 + transitive),證據命令:`pip-licenses --format=json --with-system`」. Membership of dev-only packages: see §7 NFR-99 (b).
- **AC-N7.4** 「產出 SBOM 於 `08-config/SBOM.json`,含每個依賴的 `name` / `version` / `license` / `direct|transitive`」.
- **AC-N7.5** `requirements-dev.txt` declares `import-linter` / `pip-licenses` / `mutmut` / `pytest-benchmark` / `httpx` (SPEC.md §5.3).

### NFR-08: 變異測試

dimension: `mutation_testing`. Citation: SPEC.md §4 NFR-08; §8 #24.

**Acceptance criteria**

- **AC-N8.1** 「`.methodology/harness_config.json` 設 `features.mutation_testing: true`」.
- **AC-N8.2** 「**mutation score ≥ 70**」.
- **AC-N8.3** 「範圍限定於 `service/` 與 `repository/` 兩層,並在 `harness_config.json` 註記限定理由(執行時間預算)」.

### NFR-09: 驗證真實性(零 skip 鐵律)

dimension: `test_assertion_quality`. Citation: SPEC.md §4 NFR-09; §8 #1; §10.

coverage note (all AC below): the `test_assertion_quality` dimension measures zero-assert test functions only; skip counts, exclusions, real-database use and matrix status need their own checks.

**Acceptance criteria**

DERIVED: SPEC.md:249 — NFR-09 bullets quoted; AC-N9.7 is the §10 high-risk module rule

- **AC-N9.1** 「**任何 FR / NFR 的驗證測試不得是 `pytest.skip` / `skipif` / `xfail` / 無斷言的 stub**」.
- **AC-N9.2** 「`pytest 03-development/tests -q` 的 **skipped 計數必須為 0**」, 全綠.
- **AC-N9.3** 「每個測試函式至少一個 `assert`(`zero_assert == 0`)」.
- **AC-N9.4** 「不得以 `--ignore` / `-k` / `--deselect` / `collect_ignore` / 從 `testpaths` 移除目錄的方式排除測試」.
- **AC-N9.5** 「`FR-07` 的三步 migration 必須以**真實資料庫**測試(SQLite 檔案,非 in-memory mock),往返可逆性以實際資料比對驗證。**不得**以「migration 邏輯太難測」為由降級為 skip」.
- **AC-N9.6** 「`TRACEABILITY_MATRIX.md` 的 `VERIFIED` 只能在測試實際執行並通過時給出」.
- **AC-N9.7** High-risk modules `taskq_api.service.runner`, `taskq_api.service.auth`, `taskq_api.repository.session`, `migrations/versions/v3_split_results.py`: 「四者需 per-module TDD 覆蓋」.

### NFR-10: 整合覆蓋

dimension: `integration_coverage`. Citation: SPEC.md §4 NFR-10; §8 #2, #3.

**Acceptance criteria**

DERIVED: SPEC.md:259 — NFR-10 bullets quoted; AC-N10.4 is §8 #2

- **AC-N10.1** 「`03-development/tests/integration/` 行覆蓋 **≥ 80%**」, measured by `pytest 03-development/tests/integration --cov=03-development/src --cov-report=term`.
- **AC-N10.2** 「整合測試以 `httpx.AsyncClient(transport=ASGITransport(app))` 驅動,**不得直接呼叫 handler 函式**」.
  - coverage note: the `integration_coverage` dimension measures line coverage only, not how tests drive the app.
- **AC-N10.3** 「至少涵蓋:CRUD 全鏈、401/403/404/409/422/429/503 每個錯誤碼各一例、migration 往返、rate limit 觸發與恢復、graceful drain」.
  - coverage note: the dimension does not check that these scenarios exist.
- **AC-N10.4** `pytest 03-development/tests --cov=03-development/src --cov-report=term` reports TOTAL 「**100%**」 (SPEC.md §8 #2).

### NFR-11: 可讀性

dimension: `readability`. Citation: SPEC.md §4 NFR-11.

coverage note (all AC below): the `readability` dimension averages radon MI per file; it does not apply LLOC weighting or check CC, file length, directory size or handler length.

**Acceptance criteria**

- **AC-N11.1** 「專案 MI(LLOC 加權)**≥ 80**」.
- **AC-N11.2** 「單一函式 CC **≤ 10**」.
- **AC-N11.3** 「單一檔案 ≤ 400 行;單一目錄 ≤ 15 檔」.
- **AC-N11.4** 「每個 API handler ≤ 40 行(業務邏輯必須下沉到 `service/`)」.

### NFR-12: 系統驗證目標

dimension: `execute_verification_target`. Citation: SPEC.md §4 NFR-12; §5.3; §8 #26, #27.

coverage note (all AC below): the `execute_verification_target` dimension checks the exit code of `make verify-system` only.

**Acceptance criteria**

DERIVED: SPEC.md:273 — NFR-12 bullets quoted; AC-N12.3 is §8 #26 with the §5.1 variable names

- **AC-N12.1** 「`Makefile` 的 `verify-system` target 必須串接」: (1) `alembic upgrade head`; (2) 全套測試; (3) 服務啟動 + `/healthz`、`/readyz` 冒煙; (4) `alembic downgrade base` 後再 `upgrade head`(往返驗證).
- **AC-N12.2** 「`make verify-system` 必須 **exit 0** 並在 stdout 印出 `verify-system: PASS`」.
- **AC-N12.3** `.env.example` declares 「全部 12 個 `TASKQ_*` 逐一宣告並附註解」; `grep -c "^TASKQ_" .env.example` prints 「**12**」. The 12: `TASKQ_DB_URL`, `TASKQ_DB_POOL_SIZE`, `TASKQ_TASK_TIMEOUT`, `TASKQ_MAX_CONCURRENT`, `TASKQ_DRAIN_TIMEOUT`, `TASKQ_RATE_BURST`, `TASKQ_RATE_PER_SEC`, `TASKQ_CORS_ORIGINS`, `TASKQ_LOG_LEVEL`, `TASKQ_LOG_FORMAT`, `TASKQ_HOST`, `TASKQ_PORT`.

## 5. Acceptance Criteria Summary

| Requirement | Criteria | Primary verification |
|---|---|---|
| FR-01 | AC-1.1..AC-1.10 | integration tests |
| FR-02 | AC-2.1..AC-2.7 | unit and integration tests |
| FR-03 | AC-3.1..AC-3.6 | unit and integration tests |
| FR-04 | AC-4.1..AC-4.5 | integration and route-dependency tests |
| FR-05 | AC-5.1..AC-5.4 | integration tests |
| FR-06 | AC-6.1..AC-6.8 | unit tests, `lint-imports` |
| FR-07 | AC-7.1..AC-7.10 | migration tests on a SQLite file |
| FR-08 | AC-8.1..AC-8.5 | async unit and integration tests |
| FR-09 | AC-9.1..AC-9.8 | integration tests |
| FR-10 | AC-10.1..AC-10.6 | integration tests |
| NFR-01 | AC-N1.1..AC-N1.4 | `pytest-benchmark`, SQL statement count |
| NFR-02 | AC-N2.1..AC-N2.7 | `bandit`, grep, tests |
| NFR-03 | AC-N3.1..AC-N3.6 | tests, `ast-error-handling` |
| NFR-04 | AC-N4.1..AC-N4.3 | unit tests |
| NFR-05 | AC-N5.1..AC-N5.2 | `ast-docstrings`, OpenAPI test |
| NFR-06 | AC-N6.1..AC-N6.5 | `lint-imports` |
| NFR-07 | AC-N7.1..AC-N7.5 | `pip-licenses`, SBOM check |
| NFR-08 | AC-N8.1..AC-N8.3 | `mutmut` |
| NFR-09 | AC-N9.1..AC-N9.7 | `pytest -q`, `ast-assertions` |
| NFR-10 | AC-N10.1..AC-N10.4 | `pytest-cov` |
| NFR-11 | AC-N11.1..AC-N11.4 | readability scan and tests |
| NFR-12 | AC-N12.1..AC-N12.3 | `make verify-system` |

## 6. Out-of-Scope

SPEC.md has no out-of-scope section; this SRS adds no exclusions.

## 7. Open Issues

FR-01-deferred: resolved — the command injection blacklist is `;` `|` `&` `$` `>` `<` and backtick; newline is not part of it (same as round 1 FR-01)

FR-01-deferred-2: resolved — the validation rules apply to `command`; `name` is optional and must be unique when given

FR-01-deferred-3: resolved — 204 with no body

FR-01-deferred-4: resolved — reject with 409

FR-01-deferred-5: resolved — newest first

FR-01-deferred-6: resolved — no; the `tags` tables exist in the schema only

FR-02-deferred: resolved — any non-running task is accepted as a new run; `running` is rejected with 409

FR-02-deferred-2: resolved — last 2000 characters each

FR-06-deferred: resolved — sample tasks only, no API keys

FR-07-deferred: resolved — v1 creates and drops three tables: `tasks`, `api_keys`, `rate_buckets`

FR-09-deferred: resolved — p50, p95 and p99

NFR-99 (a): Resolve SPEC.md:188 ambiguity in NFR-02 — ambiguous between a literal substring match of `exec(` (which also matches the `asyncio.create_subprocess_exec(` call that FR-02 requires) and calls to the builtins `eval` / `exec`; the test `test_nfr02_no_shell_eval_exec` measures the builtin-call reading.

NFR-99 (b): Resolve SPEC.md:239 ambiguity in NFR-07 — ambiguous between the runtime dependency tree (direct + transitive) and every package `pip-licenses --with-system` lists in the environment; the test `test_nfr07_runtime_dependency_licenses` measures the runtime tree.

Prompt-injection scan of SPEC.md: no injected instruction found.

## 8. Risks

Source: SPEC.md §9 and §10.

| ID | Risk | Impact | Likelihood | Mitigation |
|----|------|--------|------------|------------|
| R1 | v3 資料搬遷遺失資料 | 高 | 中 | 往返可逆性測試以真實 DB 逐欄比對 |
| R2 | SQL injection | 高 | 低 | 禁字串拼接 + ORM/參數化 + grep gate |
| R3 | API key 洩漏 | 高 | 中 | 雜湊儲存 + 常數時間比對 + 明文只印一次 |
| R4 | 403 洩漏資源存在性 | 中 | 中 | 授權判定在資源查詢之前 |
| R5 | N+1 查詢在大表上崩潰 | 高 | 高 | 顯式預載 + SQL 計數斷言 |
| R6 | 錯誤 body 洩漏內部結構 | 中 | 高 | RFC 7807 固定欄位 + detail 白名單 |
| R7 | `CancelledError` 被吞 → 關閉時卡死 | 中 | 中 | 明文禁令 + 測試斷言 |
| R8 | 任務 timeout 留下孤兒進程 | 中 | 中 | `kill()` + `await wait()` |
| R9 | 部署後忘記跑 migration | 高 | 中 | `/readyz` fail closed |
| R10 | 連線池耗盡 | 中 | 中 | `pool_pre_ping` + 併發上限 |
| R11 | transitive 依賴引入不相容 license | 中 | 中 | lock 檔 + 全樹掃描 |
| R12 | rate bucket 競態導致超放行 | 低 | 中 | 單一交易 + row-level lock |

「async 為本輪新變數」: false positives or misses of `ast-error-handling` / `ast-assertions` on async syntax 「應記入 Phase 4 的 bug hunt,不得靜默繞過」 (SPEC.md §10).

## 9. Glossary

| Term | Definition |
|------|------------|
| scope | Permission level of an API key: `read` < `write` < `admin` |
| token bucket (令牌桶) | Per-token rate limiter with capacity and refill rate |
| problem+json | RFC 7807 `application/problem+json` error body |
| revision | One Alembic migration step (v1, v2, v3) |
| graceful drain | Waiting for in-flight tasks at shutdown, up to `TASKQ_DRAIN_TIMEOUT` |
| N+1 | SQL statement count that grows with the number of rows returned |

## FR Block (machine-readable)

```json
{
  "version": "1.0",
  "created_at": "2026-12-28",
  "phase": 1,
  "project": "taskq-api",
  "functional_requirements": [
    {"id": "FR-01", "description": "任務資源 CRUD API", "implementation_functions": ["taskq_api.api.tasks", "taskq_api.service.tasks"], "verification_method": "integration tests"},
    {"id": "FR-02", "description": "任務執行端點", "implementation_functions": ["taskq_api.api.runs", "taskq_api.service.runner"], "verification_method": "unit and integration tests"},
    {"id": "FR-03", "description": "API Key 認證", "implementation_functions": ["taskq_api.service.auth"], "verification_method": "unit and integration tests"},
    {"id": "FR-04", "description": "Scope 授權", "implementation_functions": ["taskq_api.service.auth"], "verification_method": "integration and route-dependency tests"},
    {"id": "FR-05", "description": "流量控制", "implementation_functions": ["taskq_api.service.rate_limit"], "verification_method": "integration tests"},
    {"id": "FR-06", "description": "持久化層與交易邊界", "implementation_functions": ["taskq_api.repository.session"], "verification_method": "unit tests and lint-imports"},
    {"id": "FR-07", "description": "Schema Migration(Alembic 三步演進)", "implementation_functions": ["migrations/versions/v3_split_results.py"], "verification_method": "migration tests on a SQLite file"},
    {"id": "FR-08", "description": "非同步執行器", "implementation_functions": ["taskq_api.service.runner"], "verification_method": "async unit and integration tests"},
    {"id": "FR-09", "description": "健康檢查與可觀測性", "implementation_functions": ["taskq_api.api.health", "taskq_api.service.metrics"], "verification_method": "integration tests"},
    {"id": "FR-10", "description": "錯誤契約(RFC 7807)", "implementation_functions": ["taskq_api.errors"], "verification_method": "integration tests"}
  ],
  "non_functional_requirements": [
    {"id": "NFR-01", "type": "performance", "description": "效能與查詢效率", "test_method": "pytest-benchmark and SQL statement count", "targets": [{"ac": "AC-N1.1", "statistic": "p95", "op": "<", "value": 30, "unit": "ms", "spec_ref": "SPEC.md:180"}, {"ac": "AC-N1.2", "statistic": "p95", "op": "<", "value": 80, "unit": "ms", "spec_ref": "SPEC.md:181"}]},
    {"id": "NFR-02", "type": "security", "description": "HTTP 與資料層安全", "test_method": "bandit, grep and tests"},
    {"id": "NFR-03", "type": "reliability", "description": "錯誤處理、交易與非同步正確性", "test_method": "tests and ast-error-handling"},
    {"id": "NFR-04", "type": "security", "description": "敏感資料遮蔽", "test_method": "unit tests"},
    {"id": "NFR-05", "type": "documentation", "description": "文件覆蓋", "test_method": "ast-docstrings and OpenAPI test"},
    {"id": "NFR-06", "type": "layering", "description": "架構分層契約", "test_method": "lint-imports"},
    {"id": "NFR-07", "type": "licensing", "description": "依賴與授權合規", "test_method": "pip-licenses and SBOM check"},
    {"id": "NFR-08", "type": "mutation", "description": "變異測試", "test_method": "mutmut"},
    {"id": "NFR-09", "type": "verifiability", "description": "驗證真實性(零 skip 鐵律)", "test_method": "pytest -q and ast-assertions"},
    {"id": "NFR-10", "type": "integration", "description": "整合覆蓋", "test_method": "pytest-cov on the integration suite"},
    {"id": "NFR-11", "type": "maintainability", "description": "可讀性", "test_method": "readability scan and size checks"},
    {"id": "NFR-12", "type": "deployability", "description": "系統驗證目標", "test_method": "make verify-system"}
  ]
}
```
