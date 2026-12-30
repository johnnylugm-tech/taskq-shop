# Coverage Report (Phase 4)

## Run

```
.venv/bin/python -m pytest 03-development/tests --cov=03-development/src --cov-report=term-missing -q
```

Raw output: `04-testing/coverage_raw.txt`

## Overall

| Statements | Missed | Coverage | Gate 3 threshold |
|-----------:|-------:|---------:|-----------------:|
| 1050 | 0 | 100% | 80% |

`coverage report --format=total` printed `100`.

## Per module

| Module | Stmts | Miss | Cover | Uncovered lines |
|--------|------:|-----:|------:|-----------------|
| `03-development/src/migrations/__init__.py` | 0 | 0 | 100% | none |
| `03-development/src/migrations/env.py` | 26 | 0 | 100% | none |
| `03-development/src/migrations/versions/__init__.py` | 0 | 0 | 100% | none |
| `03-development/src/migrations/versions/v1_initial.py` | 14 | 0 | 100% | none |
| `03-development/src/migrations/versions/v2_tags.py` | 12 | 0 | 100% | none |
| `03-development/src/migrations/versions/v3_split_results.py` | 17 | 0 | 100% | none |
| `03-development/src/taskq_api/__init__.py` | 0 | 0 | 100% | none |
| `03-development/src/taskq_api/__main__.py` | 38 | 0 | 100% | none |
| `03-development/src/taskq_api/api/__init__.py` | 0 | 0 | 100% | none |
| `03-development/src/taskq_api/api/deps.py` | 41 | 0 | 100% | none |
| `03-development/src/taskq_api/api/health.py` | 12 | 0 | 100% | none |
| `03-development/src/taskq_api/api/metrics.py` | 10 | 0 | 100% | none |
| `03-development/src/taskq_api/api/middleware.py` | 50 | 0 | 100% | none |
| `03-development/src/taskq_api/api/problem.py` | 25 | 0 | 100% | none |
| `03-development/src/taskq_api/api/runs.py` | 15 | 0 | 100% | none |
| `03-development/src/taskq_api/api/schemas.py` | 40 | 0 | 100% | none |
| `03-development/src/taskq_api/api/tasks.py` | 25 | 0 | 100% | none |
| `03-development/src/taskq_api/app.py` | 26 | 0 | 100% | none |
| `03-development/src/taskq_api/config.py` | 27 | 0 | 100% | none |
| `03-development/src/taskq_api/errors.py` | 43 | 0 | 100% | none |
| `03-development/src/taskq_api/logging_setup.py` | 29 | 0 | 100% | none |
| `03-development/src/taskq_api/models/__init__.py` | 0 | 0 | 100% | none |
| `03-development/src/taskq_api/models/correlation.py` | 2 | 0 | 100% | none |
| `03-development/src/taskq_api/models/records.py` | 60 | 0 | 100% | none |
| `03-development/src/taskq_api/models/redaction.py` | 5 | 0 | 100% | none |
| `03-development/src/taskq_api/repository/__init__.py` | 0 | 0 | 100% | none |
| `03-development/src/taskq_api/repository/keys.py` | 15 | 0 | 100% | none |
| `03-development/src/taskq_api/repository/migration_state.py` | 22 | 0 | 100% | none |
| `03-development/src/taskq_api/repository/orm.py` | 42 | 0 | 100% | none |
| `03-development/src/taskq_api/repository/rate_buckets.py` | 19 | 0 | 100% | none |
| `03-development/src/taskq_api/repository/results.py` | 15 | 0 | 100% | none |
| `03-development/src/taskq_api/repository/session.py` | 49 | 0 | 100% | none |
| `03-development/src/taskq_api/repository/tasks.py` | 44 | 0 | 100% | none |
| `03-development/src/taskq_api/service/__init__.py` | 0 | 0 | 100% | none |
| `03-development/src/taskq_api/service/admin.py` | 37 | 0 | 100% | none |
| `03-development/src/taskq_api/service/auth.py` | 23 | 0 | 100% | none |
| `03-development/src/taskq_api/service/dbcall.py` | 10 | 0 | 100% | none |
| `03-development/src/taskq_api/service/health.py` | 6 | 0 | 100% | none |
| `03-development/src/taskq_api/service/metrics.py` | 14 | 0 | 100% | none |
| `03-development/src/taskq_api/service/rate_limit.py` | 26 | 0 | 100% | none |
| `03-development/src/taskq_api/service/runner/__init__.py` | 64 | 0 | 100% | none |
| `03-development/src/taskq_api/service/runner/process.py` | 62 | 0 | 100% | none |
| `03-development/src/taskq_api/service/runner/runs.py` | 21 | 0 | 100% | none |
| `03-development/src/taskq_api/service/tasks.py` | 64 | 0 | 100% | none |

## Uncovered lines

None. The `Missing` column of the run is empty for every module.

## Limits

- This is statement (line) coverage. The run reports no branch columns, so branch coverage was not measured.
