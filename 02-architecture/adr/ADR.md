# Architecture Decision Records (ADR) — `taskq-api`

Sources: `SPEC.md` v1.0.0, `01-requirements/SRS.md`, `02-architecture/SAD.md`. `D-n` refers to SAD §1.2.

## ADR-001: Python 3.11 ASGI service on FastAPI, pydantic v2 and uvicorn

### Status
Accepted

### Context
SPEC.md §1 and §2 fix Python 3.11, FastAPI, pydantic v2 and `uvicorn taskq_api.app:app`, with a second entry point `python -m taskq_api`.

### Decision
Use that stack. Plain `uvicorn` is installed, without the `standard` extra. `api.schemas` holds the pydantic models (`TaskCreate` with `extra="forbid"`), and every route declares `summary` and `description`.

Checked on 2026-12-29 by a `pip install --dry-run` resolution and PyPI metadata: fastapi 0.170.1 (MIT), pydantic 2.14.4 (MIT), starlette 1.11.2 (BSD-3-Clause), uvicorn 0.58.0 (BSD-3-Clause). All accept Python 3.11. The exact pins go in `requirements.txt` and `requirements.lock` (ADR-014).

### Consequences
- Positive: request validation and `/openapi.json` come from the same models.
- Negative: FastAPI's own 404/405/422 bodies are not RFC 7807 and must be overridden (ADR-011).
- Negative: fastapi 0.170.1 depends on `opentelemetry-api>=1.44.0` (1.46.2 resolved, Apache-2.0). The project `.venv` holds `opentelemetry-sdk` 1.37.0, which pins `opentelemetry-api==1.37.0`, so installing the runtime set there leaves that pin unsatisfied.

### Alternatives considered
- Starlette alone, Flask or another framework: SPEC.md §2 names FastAPI.
- `uvicorn[standard]`: adds packages to the licence tree for no stated requirement.

## ADR-002: Four layers enforced by import-linter

### Status
Accepted

### Context
NFR-06 requires `api > service > repository > models`, independent `config` and `errors`, and no `sqlalchemy` import outside `repository`. NFR-11 limits file, directory and function size.

### Decision
- The layers of SAD §2, with `app`, `__main__` and `logging_setup` as composition modules above them.
- `models/` holds plain dataclasses and enums; the SQLAlchemy declarative classes are in `repository/orm.py` (D-1). Repository functions return `models` records, never ORM objects.
- `.importlinter` has a layers contract, an independence contract and a forbidden `sqlalchemy` contract with `include_external_packages = True` and `allow_indirect_imports = True`, and no `ignore_imports` (D-2).
- The execution modules form the subpackage `service/runner/`; its `__init__` keeps the SPEC.md §10 name `taskq_api.service.runner`.
- The only `api → repository` use is `api.deps` opening the request's unit of work. Routers make no repository calls.

### Consequences
- Positive: an ORM leak fails `lint-imports`; the legal chain `service → repository → sqlalchemy` still passes.
- Negative: rows are mapped to records by hand.
- Open measurement: the 50-node community cap can only be measured once code exists.

### Alternatives considered
- ORM classes in `models/`: breaks NFR-06.
- A forbidden contract that also follows indirect imports: fails the legal chain.
- Suppressing with `ignore_imports`: NFR-06 forbids wildcard suppression, and none is needed.

## ADR-003: SQLAlchemy 2.x synchronous Session, one per request, run off the event loop

### Status
Accepted

### Context
FR-06 specifies declarative mapping, `Session`, one session per request, commit or rollback by context manager, a connection pool and explicit eager loading. Endpoints are `async def`. The business layer must not hold a `Session`.

### Decision
- `repository.session.open_unit_of_work()` creates one private `Session` per request. `UnitOfWork.transaction(write_lock=False)` commits or rolls back and yields the repositories.
- `service.dbcall` runs each blocking unit of work in a thread, shields it, then re-raises cancellation (D-6).
- Engine: `pool_size=TASKQ_DB_POOL_SIZE`, `pool_pre_ping=True`.
- ORM or bound parameters only. `selectinload` wherever relations are read; the list endpoint reads none.

Checked on 2026-12-29: SQLAlchemy 2.1.10 (MIT), Python 3.11 accepted. Its only unconditional dependency is `typing-extensions`.

### Consequences
- Positive: database I/O does not block the loop; the list statement count is constant (NFR-01).
- Negative: a thread hop per unit of work, and a cancelled request still waits for its running transaction to finish.

### Alternatives considered
- `AsyncSession` with async drivers: FR-06 specifies `Session`.
- Calling `Session` directly in `async def` handlers: blocks the event loop.

## ADR-004: SQLite for development and test, PostgreSQL through pg8000

### Status
Accepted

### Context
SPEC.md §2 requires SQLite (development, test) and PostgreSQL (production) with one ORM model. AC-N7.2 allows only MIT, MIT-0, BSD-2-Clause, BSD-3-Clause, Apache-2.0 and PSF.

### Decision
The PostgreSQL driver is `pg8000`, URL scheme `postgresql+pg8000://` (D-8).

Checked on 2026-12-29: pg8000 1.31.8 (BSD 3-Clause). Its tree is scramp 1.5.0 (MIT-0), asn1crypto 1.5.1 (MIT), python-dateutil 4.0.0 (BSD-3-Clause) and tzdata 2026.6 (Apache-2.0). `psycopg` 3.3.11 is LGPL-3.0-only and `psycopg2-binary` 2.9.13 is LGPL with exceptions, so AC-N7.2 excludes both. The local SQLite library is 3.50.4.

### Consequences
- Positive: synchronous (ADR-003) and inside the licence allow-list; no C extension to build.
- Negative: the URL must name the driver; a bare `postgresql://` URL does not select pg8000.
- Negative: dialect differences remain in locking (ADR-007) and in the data copy (ADR-005).
- Not verified: pg8000 has not been run against a PostgreSQL server here; resolution and licence only were checked.

### Alternatives considered
- `psycopg` / `psycopg2`: licence outside AC-N7.2.
- `asyncpg` (Apache-2.0): async only, does not fit the synchronous `Session`.

## ADR-005: Three Alembic revisions with a set-based, reversible data migration

### Status
Accepted

### Context
FR-07 requires v1, v2, v3, each with a working downgrade, and no data loss across `downgrade -1` and `upgrade head`. NFR-03 requires a failed revision to leave the previous one in place. AC-7.8 tests offline SQL.

### Decision
- `v1_initial`: `tasks` (with `result_json`), `api_keys`, `rate_buckets`, and pagination indexes. `v2_tags`: `tags`, `task_tags`, unique `tasks.name`. `v3_split_results`: create `task_results`, copy, drop `result_json`.
- v3 downgrade writes all result rows of a task, with their ids, into `result_json` as a JSON array; upgrade reads that format and treats a single object as one element (D-5).
- The copy is static set-based SQL per dialect (SQLite JSON functions, PostgreSQL `jsonb`). Unparseable `result_json` aborts the revision.
- `migrations/env.py` enables transactional DDL on SQLite with an explicit `BEGIN`.

Checked on 2026-12-29: alembic 1.20.1 (MIT), Mako 1.4.3 (MIT), MarkupSafe 3.0.4 (BSD-3-Clause).

### Consequences
- Positive: several runs per task survive the round trip; online and offline runs share one path.
- Negative: two SQL variants to maintain; the PostgreSQL one is not exercised by the SQLite tests.

### Alternatives considered
- Row-by-row copy in Python: cannot produce offline SQL.
- Keeping only the latest result on downgrade: loses data (AC-7.6).

## ADR-006: Hashed API keys and one guard dependency for authentication and scope

### Status
Accepted

### Context
FR-03 and FR-04 require `X-API-Key`, SHA-256 storage, `hmac.compare_digest`, revocation, the hierarchy `read < write < admin`, a single dependency for all `/v1` routes, and a 403 that reveals nothing about the resource.

### Decision
Every `/v1` route uses `Security(guard, scopes=[...])` from `api.deps`. It authenticates (`service.auth`), consumes a rate token (ADR-007), then checks scope, all before any resource lookup (AC-4.4). `python -m taskq_api key create --scope` prints the plaintext once and stores only the hash. Standard library `hashlib` and `hmac` only.

### Consequences
- Positive: one place to test; 403 bodies are identical for existing and unknown ids.
- Negative: each authenticated request costs database transactions before the handler.
- Negative: a lost key cannot be recovered, only replaced.

### Alternatives considered
- Per-handler checks: FR-04 forbids them.
- HTTP middleware: cannot read the per-route scope declaration as directly as `SecurityScopes`.
- A slow password hash: SPEC.md specifies SHA-256.

## ADR-007: Per-key token bucket stored in the database

### Status
Accepted

### Context
FR-05 requires capacity `TASKQ_RATE_BURST`, refill `TASKQ_RATE_PER_SEC`, state in the database, one transaction with a row lock, and 429 with `Retry-After`. FR-09 requires a rejection count.

### Decision
- The bucket row is created with the key. PostgreSQL locks it with `SELECT … FOR UPDATE`; SQLite has no row locks, so the transaction uses `BEGIN IMMEDIATE`.
- The bucket transaction commits before the handler runs.
- `rate_buckets` gets an extra column `rejected_total`, read by `/v1/metrics` (D-4).

### Consequences
- Positive: limits and rejection counts agree across workers; a rejection count survives the 429.
- Negative: a write per `/v1` request, and on SQLite a database-wide write lock, though short.

### Alternatives considered
- In-memory bucket: not consistent across workers.
- Redis or another store: a new runtime service that SPEC.md does not name.

## ADR-008: Fixed worker pool in one asyncio.TaskGroup

### Status
Accepted

### Context
FR-02 returns 202 and runs in the background. FR-08 requires `asyncio.TaskGroup`, at most `TASKQ_MAX_CONCURRENT` concurrent runs, queueing beyond that, graceful drain up to `TASKQ_DRAIN_TIMEOUT` with `interrupted`, and propagation of `CancelledError`.

### Decision
- `Runner` starts exactly `TASKQ_MAX_CONCURRENT` workers in one `TaskGroup`, fed by an in-memory queue. The app lifespan starts and drains it.
- `POST …/run` sets the task to `running` with a conditional update when the run is accepted, including while queued; a `running` task gets 409 (D-3).
- `run_id` is the id of the `task_results` row written when the run ends; result and final status are written in one transaction.
- Shutdown: stop accepting, wait, cancel the rest, mark running and queued runs `interrupted`, re-raise `CancelledError`.
- `except Exception` appears only at this job boundary and at the middleware, and both log.

### Consequences
- Positive: bounded coroutines; the 409 rule is race-free across workers.
- Negative: the queue and the concurrency cap are per process.
- Negative: a process crash leaves tasks in `running`; SPEC.md defines no recovery (SAD §3.6).

### Alternatives considered
- One coroutine per request gated by a semaphore: unbounded coroutine creation (FR-08).
- FastAPI `BackgroundTasks`: no concurrency cap or drain.
- An external queue (Celery, RQ): a new service outside SPEC.md §2.

## ADR-009: Commands run without a shell, with a filtered environment and bounded redacted output

### Status
Accepted

### Context
FR-02 requires `create_subprocess_exec(*shlex.split(command))`, no shell, a timeout and stored output tails. FR-08 forbids orphans. NFR-04 forbids leaking secrets and the database URL.

### Decision
`service.runner.process.run_command(command, timeout) -> Outcome`:
- new process session; `asyncio.wait_for`; on timeout or cancellation kill the process group, `process.kill()`, then `await process.wait()`;
- the child environment carries no `TASKQ_*` variable (D-7);
- output is read as a stream, each line redacted first, then only the last 2000 characters kept; a line longer than the read buffer limit becomes `[REDACTED]`.

### Consequences
- Positive: no shell interpretation, bounded memory, children of a command are killed too.
- Negative: shell features do not work in commands.
- Negative: there is no allow-list or sandbox; a `write` key can run any program the service account can run. SPEC.md defines neither. Run the service under a least-privilege account.

### Alternatives considered
- `shell=True`: forbidden (FR-02, NFR-02).
- `communicate()` then truncate: memory grows with output.
- Passing the full environment: `env` would print `TASKQ_DB_URL`.

## ADR-010: Versioned REST interface with keyset cursor pagination

### Status
Accepted

### Context
FR-01, FR-02 and FR-09 fix the routes and scopes. FR-01 forbids offset pagination. NFR-01 sets p95 targets at 10,000 rows.

### Decision
The interface of SAD §3.2: `/v1/tasks` create, get, list, delete; `/v1/tasks/{id}/run` and `/runs`; `/v1/metrics`; unauthenticated `/healthz` and `/readyz`. `limit` defaults to 50 with maximum 200. The cursor is an opaque encoding of `(created_at, id)`, newest first, backed by indexes; a malformed cursor is 422. Delete removes the task and its result rows in one transaction, and returns 204; deleting a `running` task is 409 `/errors/conflict` (AC-1.10).

### Consequences
- Positive: page cost does not grow with page depth.
- Negative: no jumping to an arbitrary page.

### Alternatives considered
- Offset pagination: forbidden by FR-01.
- A cursor on `created_at` alone: ties could skip or repeat rows.

## ADR-011: RFC 7807 errors, correlation id and default-deny CORS

### Status
Accepted

### Context
FR-10 requires `application/problem+json` on every non-2xx response, with safe `detail` and a `correlation_id` also in `X-Correlation-Id` and the logs. NFR-02 requires CORS to reject all origins by default.

### Decision
- `errors.AppError` subclasses carry status, `type`, title and a safe `detail`; `api.problem` renders them and framework 404/405/422. Validation errors do not echo input. Unknown exceptions give a generic 500.
- `api.middleware` sets the correlation id, catches last-resort 500s and wraps CORS. It subclasses Starlette's `CORSMiddleware` so a rejected preflight is a 403 `/errors/forbidden` problem body.

Checked on 2026-12-29: starlette 1.11.2 `middleware/cors.py` answers a rejected preflight with `PlainTextResponse(..., status_code=400)`, which breaks AC-10.1 without the subclass.

### Consequences
- Positive: one error shape, traceable to logs.
- Negative: the subclass depends on Starlette's `preflight_response`, so a Starlette upgrade needs its test to pass.

### Alternatives considered
- Stock `CORSMiddleware`: plain-text 400.
- A problem-details library: an added dependency for one small module.

## ADR-012: Configuration from TASKQ_* variables, listen address applied by make run

### Status
Accepted

### Context
SPEC.md §5.1 lists 12 variables. AC-9.6 requires `TASKQ_HOST` (default `127.0.0.1`) and `TASKQ_PORT` to set the listen address, while the service starts with the uvicorn CLI.

### Decision
- `config.load_settings()` reads all 12 with the standard library; `.env.example` declares them.
- The `Makefile` target `run` passes `--host` and `--port` from `TASKQ_HOST` and `TASKQ_PORT`, with the same defaults as `Settings` (D-9).
- `python -m taskq_api` offers `migrate`, `seed`, `healthcheck` and `key create`, using `argparse`, and reaches the database only through `service`.
- `logging_setup` provides json or text logs with level, correlation id and the redaction filter, on standard `logging`.

### Consequences
- Positive: no extra configuration, CLI or logging dependency.
- Negative: a bare `uvicorn taskq_api.app:app` ignores `TASKQ_HOST` and `TASKQ_PORT`.

### Alternatives considered
- `pydantic-settings`: an added runtime dependency for 12 values.
- Reading the address inside the app: an ASGI app cannot set its server's listen address.

## ADR-013: Line-based redaction, readiness and metrics from the database

### Status
Accepted

### Context
NFR-04 fixes the redaction pattern and the outputs it covers. FR-09 requires `/readyz` to fail closed and `/v1/metrics` to report counts, latency quantiles and rejections.

### Decision
- One pure function set in `models.redaction`, usable by every layer, applied to output tails before storage, to log records and to error bodies. The database URL is never formatted into a message.
- `/readyz` returns 200 only if the database answers and the current revision equals head, with one attempt per request; otherwise 503 naming the failed check.
- `/v1/metrics` computes counts, p50/p95/p99 and the rejection total from stored data.

### Consequences
- Positive: values agree across workers; a forgotten migration is visible.
- Negative: a matching line is lost entirely, as NFR-04 requires; secrets outside the pattern are not caught.
- Negative: metrics cost grows with run history.

### Alternatives considered
- In-process counters or a Prometheus client: per-process values, and the latter adds a dependency.
- Redacting at read time: secrets would be stored.

## ADR-014: Pinned runtime tree, permitted licences and SBOM

### Status
Accepted

### Context
NFR-07 requires `==` pins, a full lock file, the licence allow-list over the whole tree with `pip-licenses --format=json --with-system`, and `08-config/SBOM.json`. SPEC.md does not say whether development packages are part of the tree (SRS NFR-99 (b)).

### Decision
The licence criterion is measured over the runtime tree: what `requirements.txt` and `requirements.lock` install, direct and transitive. `requirements-dev.txt` is separate. The SBOM lists `name`, `version`, `license` and `direct|transitive` for that tree.

Checked on 2026-12-29: resolving fastapi, pydantic, sqlalchemy, alembic, uvicorn and pg8000 gives the same package set and versions for macOS and for Linux x86_64 with Python 3.11. Every licence is MIT, MIT-0, BSD-3-Clause, Apache-2.0, PSF-2.0 (`typing-extensions`) or a 3-clause BSD string (pg8000).

### Consequences
- Positive: the shipped tree is inside the allow-list.
- Negative: development tools are outside the criterion. `httpx`, required there by AC-N7.5, depends on `certifi` (MPL-2.0), so a scan of an environment holding both sets would report it.
- Negative: the harness `license_compliance` dimension scans source only; pins, lock, tree and SBOM need their own tests.
- Several resolved releases are days old (fastapi 0.170.1 is dated 2026-12-28); the lock file keeps later releases out.

### Alternatives considered
- Scanning every package in a development environment: `certifi` would fail it while AC-N7.5 requires `httpx`.

## ADR-015: Verification with real SQLite files, ASGI transport and a make target

### Status
Accepted

### Context
NFR-09 to NFR-12 and NFR-01/08 require real-database migration tests with no skips, integration tests through `httpx.ASGITransport`, benchmarks, mutation score at least 70 and `make verify-system`. NFR-02 lists `exec(` among forbidden strings while FR-02 requires `create_subprocess_exec(` (SRS NFR-99 (a)).

### Decision
- `verify-system` runs the steps of SAD §1.1 against a temporary SQLite file and stops at the first failure.
- The test fixture enters the app lifespan itself: `ASGITransport` in the installed httpx 0.29.0 sends only `http` scopes (checked 2026-12-29).
- `pytest-benchmark` measures p95; a SQLAlchemy event listener counts statements.
- `mutmut` covers `service/` and `repository/`, with the reason recorded in `.methodology/harness_config.json`.
- The `exec(` criterion is read as calls to the builtins `eval` and `exec`, plus no `shell=True`; `create_subprocess_exec(` is not a violation.

### Consequences
- Positive: high-risk modules run for real.
- Negative: the literal grep of SPEC.md §8 #16 will match `create_subprocess_exec(`; the builtin-call test is the measure.
- Negative: PostgreSQL behaviour is not covered by this verification.

### Alternatives considered
- In-memory or mocked databases: NFR-09 forbids it for migrations.
- Calling handlers directly: NFR-10 forbids it.
- Avoiding the string `exec(` by aliasing the call: hides the call FR-02 requires.

## Traceability matrix

Maps each requirement of the specification (`SPEC.md`, restated in `01-requirements/SRS.md`) to the decisions that satisfy it.

| Requirement | Subject | Decisions |
|---|---|---|
| FR-01 | Task CRUD API | ADR-001, ADR-010 |
| FR-02 | Task execution endpoints | ADR-008, ADR-009, ADR-010 |
| FR-03 | API key authentication | ADR-006 |
| FR-04 | Scope authorisation | ADR-006 |
| FR-05 | Rate limiting | ADR-007 |
| FR-06 | Persistence layer and transaction boundaries | ADR-002, ADR-003 |
| FR-07 | Schema migration | ADR-005 |
| FR-08 | Asynchronous runner | ADR-008, ADR-009 |
| FR-09 | Health checks and observability | ADR-007, ADR-012, ADR-013 |
| FR-10 | Error contract (RFC 7807) | ADR-011 |
| NFR-01 | Performance and query efficiency | ADR-003, ADR-010, ADR-015 |
| NFR-02 | HTTP and data-layer security | ADR-006, ADR-009, ADR-011, ADR-015 |
| NFR-03 | Error handling, transactions, async correctness | ADR-003, ADR-005, ADR-008 |
| NFR-04 | Sensitive data redaction | ADR-009, ADR-012, ADR-013 |
| NFR-05 | Documentation coverage | ADR-001 (route `summary` and `description`); docstrings are cross-cutting with no owning decision (SAD §4) |
| NFR-06 | Layering contract | ADR-002 |
| NFR-07 | Dependency and licence compliance | ADR-004, ADR-014 |
| NFR-08 | Mutation testing | ADR-015 |
| NFR-09 | Verification authenticity | ADR-015 |
| NFR-10 | Integration coverage | ADR-015 |
| NFR-11 | Readability | ADR-002 |
| NFR-12 | System verification target | ADR-015 |
| NFR-99 | Open specification ambiguities (a) and (b) | ADR-015 (a), ADR-014 (b) |

## Architecture Amendment — `migrations.env` declared in layer `repository`

- **When**: 2026-12-29T05:11:05.936837+00:00
- **Amended**: layer 'repository'
- **Reason**: FR-07 schema migration (SAD 2.7): SQLAlchemy and Alembic persistence code; depends at most on repository.session and config, which the repository layer permits
- **Recorded by**: `harness_cli.py amend-sab --declare` (Gate 1 Architecture Amendment Protocol)

## Architecture Amendment — `migrations.versions` declared in layer `repository`

- **When**: 2026-12-29T05:11:06.050500+00:00
- **Amended**: layer 'repository'
- **Reason**: FR-07 schema migration (SAD 2.7): SQLAlchemy and Alembic persistence code; depends at most on repository.session and config, which the repository layer permits
- **Recorded by**: `harness_cli.py amend-sab --declare` (Gate 1 Architecture Amendment Protocol)

## Architecture Amendment — `migrations.versions.v1_initial` declared in layer `repository`

- **When**: 2026-12-29T05:11:06.164649+00:00
- **Amended**: layer 'repository'
- **Reason**: FR-07 schema migration (SAD 2.7): SQLAlchemy and Alembic persistence code; depends at most on repository.session and config, which the repository layer permits
- **Recorded by**: `harness_cli.py amend-sab --declare` (Gate 1 Architecture Amendment Protocol)

## Architecture Amendment — `migrations.versions.v2_tags` declared in layer `repository`

- **When**: 2026-12-29T05:11:06.278204+00:00
- **Amended**: layer 'repository'
- **Reason**: FR-07 schema migration (SAD 2.7): SQLAlchemy and Alembic persistence code; depends at most on repository.session and config, which the repository layer permits
- **Recorded by**: `harness_cli.py amend-sab --declare` (Gate 1 Architecture Amendment Protocol)

## Architecture Amendment — `migrations.versions.v3_split_results` declared in layer `repository`

- **When**: 2026-12-29T05:11:06.392089+00:00
- **Amended**: layer 'repository'
- **Reason**: FR-07 schema migration (SAD 2.7): SQLAlchemy and Alembic persistence code; depends at most on repository.session and config, which the repository layer permits
- **Recorded by**: `harness_cli.py amend-sab --declare` (Gate 1 Architecture Amendment Protocol)

## Architecture Amendment — declared location of the `migrations/` artifacts

- **When**: 2026-12-29, Phase 3 exit (Gate 2)
- **Amended**: SAB `required_artifacts`: the four `migrations/...` paths now start with `03-development/src/`
- **Reason**: the package is delivered under the source root, where it is imported as `migrations`, `alembic.ini` points to it and the gates measure it; the declared root-level paths never existed
- **Recorded by**: Gate 2 orchestrator, edited by hand (`amend-sab` has no option for artifact paths)
