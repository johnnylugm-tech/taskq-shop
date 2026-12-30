# Test Results (Phase 4)

## Run

Scope: `03-development/tests` (the `test_target` of the Phase 4 context).

```
.venv/bin/python -m pytest 03-development/tests --cov=03-development/src --cov-report=term-missing -q
```

pytest summary line (verbatim):

```
264 passed, 1 warning in 21.29s
```

Exit code: 0. Failed: 0. Skipped: 0.

## Cases per file

Counted from `pytest --collect-only -q` on the same directory.

| File (under `03-development/tests`) | Cases |
|------|------:|
| `test_fr01.py` | 34 |
| `test_fr02.py` | 25 |
| `test_fr03.py` | 11 |
| `test_fr04.py` | 20 |
| `test_fr05.py` | 17 |
| `test_fr06.py` | 11 |
| `test_fr07.py` | 20 |
| `test_fr08.py` | 15 |
| `test_fr09.py` | 16 |
| `test_fr10.py` | 24 |
| `test_nfr_code.py` | 11 |
| `test_nfr_delivery.py` | 15 |
| `test_nfr_suite.py` | 8 |
| `test_nfr02.py` | 3 |
| `test_nfr04.py` | 10 |
| `integration/test_api_flows.py` | 9 |
| `integration/test_nfr_service.py` | 12 |
| `integration/test_nfr01.py` | 3 |

## Warnings

One `RuntimeWarning` from `test_fr03.py::test_fr03_module_entry_point_exits_with_the_command_status`: `runpy` found `taskq_api.__main__` already in `sys.modules` before executing it. The test passed.

## Deferred issues

This run produced no failing or skipped case, so it defers none. Issue records outside this run were not reviewed.

## Coverage

See `COVERAGE_REPORT.md`.
