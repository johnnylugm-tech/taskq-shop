# Software Architecture Document (SAD) — `taskq-api`

Sources: `SPEC.md` v1.0.0, `01-requirements/SRS.md`.

## 1. Architecture Overview

`taskq-api` is a single ASGI service (Python 3.11, FastAPI) that stores tasks in a relational
database (SQLite for development and test, PostgreSQL for production) and runs their commands as
subprocesses. A second entry point, `python -m taskq_api`, provides `migrate`, `seed`,
`healthcheck` and `key create`.

Layers (NFR-06): `api > service > repository > models`. `config` and `errors` are independent
leaf modules. `app.py`, `__main__.py` and `logging_setup.py` are composition modules above the layers.

### 1.1 System Verification Target

**Makefile target**: `verify-system`

**Exercises**, in order, stopping at the first non-zero exit (no `|| true`, no leading `-`), against a temporary SQLite file:

1. `alembic upgrade head`
2. the full test suite
3. start the service through `make run` (D-9), smoke `GET /healthz` and `GET /readyz`, stop it
4. `alembic downgrade base`, then `alembic upgrade head`
5. print `verify-system: PASS`

High-risk modules executed for real: `taskq_api.service.runner` (the whole subpackage), `taskq_api.service.auth`,
`taskq_api.repository.session`, `migrations/versions/v3_split_results.py`.

### 1.2 Decisions not fixed by SPEC.md

SPEC.md has no §6 (it goes from §5 to §7), so there is no canonical directory tree. The tree in §2.1
is derived from the module names in SPEC.md §10, the layer contract in NFR-06 and the SRS FR block.

| ID | Decision | Reason |
|----|----------|--------|
| D-1 | `models/` holds plain dataclasses and enums. SQLAlchemy declarative classes live in `repository/orm.py`. | NFR-06 forbids `sqlalchemy` outside `repository`. |
| D-2 | The `sqlalchemy` forbidden contract sets `include_external_packages = True` and `allow_indirect_imports = True`. | NFR-06 forbids importing it. Without the second option the legal chain `service → repository → sqlalchemy` fails the contract. No `ignore_imports` is used. |
| D-3 | `POST …/run` moves the task to `running` atomically when the run is accepted, including while it waits for a worker. | Makes the 409 rule (AC-2.1) race-free across workers. |
| D-4 | `rate_buckets` has an extra column `rejected_total`. | `/v1/metrics` rejection count (FR-09) must be consistent across workers. |
| D-5 | v3 downgrade writes all result rows of a task, including their ids, into `tasks.result_json` as a JSON array. v3 upgrade reads that format (a single object counts as one element). | A task can have several runs; round-trip must lose nothing (AC-7.6). |
| D-6 | Synchronous SQLAlchemy `Session` work runs off the event loop through `service/dbcall.py`. | Endpoints are `async def`; FR-06 specifies `Session`. |
| D-7 | Subprocesses receive an environment without any `TASKQ_*` variable. | A task such as `env` would otherwise read `TASKQ_DB_URL` (NFR-04). |
| D-8 | The PostgreSQL driver is `pg8000` (URL scheme `postgresql+pg8000://`). | Synchronous (D-6) and BSD-3-Clause; `psycopg` and `psycopg2` are LGPL, outside AC-N7.2. Licences of its dependency tree are checked by `pip-licenses`. |
| D-9 | The `Makefile` target `run` starts `uvicorn taskq_api.app:app --host "${TASKQ_HOST:-127.0.0.1}" --port "${TASKQ_PORT:-8000}"` (each `$` doubled in the recipe). | The uvicorn CLI does not read `config.py`, and an ASGI app cannot set its own listen address (AC-9.6). |

## 2. Module Design

### 2.1 Directory Structure

```
alembic.ini  .importlinter  Makefile  .env.example  pyproject.toml
requirements.txt  requirements.lock  requirements-dev.txt
migrations/
├── env.py
└── versions/
    ├── v1_initial.py
    ├── v2_tags.py
    └── v3_split_results.py
03-development/src/taskq_api/
├── __init__.py  __main__.py  app.py  config.py  errors.py  logging_setup.py
├── api/         __init__ deps schemas tasks runs health metrics problem middleware
├── service/     __init__ auth rate_limit tasks metrics health admin dbcall
│   └── runner/  __init__ runs process          (execution subpackage)
├── repository/  __init__ session orm tasks results keys rate_buckets migration_state
└── models/      __init__ records redaction correlation
03-development/tests/   (unit, integration/)
```

`pyproject.toml` makes `taskq_api` installable from `03-development/src`, and `requirements-dev.txt` lists `-e .`,
so the commands SPEC.md states (`uvicorn taskq_api.app:app`, `python -m taskq_api`) run without `PYTHONPATH`.

Every directory holds at most 15 files and fewer than 10 source modules besides `__init__`. Each file stays at or below 400 lines, each function at CC ≤ 10,
each handler at 40 lines or fewer (NFR-11). The execution modules form the
subpackage `service/runner/` to bound their community; its `__init__` keeps the SPEC.md §10 module name
`taskq_api.service.runner`. The 50-node community cap itself can only be measured once code exists.

### 2.2 Composition and leaf modules

| Module | Responsibility | External interface | Depends on |
|--------|----------------|--------------------|------------|
| `taskq_api.app` | Build the app, register routers, middleware, error handlers, lifespan (runner start and drain) | `app` | api, service, config, logging_setup |
| `taskq_api.__main__` | CLI: `migrate`, `seed`, `healthcheck`, `key create --scope` | argv, exit code | service, config, errors, logging_setup |
| `taskq_api.config` | Read the 12 `TASKQ_*` variables | `Settings`, `load_settings()` | stdlib |
| `taskq_api.errors` | Domain exceptions with status, `type` URI, title and safe `detail` | `AppError` and subclasses | stdlib |
| `taskq_api.logging_setup` | json/text logging with level, redaction filter, correlation id | `configure_logging(settings)` | config, models |

The listen address is applied outside the Python package by the `Makefile` target `run` (D-9, AC-9.6).
Its defaults equal those of `Settings`. A bare `uvicorn taskq_api.app:app` without flags ignores
`TASKQ_HOST` and `TASKQ_PORT`; operators use `make run` or pass the same flags.

### 2.3 `api/` (HTTP only; no business rules)

| Module | Responsibility |
|--------|----------------|
| `api.deps` | `guard`: the one authentication, rate-limit and scope dependency for every `/v1` route; request-scoped unit of work (from `repository.session.open_unit_of_work`) |
| `api.schemas` | pydantic v2 models: `TaskCreate` (`extra="forbid"`), `TaskOut`, `TaskPage`, `RunAccepted`, `RunOut`, `MetricsOut` |
| `api.tasks` | `POST/GET/DELETE /v1/tasks…` |
| `api.runs` | `POST /v1/tasks/{id}/run`, `GET /v1/tasks/{id}/runs` |
| `api.health` | `GET /healthz`, `GET /readyz` (no guard) |
| `api.metrics` | `GET /v1/metrics` |
| `api.problem` | Exception handlers that render RFC 7807, including framework 404/405/422 |
| `api.middleware` | Correlation id, `X-Correlation-Id`, last-resort 500, CORS with problem+json preflight rejection |

Every route declares `summary` and `description` (NFR-05).

Starlette's `CORSMiddleware` answers a rejected preflight with a plain-text 400, which breaks AC-10.1.
`api.middleware` subclasses it and renders that rejection through `api.problem` as 403
`/errors/forbidden` (AC-10.5 has no 400 row). The correlation-id middleware wraps the CORS middleware, so
the rejection also carries `correlation_id`.

### 2.4 `service/` (business logic; never holds a `Session`, never imports `sqlalchemy`)

| Module | Responsibility |
|--------|----------------|
| `service.auth` | SHA-256 hashing, `hmac.compare_digest`, revocation, scope hierarchy |
| `service.rate_limit` | Token-bucket refill and consume, `Retry-After` |
| `service.tasks` | Validation (empty, length, NUL, UTF-8, blacklist, name), create, get, list, cursor codec, delete |
| `service.runner` (`__init__`) | `TaskGroup` with a fixed worker pool and queue, outcome recording, graceful drain |
| `service.runner.runs` | Accept a run, hand it to the runner, list run history |
| `service.runner.process` | `create_subprocess_exec`, timeout, kill and reap, bounded redacted output tails |
| `service.metrics` | Counts by status, p50/p95/p99, rejection total |
| `service.health` | Readiness: database reachable and revision equals head |
| `service.admin` | Key creation, sample-task seed, migrate |
| `service.dbcall` | Run a blocking unit of work in a thread; shield it, then re-raise cancellation |

### 2.5 `repository/` (the only package that imports `sqlalchemy`)

| Module | Responsibility |
|--------|----------------|
| `repository.session` | Engine (`pool_size`, `pool_pre_ping=True`), unit of work, commit/rollback context manager, write-lock transaction |
| `repository.orm` | Declarative tables |
| `repository.tasks` | Task queries, keyset pagination, conditional status updates, delete |
| `repository.results` | Result insert, history, duration data |
| `repository.keys` | Key insert and lookup |
| `repository.rate_buckets` | Locked bucket read and update, rejection counter |
| `repository.migration_state` | Current revision, head, `upgrade head` |

Repository functions take ORM rows in and return `models` records, so no ORM object leaves the layer.

### 2.6 `models/` (pure, no I/O)

| Module | Responsibility |
|--------|----------------|
| `models.records` | `Task`, `RunResult`, `ApiKey`, `Bucket`, `Scope`, `TaskStatus` |
| `models.redaction` | Line-based secret redaction (NFR-04), used by every layer |
| `models.correlation` | Correlation-id context variable |

### 2.7 `migrations/`

| Revision | Upgrade | Downgrade |
|----------|---------|-----------|
| `v1_initial` | `tasks` (with `result_json`), `api_keys`, `rate_buckets`; pagination indexes on `(created_at, id)` and `(status, created_at, id)` | drop the three tables |
| `v2_tags` | `tags`, `task_tags`, unique index on `tasks.name` (NULLs allowed) | drop them; v1 data untouched |
| `v3_split_results` | create `task_results`, copy from `result_json`, drop the column | add the column, copy back (D-5), drop the table |

The data copy uses set-based static SQL per dialect (SQLite JSON functions, PostgreSQL `jsonb`), so online
runs and offline SQL generation (AC-7.8) follow one path. Unparseable `result_json` aborts the revision.
`migrations/env.py` enables transactional DDL on SQLite (explicit `BEGIN`), so a failed revision rolls
back to the previous one (AC-N3.6).

### 2.8 FR → module mapping

| FR | Modules |
|----|---------|
| FR-01 | `api.tasks`, `api.schemas`, `service.tasks`, `repository.tasks` |
| FR-02 | `api.runs`, `service.runner.runs`, `service.runner`, `service.runner.process`, `repository.results` |
| FR-03 | `service.auth`, `api.deps`, `repository.keys`, `service.admin`, `__main__` |
| FR-04 | `service.auth`, `api.deps` |
| FR-05 | `service.rate_limit`, `repository.rate_buckets`, `api.deps` |
| FR-06 | `repository.session`, `repository.orm`, `service.admin` (seed) |
| FR-07 | `migrations.versions.v1_initial`, `migrations.versions.v2_tags`, `migrations.versions.v3_split_results`, `repository.migration_state` |
| FR-08 | `service.runner`, `service.runner.process`, `app` |
| FR-09 | `api.health`, `api.metrics`, `service.health`, `service.metrics`, `repository.migration_state` |
| FR-10 | `errors`, `api.problem`, `api.middleware` |

Module names are relative to `taskq_api.` except `migrations.*`.

## 3. Interfaces and Data Flows

### 3.1 Module dependencies (acyclic)

```mermaid
graph TD
    entry["app / __main__"] --> api
    entry --> service
    api --> service
    api --> repository
    service --> repository
    repository --> models
    api --> models
    service --> models
    api --> errors
    service --> errors
    repository --> errors
    entry --> config
    entry --> errors
    api --> config
    service --> config
    repository --> config
    entry --> logging_setup
    logging_setup --> config
    logging_setup --> models
```

`api --> repository` is only `api.deps` opening the request's unit of work; routers make no repository calls.
`__main__` reaches the database only through `service`. `config`, `errors` and `models` import no other
`taskq_api` module outside their own package. Within `service`, execution edges are
`runner.runs → runner → runner.process` and calls into the leaf `dbcall`; nothing points back
(`runner/__init__` does not import `runner.runs`).

### 3.2 HTTP interface

| Method and path | Scope | Success | Errors |
|-----------------|-------|---------|--------|
| `POST /v1/tasks` | write | 201 | 401 403 409 422 429 |
| `GET /v1/tasks/{id}` | read | 200 | 401 403 404 429 |
| `GET /v1/tasks?status&limit&cursor` | read | 200 | 401 403 422 429 |
| `DELETE /v1/tasks/{id}` | admin | 204 | 401 403 404 409 429 |
| `POST /v1/tasks/{id}/run` | write | 202 `{run_id}` | 401 403 404 409 429 |
| `GET /v1/tasks/{id}/runs` | read | 200 | 401 403 404 429 |
| `GET /v1/metrics` | admin | 200 | 401 403 429 |
| `GET /healthz` | none | 200 | — |
| `GET /readyz` | none | 200 | 503 |

Any route can also return 500 `/errors/internal`. `limit` defaults to 50 with a maximum of 200. The
cursor is an opaque encoding of `(created_at, id)`, newest first; a malformed cursor is 422.

### 3.3 Key internal interfaces

```python
# repository.session
def open_unit_of_work() -> UnitOfWork: ...          # one Session per request, private
UnitOfWork.transaction(write_lock: bool = False) -> ContextManager[Repositories]

# api.deps
async def guard(security_scopes: SecurityScopes, ...) -> ApiKey   # used as Security(guard, scopes=[...])

# service.runner (package __init__)
Runner.submit(run_id: str, task_id: str) -> None
Runner.drain(timeout: float) -> None

# service.runner.process
async def run_command(command: str, timeout: float) -> Outcome
```

### 3.4 Authenticated request

```mermaid
sequenceDiagram
    Client->>api.middleware: request + X-API-Key
    api.middleware->>api.tasks: forward with correlation id
    api.tasks->>api.deps: Security(guard), resolved before the handler body
    api.deps->>service.auth: authenticate (transaction 1)
    api.deps->>service.rate_limit: consume (locked transaction, committed)
    api.deps->>service.auth: check scope
    api.deps-->>api.tasks: authorised key and unit of work
    api.tasks->>service.tasks: business call (own transaction)
    service.tasks->>repository.tasks: query
    repository.tasks-->>service.tasks: record
    service.tasks-->>api.tasks: record or AppError
    api.tasks-->>Client: response schema or problem+json
```

All transactions of a request use the same `Session`. The bucket transaction commits before the handler
runs, so the lock is short and a rejection count survives the 429. Authentication, rate limit and scope
are decided before any resource lookup (AC-4.4). On PostgreSQL the bucket row is locked with
`SELECT … FOR UPDATE`. SQLite has no row locks, so that transaction uses `BEGIN IMMEDIATE`.
The bucket row is created with the key.

### 3.5 Task execution

```mermaid
sequenceDiagram
    Client->>api.runs: POST /v1/tasks/{id}/run
    api.runs->>service.runner.runs: accept
    service.runner.runs->>repository.tasks: set running where status != running
    service.runner.runs->>service.runner: submit(run_id, task_id)
    api.runs-->>Client: 202 {run_id}
    service.runner->>service.runner.process: run_command (worker)
    service.runner.process-->>service.runner: exit code, redacted tails, duration
    service.runner->>repository.results: insert result and set final status (one transaction)
```

- The runner starts exactly `TASKQ_MAX_CONCURRENT` workers in one `TaskGroup`; excess runs wait in a queue.
- `run_id` is the id of the `task_results` row written when the run ends.
- `service.runner.process` uses `shlex.split`, never a shell, starts a new process session, and wraps the wait in
  `asyncio.wait_for`. On timeout or cancellation it kills the process group, calls `process.kill()`, then
  `await process.wait()`.
- Output is consumed as a stream: each line is redacted first, then only the last 2000 characters are kept.
  A line longer than the read buffer limit becomes `[REDACTED]`.
- Shutdown: stop accepting, wait up to `TASKQ_DRAIN_TIMEOUT`, cancel the rest, mark running and queued
  runs `interrupted`, re-raise `CancelledError`.

### 3.6 Known limitations

- A process crash leaves tasks in `running`; SPEC.md defines no recovery, so none is designed.
- The run queue is in memory and per worker process; concurrency is capped per process.

## 4. Non-Functional Requirement Handling

| NFR | Design | Verification |
|-----|--------|--------------|
| NFR-01 performance | Keyset pagination with indexes; list returns no relations, so its statement count is constant; `selectinload` wherever relations are read; DB work off the event loop | `pytest-benchmark` p95 < 30 ms (get) and < 80 ms (list 50) at 10,000 rows; SQL statement counter |
| NFR-02 security | §6; ORM or bound parameters only; CORS allow-list empty by default | grep, `bandit`, tests |
| NFR-03 error handling | Transaction context manager; no bare `except`; `except Exception` only at the middleware and runner job boundaries, both logging; `CancelledError` re-raised; readiness performs one attempt per request | tests, `ast-error-handling` |
| NFR-04 redaction | `models.redaction` applied to tails before storage, to log records by filter, and to error bodies; DB URL never formatted into messages; D-7 | unit and integration tests |
| NFR-05 documentation | Docstring with `[FR-XX]`/`[NFR-XX]` on every public object; route `summary` and `description` | docstring scan, `/openapi.json` test |
| NFR-06 layering | `.importlinter`: layers contract, independence of `config`/`errors`, forbidden `sqlalchemy` (D-2) from `api`, `service`, `models`, `config`, `errors`, `app`, `__main__`, `logging_setup` | `lint-imports` exit 0 and a negative test |
| NFR-07 licensing | `==` pins, `requirements.lock`, permitted licences only, SBOM at `08-config/SBOM.json` | `pip-licenses`, SBOM test |
| NFR-08 mutation | `service/` and `repository/` scope, recorded in `.methodology/harness_config.json` | `mutmut` score ≥ 70 |
| NFR-09 verifiability | Real SQLite files for migrations; no skips; dependencies injectable without replacing high-risk modules | `pytest -q`, assertion scan |
| NFR-10 integration | App built from settings; tests use `httpx.ASGITransport`. `ASGITransport` does not run lifespan, so the test fixture enters the app lifespan itself | integration coverage ≥ 80% |
| NFR-11 readability | Small single-purpose modules (§2) | MI ≥ 80, CC ≤ 10, size checks |
| NFR-12 verify target | §1.1 | `make verify-system` |

Cost: no SPEC.md requirement sets a cost target. The design adds no runtime service beyond the database.
`/v1/metrics` reads all stored durations, so its cost grows with run history.

## 5. SAB Block (machine-readable)

<!-- SAB:START -->
```yaml
sab:
  version: "1.0"
  created_at: "2026-12-29"
  phase: 2
  project: "taskq-api"
  layers:
    - name: composition
      modules:
        - "taskq_api.app"
        - "taskq_api.__main__"
        - "taskq_api.logging_setup"
      allowed_dependencies: ["api", "service", "models", "config", "errors"]
    - name: api
      modules:
        - "taskq_api.api"
        - "taskq_api.api.deps"
        - "taskq_api.api.schemas"
        - "taskq_api.api.tasks"
        - "taskq_api.api.runs"
        - "taskq_api.api.health"
        - "taskq_api.api.metrics"
        - "taskq_api.api.problem"
        - "taskq_api.api.middleware"
      allowed_dependencies: ["service", "repository", "models", "config", "errors"]
    - name: service
      modules:
        - "taskq_api.service"
        - "taskq_api.service.auth"
        - "taskq_api.service.rate_limit"
        - "taskq_api.service.tasks"
        - "taskq_api.service.metrics"
        - "taskq_api.service.health"
        - "taskq_api.service.admin"
        - "taskq_api.service.dbcall"
        - "taskq_api.service.runner"
        - "taskq_api.service.runner.runs"
        - "taskq_api.service.runner.process"
      allowed_dependencies: ["repository", "models", "config", "errors"]
    - name: repository
      modules:
        - "taskq_api.repository"
        - "taskq_api.repository.session"
        - "taskq_api.repository.orm"
        - "taskq_api.repository.tasks"
        - "taskq_api.repository.results"
        - "taskq_api.repository.keys"
        - "taskq_api.repository.rate_buckets"
        - "taskq_api.repository.migration_state"
        - "migrations.env"
        - "migrations.versions"
        - "migrations.versions.v1_initial"
        - "migrations.versions.v2_tags"
        - "migrations.versions.v3_split_results"
      allowed_dependencies: ["models", "config", "errors"]
    - name: models
      modules:
        - "taskq_api.models"
        - "taskq_api.models.records"
        - "taskq_api.models.redaction"
        - "taskq_api.models.correlation"
      allowed_dependencies: []
    - name: config
      modules:
        - "taskq_api.config"
      allowed_dependencies: []
    - name: errors
      modules:
        - "taskq_api.errors"
      allowed_dependencies: []
  allowed_dependencies:
    - {from: composition, to: api}
    - {from: composition, to: service}
    - {from: composition, to: models}
    - {from: composition, to: config}
    - {from: composition, to: errors}
    - {from: api, to: service}
    - {from: api, to: repository}
    - {from: api, to: models}
    - {from: api, to: config}
    - {from: api, to: errors}
    - {from: service, to: repository}
    - {from: service, to: models}
    - {from: service, to: config}
    - {from: service, to: errors}
    - {from: repository, to: models}
    - {from: repository, to: config}
    - {from: repository, to: errors}
  quality_targets:
    max_complexity: 10
    min_coverage: 100
    min_maintainability_index: 80
  nfr_dimension_mapping: {}
  nfr_traceability:
    NFR-01:
      type: performance
      dimension: performance
      target: "p95 < 30 ms for GET task and < 80 ms for list of 50 at 10,000 rows; constant SQL statement count"
      module: "taskq_api.repository.tasks"
    NFR-02:
      type: security
      dimension: security
      target: "bandit 0 HIGH and 0 MEDIUM; no shell=True, eval, exec or string-built SQL; hashed API keys; CORS deny by default"
      module: "taskq_api.service.auth"
    NFR-03:
      type: reliability
      dimension: error_handling
      target: "commit or rollback per request; no bare except; CancelledError re-raised; no orphan subprocess"
      module: "taskq_api.repository.session"
    NFR-04:
      type: security
      dimension: security
      target: "secret lines replaced with [REDACTED]; database URL never logged; API key plaintext never persisted"
      module: "taskq_api.models.redaction"
    NFR-05:
      type: documentation
      dimension: documentation
      target: ">= 100% public docstring coverage with [FR-XX]/[NFR-XX]; every route has summary and description"
      module: "taskq_api.api.tasks"
    NFR-06:
      type: layering
      dimension: architecture_constraints
      target: "lint-imports exit 0; sqlalchemy imported only by repository"
      module: "taskq_api.repository.orm"
    NFR-07:
      type: licensing
      dimension: license_compliance
      target: "all runtime and transitive dependencies pinned, permitted licences only, SBOM at 08-config/SBOM.json"
      module: "taskq_api.app"
    NFR-08:
      type: mutation
      dimension: mutation_testing
      target: "mutation score >= 70 on service and repository"
      module: "taskq_api.service.tasks"
      scope_layers: ["service", "repository"]
    NFR-09:
      type: testability
      dimension: test_assertion_quality
      target: "0 skipped tests; 0 test functions without assert"
      module: "taskq_api.app"
    NFR-10:
      type: integration
      dimension: integration_coverage
      target: ">= 80% line coverage from 03-development/tests/integration"
      module: "taskq_api.app"
    NFR-11:
      type: maintainability
      dimension: readability
      target: "MI >= 80; CC <= 10; file <= 400 lines; directory <= 15 files; handler <= 40 lines"
      module: "taskq_api.service.tasks"
    NFR-12:
      type: verifiability
      dimension: execute_verification_target
      target: "make verify-system exits 0 and prints verify-system: PASS"
      module: "taskq_api.app"
  advisory_only: []
  gate_score_overrides: {}
  fr_module_traceability:
    FR-01: ["taskq_api.api.tasks", "taskq_api.api.schemas", "taskq_api.service.tasks", "taskq_api.repository.tasks"]
    FR-02: ["taskq_api.api.runs", "taskq_api.service.runner.runs", "taskq_api.service.runner", "taskq_api.service.runner.process", "taskq_api.repository.results"]
    FR-03: ["taskq_api.service.auth", "taskq_api.api.deps", "taskq_api.repository.keys", "taskq_api.service.admin", "taskq_api.__main__"]
    FR-04: ["taskq_api.service.auth", "taskq_api.api.deps"]
    FR-05: ["taskq_api.service.rate_limit", "taskq_api.repository.rate_buckets", "taskq_api.api.deps"]
    FR-06: ["taskq_api.repository.session", "taskq_api.repository.orm", "taskq_api.service.admin"]
    FR-07: ["migrations.versions.v1_initial", "migrations.versions.v2_tags", "migrations.versions.v3_split_results", "taskq_api.repository.migration_state"]
    FR-08: ["taskq_api.service.runner", "taskq_api.service.runner.process", "taskq_api.app"]
    FR-09: ["taskq_api.api.health", "taskq_api.api.metrics", "taskq_api.service.health", "taskq_api.service.metrics", "taskq_api.repository.migration_state"]
    FR-10: ["taskq_api.errors", "taskq_api.api.problem", "taskq_api.api.middleware"]
  architecture_constraints:
    - id: layered_architecture
      executor: import-linter
      contract_type: layers
      contract_name: layered_architecture
      source_modules: ["taskq_api.api", "taskq_api.service", "taskq_api.repository", "taskq_api.models"]
    - id: config_errors_independent
      executor: import-linter
      contract_type: independence
      contract_name: config_errors_independent
      source_modules: ["taskq_api.config", "taskq_api.errors"]
    - id: sqlalchemy_only_in_repository
      executor: import-linter
      contract_type: forbidden
      contract_name: sqlalchemy_only_in_repository
      source_modules: ["taskq_api.api", "taskq_api.service", "taskq_api.models", "taskq_api.config", "taskq_api.errors", "taskq_api.app", "taskq_api.__main__", "taskq_api.logging_setup"]
      forbidden_modules: ["sqlalchemy"]
  decision_issues:
    - {id: FR-01-deferred, status: resolved, blocks_phase: 3, resolution_ref: "01-requirements/SRS.md"}
    - {id: FR-01-deferred-2, status: resolved, blocks_phase: 3, resolution_ref: "01-requirements/SRS.md"}
    - {id: FR-01-deferred-3, status: resolved, blocks_phase: 3, resolution_ref: "01-requirements/SRS.md"}
    - {id: FR-01-deferred-4, status: resolved, blocks_phase: 3, resolution_ref: "01-requirements/SRS.md"}
    - {id: FR-01-deferred-5, status: resolved, blocks_phase: 3, resolution_ref: "01-requirements/SRS.md"}
    - {id: FR-01-deferred-6, status: resolved, blocks_phase: 3, resolution_ref: "01-requirements/SRS.md"}
    - {id: FR-02-deferred, status: resolved, blocks_phase: 3, resolution_ref: "01-requirements/SRS.md"}
    - {id: FR-02-deferred-2, status: resolved, blocks_phase: 3, resolution_ref: "01-requirements/SRS.md"}
    - {id: FR-06-deferred, status: resolved, blocks_phase: 3, resolution_ref: "01-requirements/SRS.md"}
    - {id: FR-07-deferred, status: resolved, blocks_phase: 3, resolution_ref: "01-requirements/SRS.md"}
    - {id: FR-09-deferred, status: resolved, blocks_phase: 3, resolution_ref: "01-requirements/SRS.md"}
  high_risk_modules:
    - "taskq_api.service.runner"
    - "taskq_api.service.runner.runs"
    - "taskq_api.service.runner.process"
    - "taskq_api.service.auth"
    - "taskq_api.repository.session"
    - "migrations.versions.v3_split_results"
  required_artifacts:
    - {path: ".importlinter", required_by_phase: 3}
    - {path: ".env.example", required_by_phase: 3}
    - {path: "alembic.ini", required_by_phase: 3}
    - {path: "Makefile", required_by_phase: 3}
    - {path: "requirements.txt", required_by_phase: 3}
    - {path: "requirements.lock", required_by_phase: 3}
    - {path: "requirements-dev.txt", required_by_phase: 3}
    - {path: "pyproject.toml", required_by_phase: 3}
    - {path: "03-development/src/migrations/env.py", required_by_phase: 3}
    - {path: "03-development/src/migrations/versions/v1_initial.py", required_by_phase: 3}
    - {path: "03-development/src/migrations/versions/v2_tags.py", required_by_phase: 3}
    - {path: "03-development/src/migrations/versions/v3_split_results.py", required_by_phase: 3}
    - {path: ".methodology/harness_config.json", required_by_phase: 3}
    - {path: "08-config/SBOM.json", required_by_phase: 3}
```
<!-- SAB:END -->

## 6. Security Design (STRIDE-lite Threat Model)

<!-- SEC:START -->
```yaml
security_design:
  version: "1.0"
  applicability: full
  justification: ""
  trust_boundaries:
    - id: TB-01
      name: "external HTTP input"
      description: "requests crossing from network clients into the API layer"
    - id: TB-02
      name: "service to subprocess"
      description: "client-supplied command text becomes an operating-system process and its output returns"
    - id: TB-03
      name: "service to database"
      description: "client data and credentials crossing into persistent storage"
    - id: TB-04
      name: "service to observers"
      description: "errors, logs and metrics leaving the service toward clients and operators"
  threats:
    - id: T-01
      boundary: TB-01
      category: spoofing
      description: "missing, forged or revoked API key is used to call /v1"
      mitigation: "single guard dependency, SHA-256 hash lookup, hmac.compare_digest, revoked_at check"
      owner_module: "taskq_api.service.auth"
      nfr: NFR-02
      verified_by: "test_fr03_invalid_api_key_returns_401_problem_json"
    - id: T-02
      boundary: TB-01
      category: elevation_of_privilege
      description: "a lower-scope key performs an operation or probes whether a resource exists"
      mitigation: "scope hierarchy checked in guard before any resource lookup; identical 403 body"
      owner_module: "taskq_api.api.deps"
      nfr: NFR-02
      verified_by: "test_fr04_forbidden_body_identical_for_existing_and_unknown_resource"
    - id: T-03
      boundary: TB-01
      category: denial_of_service
      description: "one key floods the API"
      mitigation: "per-key token bucket in the database under a lock; 429 with Retry-After"
      owner_module: "taskq_api.service.rate_limit"
      verified_by: "test_fr05_bucket_update_single_transaction_with_row_lock"
    - id: T-04
      boundary: TB-01
      category: information_disclosure
      description: "a browser page from another origin reads API responses"
      mitigation: "CORS allow-list from TASKQ_CORS_ORIGINS, empty by default"
      owner_module: "taskq_api.api.middleware"
      nfr: NFR-02
      verified_by: "test_nfr02_cors_rejects_all_origins_by_default"
    - id: T-05
      boundary: TB-02
      category: tampering
      description: "shell metacharacters in a command chain additional programs"
      mitigation: "character blacklist on create; shlex.split with create_subprocess_exec, no shell"
      owner_module: "taskq_api.service.tasks"
      nfr: NFR-02
      verified_by: "test_fr01_rejects_each_injection_blacklist_character"
    - id: T-06
      boundary: TB-02
      category: information_disclosure
      description: "a task prints TASKQ_* variables, including the database URL, into its stored output"
      mitigation: "subprocess environment excludes TASKQ_* variables"
      owner_module: "taskq_api.service.runner.process"
      nfr: NFR-04
      verified_by: "test_sec_t06_subprocess_env_excludes_taskq_variables"
    - id: T-07
      boundary: TB-02
      category: denial_of_service
      description: "long-running, flooding or child-spawning commands exhaust resources or leave orphans"
      mitigation: "worker cap, timeout, process-group kill and reap, bounded output buffer"
      owner_module: "taskq_api.service.runner.process"
      verified_by: "test_fr08_timeout_kills_and_reaps_subprocess_leaving_no_orphan"
    - id: T-08
      boundary: TB-03
      category: tampering
      description: "client input alters SQL statements"
      mitigation: "ORM and bound parameters only; no string-built SQL"
      owner_module: "taskq_api.repository.tasks"
      nfr: NFR-02
      verified_by: "test_nfr02_no_sql_built_by_fstring_percent_or_plus"
    - id: T-09
      boundary: TB-03
      category: information_disclosure
      description: "a database copy reveals usable API keys"
      mitigation: "only the SHA-256 hash is stored; plaintext printed once at creation"
      owner_module: "taskq_api.service.admin"
      nfr: NFR-04
      verified_by: "test_nfr04_api_key_plaintext_never_persisted"
    - id: T-10
      boundary: TB-04
      category: information_disclosure
      description: "error bodies expose SQL, stack traces, paths or schema"
      mitigation: "fixed safe detail per error class; generic 500; validation errors do not echo input"
      owner_module: "taskq_api.api.problem"
      nfr: NFR-02
      verified_by: "test_fr10_internal_error_detail_leaks_no_sql_trace_path_or_schema"
    - id: T-11
      boundary: TB-04
      category: information_disclosure
      description: "secrets or the database URL appear in stored output, logs, errors or metrics"
      mitigation: "line-based redaction on every output path; database URL never logged"
      owner_module: "taskq_api.models.redaction"
      nfr: NFR-04
      verified_by: "test_nfr04_secrets_redacted_in_stored_tails_logs_and_error_bodies"
```
<!-- SEC:END -->

Residual risk: a holder of a `write` key can run any program the service account can run, including reading
local files such as `.env` or the SQLite database. SPEC.md requires command execution and defines no
allow-list or sandbox. Run the service under a least-privilege account.
