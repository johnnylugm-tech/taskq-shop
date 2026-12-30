# TEST_PLAN.md — taskq-api (Phase 4)

Sources: `01-requirements/SRS.md`, `.methodology/quality_manifest.json`, `TEST_INVENTORY.yaml`; inputs cross-read from `02-architecture/TEST_SPEC.md`.

## 1. Strategy and environment

- Python 3.11, `pytest` over `03-development/tests`; integration cases drive the app with `httpx.AsyncClient` + `ASGITransport`.
- Database: SQLite file per test. PostgreSQL behaviour is checked through the dialect only (ADR-015: no PostgreSQL server).
- Priority: P0 = security, data integrity or core contract; P1 = functional behaviour; P2 = configuration, documentation, maintainability.
- Exit criteria: 0 failed, 0 skipped, total line coverage 100%, integration coverage >= 80%, every AC has a passing case or harness verification.

## 2. Status at authoring time

- 200 cases: 157 from TEST_INVENTORY.yaml, 43 added for existing test functions that have no inventory entry.
- `present` = a function of that name exists under `03-development/tests` (existence only; this plan records no execution result).
- `MISSING` = 0 inventory cases whose named function does not exist there.
- `harness` = 6 cases with no test function, verified by a harness run.

## 3. Risks

- `present` is not evidence that a case passes or that its assertions match the expected output; the test run establishes that.
- Latency thresholds (NFR-01) depend on the host machine.
- Timeout, drain and concurrency cases use real subprocesses and short deadlines, so they can be timing-sensitive.
- Row locking on PostgreSQL is not exercised against a live server.

## 4. Functional requirement test cases

### FR-01: 任務資源 CRUD API

| TC ID | AC | Category | Pri | Description | Input | Expected output | Test function | Status |
|---|---|---|---|---|---|---|---|---|
| TC-FR01-01 | AC-1.1 | Positive | P0 | Create a task with a write key | POST /v1/tasks, command="echo hello", name="job-a" | 201 with a uuid task id | `test_fr01_post_task_valid_write_key_returns_201_with_id` | present |
| TC-FR01-02 | AC-1.1 | Negative | P1 | TaskCreate accepts command and name, no tags | command="echo hello" plus extra field tags | command and name accepted; tags rejected | `test_fr01_task_create_model_accepts_command_and_optional_name_and_no_tags` | present |
| TC-FR01-03 | AC-1.2 | Positive | P0 | Read one task | GET /v1/tasks/{id}, read key | 200; id, command, name, status, created_at; no tags | `test_fr01_get_task_returns_all_fields_without_tags` | present |
| TC-FR01-04 | AC-1.3 | Positive | P1 | Filter list by status | 2 done and 3 pending tasks; ?status=done | only the 2 done tasks | `test_fr01_list_tasks_filters_by_status` | present |
| TC-FR01-05 | AC-1.3 | Positive | P1 | List ordering | 3 seeded tasks | 200; newest first | `test_fr01_list_tasks_returns_newest_first` | present |
| TC-FR01-06 | AC-1.3 | Negative | P2 | List items carry no tags | 3 seeded tasks | no tags field in any item | `test_fr01_list_tasks_items_carry_no_tags` | present |
| TC-FR01-07 | AC-1.4 | Positive | P0 | Delete a task and its results | admin key; done task with 2 result rows | 204, empty body; task and results removed | `test_fr01_delete_task_removes_task_and_results_returns_204_empty` | present |
| TC-FR01-08 | AC-1.4 | Negative | P0 | Delete is atomic | fault injected after result delete | task and both results remain | `test_fr01_delete_task_failure_rolls_back_task_and_results` | present |
| TC-FR01-09 | AC-1.5 | Negative | P0 | Empty command | command="" | validation error | `test_fr01_rejects_empty_command` | present |
| TC-FR01-10 | AC-1.5 | Boundary | P0 | Command length limit | command of 1000 and of 1001 characters | 1000 accepted; 1001 rejected | `test_fr01_command_length_boundary_1000_accepted_1001_rejected` | present |
| TC-FR01-11 | AC-1.5 | Negative | P0 | NUL in command | "echo a" + U+0000 | rejected | `test_fr01_rejects_nul_character_in_command` | present |
| TC-FR01-12 | AC-1.5 | Edge | P1 | Command not encodable as UTF-8 | "echo a" + lone surrogate U+D800 | rejected | `test_fr01_rejects_command_not_utf8_encodable` | present |
| TC-FR01-13 | AC-1.5 | Negative | P0 | Injection blacklist | each of ; \| & $ > < and backtick | each rejected | `test_fr01_rejects_each_injection_blacklist_character` | present |
| TC-FR01-14 | AC-1.5 | Edge | P1 | Newline is not blacklisted | "echo a" LF "echo b" | accepted | `test_fr01_accepts_newline_in_command` | present |
| TC-FR01-15 | AC-1.5 | Negative | P0 | Invalid body over HTTP | POST with command="" | 422 application/problem+json | `test_fr01_invalid_body_returns_422_problem_json` | present |
| TC-FR01-16 | AC-1.6 | Negative | P0 | Duplicate name | second POST with name="job-a" | 409 problem+json | `test_fr01_duplicate_name_returns_409` | present |
| TC-FR01-17 | AC-1.6 | Edge | P1 | Name omitted twice | two POSTs without name | 201 both times | `test_fr01_omitted_name_is_not_subject_to_uniqueness` | present |
| TC-FR01-18 | AC-1.7 | Negative | P0 | Unknown task id | GET (read) and DELETE (admin) on the all-zero uuid | 404 problem+json | `test_fr01_unknown_task_id_returns_404_problem_json` | present |
| TC-FR01-19 | AC-1.8 | Boundary | P1 | Cursor walk across pages | 125 tasks, limit=50 | 3 pages, 125 distinct ids, no gaps | `test_fr01_cursor_pagination_walks_all_tasks_without_duplicates_or_gaps` | present |
| TC-FR01-20 | AC-1.8 | Edge | P1 | No SQL OFFSET | 60 tasks; read page 1 then page 2 by cursor | no OFFSET in recorded SQL | `test_fr01_cursor_pagination_issues_no_sql_offset` | present |
| TC-FR01-21 | AC-1.9 | Boundary | P1 | Default page size | 60 tasks, no limit | 50 items | `test_fr01_list_default_limit_is_50` | present |
| TC-FR01-22 | AC-1.9 | Boundary | P0 | Maximum page size | limit=200 and limit=201 | 200 -> 200; 201 -> 422 | `test_fr01_list_limit_200_accepted_201_returns_422` | present |
| TC-FR01-23 | AC-1.10 | Negative | P0 | Delete a running task | task status=running, admin key | 409; task kept | `test_fr01_delete_running_task_returns_409_and_keeps_task` | present |
| TC-FR01-24 | - | Negative | P1 | Malformed cursor | cursor="not-a-valid-cursor!" | 422 /errors/validation | `test_fr01_malformed_cursor_returns_422_problem_json` | present |
| TC-FR01-25 | - | Edge | P2 | Cursor codec round trip (property) | generated created_at and task id | decode(encode(x)) equals x | `test_fr01_cursor_codec_roundtrip_property` | present |

### FR-02: 任務執行端點

| TC ID | AC | Category | Pri | Description | Input | Expected output | Test function | Status |
|---|---|---|---|---|---|---|---|---|
| TC-FR02-01 | AC-2.1 | Positive | P0 | Start a run | write key; task "echo hi" | 202 with run_id | `test_fr02_run_returns_202_with_run_id` | present |
| TC-FR02-02 | AC-2.1 | Positive | P1 | Re-run from any non-running status | start status pending, done, failed, timeout, interrupted | 202 for each | `test_fr02_rerun_accepted_from_any_non_running_status` | present |
| TC-FR02-03 | AC-2.1 | Negative | P0 | Run a running task | start status=running | 409; status unchanged | `test_fr02_run_on_running_task_returns_409` | present |
| TC-FR02-04 | AC-2.2 | Negative | P0 | No shell | command printf '%s' 'a b' | argv from shlex.split passed to create_subprocess_exec; no shell | `test_fr02_runner_uses_create_subprocess_exec_with_shlex_split` | present |
| TC-FR02-05 | AC-2.3 | Boundary | P1 | Timeout configuration | TASKQ_TASK_TIMEOUT empty and 2.5 | 10.0 default; 2.5 override | `test_fr02_task_timeout_config_default_and_env_override` | present |
| TC-FR02-06 | AC-2.3 | Positive | P1 | Configured timeout is applied | TASKQ_TASK_TIMEOUT=0.5 | run ends near the deadline, well under 10 s | `test_fr02_runner_applies_configured_task_timeout` | present |
| TC-FR02-07 | AC-2.4 | Positive | P0 | State machine, success | command "true" | pending -> running -> done | `test_fr02_state_pending_running_done_on_exit_zero` | present |
| TC-FR02-08 | AC-2.4 | Negative | P0 | State machine, failure | command "false" | failed | `test_fr02_state_failed_on_nonzero_exit` | present |
| TC-FR02-09 | AC-2.4 | Boundary | P0 | State machine, deadline | "sleep 30", timeout 0.5 s | timeout | `test_fr02_state_timeout_on_deadline_exceeded` | present |
| TC-FR02-10 | AC-2.5 | Positive | P0 | Result persisted | command "echo hi" | task_results row with exit_code, stdout_tail, stderr_tail, duration_ms, finished_at | `test_fr02_run_result_persisted_with_all_result_columns` | present |
| TC-FR02-11 | AC-2.5 | Boundary | P1 | Output tail length | 2500 characters on stdout and on stderr | last 2000 characters of each | `test_fr02_output_tails_keep_last_2000_characters` | present |
| TC-FR02-12 | AC-2.6 | Positive | P1 | Run history order | 3 seeded runs, read key | 200; newest first | `test_fr02_list_runs_returns_history_newest_first` | present |
| TC-FR02-13 | AC-2.7 | Edge | P1 | Timed-out task is not an error response | "sleep 30", timeout 0.5 s, then GET | 200 with status timeout | `test_fr02_timed_out_task_reads_as_200_with_status_timeout` | present |
| TC-FR02-14 | - | Edge | P0 | Concurrent run requests | 10 callers, one pending task "sleep 5" | one 202, nine 409 | `test_fr02_run_state_transition_under_concurrent_load` | present |
| TC-FR02-15 | - | Negative | P0 | Run and history on unknown id | all-zero uuid, POST run and GET runs | 404 /errors/not-found | `test_fr02_unknown_task_id_returns_404_problem_json` | present |
| TC-FR02-16 | - | Negative | P0 | Child environment | command "env" with TASKQ_CANARY and a control variable | control present; no TASKQ_* leaked | `test_sec_t06_subprocess_env_excludes_taskq_variables` | present |
| TC-FR02-17 | - | Negative | P1 | Command cannot start | command that cannot be executed | failed, exit_code 127, fixed stderr message | `test_fr02_command_that_cannot_start_is_a_failed_run` | present |
| TC-FR02-18 | - | Boundary | P1 | Overlong output line | 1,000,000 characters without newline | stored as [REDACTED]; run done | `test_fr02_overlong_output_line_becomes_redacted` | present |
| TC-FR02-19 | - | Edge | P1 | Completion follows process exit, not pipe EOF | sh -c 'sleep 5 & echo done', timeout 3 s | exit_code 0 in under 2.5 s | `test_bughunt_completion_follows_process_exit_not_pipe_eof` | present |
| TC-FR02-20 | - | Negative | P0 | No group signal to a reaped child | command "true", timeout 5 s | killpg never called with the child pid | `test_bughunt_no_group_signal_to_reaped_child` | present |
| TC-FR02-21 | - | Edge | P1 | Escaped descendant holding the pipe | grandchild calls setsid() and sleeps 30 s; timeout 3 s | exit_code 0 in under 2.5 s; not reported as timeout | `test_bughunt_escaped_descendant_is_not_a_false_timeout` | present |
| TC-FR02-22 | - | Negative | P0 | start_run cancelled while marking running | cancel start_run during the mark-running await, then run the shutdown sweep | task status interrupted, not running | `test_bughunt_start_run_cancelled_mid_mark_running_is_not_stranded` | present |
| TC-FR02-23 | - | Negative | P0 | Run result cannot be recorded | trigger aborts INSERT on task_results; command "true" | task status interrupted before shutdown | `test_bughunt_unrecordable_run_does_not_stay_running` | present |

### FR-03: API Key 認證

| TC ID | AC | Category | Pri | Description | Input | Expected output | Test function | Status |
|---|---|---|---|---|---|---|---|---|
| TC-FR03-01 | AC-3.1 | Negative | P0 | Missing API key | GET /v1/tasks without X-API-Key | 401 problem+json | `test_fr03_missing_api_key_returns_401_problem_json` | present |
| TC-FR03-02 | AC-3.1 | Negative | P0 | Unknown API key | X-API-Key: not-a-real-key | 401 problem+json | `test_fr03_invalid_api_key_returns_401_problem_json` | present |
| TC-FR03-03 | AC-3.2 | Positive | P0 | Key stored as hash | create a write key | 64 hex SHA-256 stored; no plaintext | `test_fr03_key_stored_as_sha256_64_hex_without_plaintext` | present |
| TC-FR03-04 | AC-3.3 | Edge | P1 | Constant-time comparison | presented "abc", stored "abd" | hmac.compare_digest called; mismatch | `test_fr03_key_comparison_uses_hmac_compare_digest` | present |
| TC-FR03-05 | AC-3.4 | Positive | P0 | CLI key creation | python -m taskq_api key create --scope write | exit 0; plaintext printed once | `test_fr03_key_create_cli_prints_plaintext_once_with_scope` | present |
| TC-FR03-06 | AC-3.5 | Negative | P0 | Revoked key | key with revoked_at set | 401 | `test_fr03_revoked_key_returns_401` | present |
| TC-FR03-07 | AC-3.6 | Boundary | P0 | Unauthenticated endpoints | /healthz and /readyz without a key | 200 | `test_fr03_healthz_and_readyz_require_no_api_key` | present |
| TC-FR03-08 | - | Positive | P2 | Module entry point exit status | key create through python -m entry | exit 0; stored hash matches printed key | `test_fr03_module_entry_point_exits_with_the_command_status` | present |
| TC-FR03-09 | - | Positive | P1 | Valid key on run route | valid key, POST run | 202; task reaches done | `test_fr03_valid_key_reaches_the_task_run_route` | present |

### FR-04: Scope 授權

| TC ID | AC | Category | Pri | Description | Input | Expected output | Test function | Status |
|---|---|---|---|---|---|---|---|---|
| TC-FR04-01 | AC-4.1 | Boundary | P0 | Scope hierarchy | all 9 held/required pairs of read, write, admin | allowed only when held rank >= required rank | `test_fr04_scope_hierarchy_read_write_admin_inclusion` | present |
| TC-FR04-02 | AC-4.2 | Positive | P0 | Scope required per endpoint | each of the 7 /v1 endpoints with required, lower and no key | success / 403 / 401 | `test_fr04_each_endpoint_enforces_its_required_scope` | present |
| TC-FR04-03 | AC-4.3 | Negative | P0 | Insufficient scope | write key on DELETE /v1/tasks/{id} | 403 problem+json | `test_fr04_insufficient_scope_returns_403_problem_json` | present |
| TC-FR04-04 | AC-4.3 | Edge | P0 | 403 does not reveal existence | write key DELETE on existing and unknown id | same body apart from correlation_id and instance | `test_fr04_forbidden_body_identical_for_existing_and_unknown_resource` | present |
| TC-FR04-05 | AC-4.4 | Negative | P0 | Authorization precedes resource query | read key on DELETE /v1/tasks/{id} | 403 with no task query | `test_fr04_authorization_decided_before_resource_query` | present |
| TC-FR04-06 | AC-4.5 | Edge | P1 | Single auth dependency | inspect all /v1 routes | 7 routes, one shared guard | `test_fr04_every_v1_route_uses_the_same_auth_dependency` | present |

### FR-05: 流量控制

| TC ID | AC | Category | Pri | Description | Input | Expected output | Test function | Status |
|---|---|---|---|---|---|---|---|---|
| TC-FR05-01 | AC-5.1 | Boundary | P2 | Rate limit defaults | TASKQ_RATE_BURST and TASKQ_RATE_PER_SEC empty | 20 and 5.0 | `test_fr05_rate_limit_config_defaults_burst_20_rate_5` | present |
| TC-FR05-02 | AC-5.1 | Boundary | P1 | Refill arithmetic | (0 tokens,1 s), (0,100 s), (19,0 s) at rate 5, burst 20 | 5, 20 (capped), 19 | `test_fr05_token_bucket_refills_at_rate_and_caps_at_burst` | present |
| TC-FR05-03 | AC-5.2 | Negative | P0 | Over the limit | burst=2, rate=0.1, 3 requests | third is 429 problem+json with Retry-After | `test_fr05_over_limit_returns_429_problem_json_with_retry_after` | present |
| TC-FR05-04 | AC-5.2 | Positive | P1 | Recovery after refill | burst=1, rate=10, wait 0.2 s | 200 | `test_fr05_rate_limit_recovers_after_refill` | present |
| TC-FR05-05 | AC-5.3 | Edge | P0 | Bucket shared across workers | burst=3, 2 app instances, 4 requests, one SQLite file | 3 allowed, 1 rejected | `test_fr05_bucket_state_shared_across_workers_via_database` | present |
| TC-FR05-06 | AC-5.3 | Edge | P0 | Locked single-transaction update | PostgreSQL and SQLite dialects | FOR UPDATE / BEGIN IMMEDIATE around read and update | `test_fr05_bucket_update_single_transaction_with_row_lock` | present |
| TC-FR05-07 | AC-5.4 | Boundary | P1 | Health endpoints exempt | burst=1, 5 requests to /healthz and /readyz | all 200 | `test_fr05_health_endpoints_are_not_rate_limited` | present |
| TC-FR05-08 | - | Boundary | P1 | Configured burst enforced | new bucket and long-idle bucket | capacity equals TASKQ_RATE_BURST | `test_fr05_configured_burst_is_the_enforced_capacity` | present |
| TC-FR05-09 | - | Boundary | P1 | Configured rate enforced | elapsed time against configured rate | token count within the expected window | `test_fr05_configured_rate_is_the_enforced_refill_rate` | present |
| TC-FR05-10 | - | Edge | P0 | Concurrent consume | burst=5, 20 callers | exactly 5 allowed, 15 rejected | `test_fr05_consume_state_transition_under_concurrent_load` | present |
| TC-FR05-11 | - | Positive | P0 | Within limit | burst=20, one request | 200; 19 tokens left | `test_fr05_request_within_limit_returns_200` | present |
| TC-FR05-12 | - | Edge | P1 | Per-key buckets | burst=1; key A twice, key B once | A gets 429; B gets 200 | `test_fr05_token_buckets_are_independent_per_key` | present |
| TC-FR05-13 | - | Boundary | P2 | Refill bounds (property) | generated tokens, elapsed, rate, capacity | 0 <= result <= capacity | `test_fr05_refill_stays_within_bounds_property` | present |

### FR-06: 持久化層與交易邊界

| TC ID | AC | Category | Pri | Description | Input | Expected output | Test function | Status |
|---|---|---|---|---|---|---|---|---|
| TC-FR06-01 | AC-6.1 | Negative | P1 | Service layer holds no Session | scan service/ | no Session reference | `test_fr06_business_layer_holds_no_session` | present |
| TC-FR06-02 | AC-6.2 | Positive | P0 | Commit on success | insert name="job-a" | row visible in a new session | `test_fr06_request_session_commits_on_success` | present |
| TC-FR06-03 | AC-6.2 | Negative | P0 | Rollback on exception | raise after insert | no row | `test_fr06_request_session_rolls_back_on_exception` | present |
| TC-FR06-04 | AC-6.3 | Negative | P0 | No string-built SQL | scan 03-development/src | none found | `test_fr06_no_string_built_sql_in_data_access` | present |
| TC-FR06-05 | AC-6.4 | Boundary | P1 | Eager loading | 1 row and 20 rows | same SQL statement count | `test_fr06_relationship_queries_eager_load_with_constant_statement_count` | present |
| TC-FR06-06 | AC-6.5 | Boundary | P2 | Pool settings | TASKQ_DB_POOL_SIZE empty and 7 | pool_size 5 and 7; pool_pre_ping true | `test_fr06_engine_uses_configured_pool_size_and_pre_ping` | present |
| TC-FR06-07 | AC-6.6 | Positive | P2 | Database URL configuration | TASKQ_DB_URL empty and sqlite:///./other.db | default sqlite:///./taskq.db; override used | `test_fr06_db_url_config_default_and_env_override` | present |
| TC-FR06-08 | AC-6.7 | Edge | P2 | One ORM model set | compile metadata for sqlite and postgresql | compiles on both | `test_fr06_single_orm_model_set_for_sqlite_and_postgresql` | present |
| TC-FR06-09 | AC-6.8 | Positive | P1 | seed command | python -m taskq_api seed | exit 0; tasks > 0; api_keys = 0 | `test_fr06_seed_command_inserts_sample_tasks_and_no_api_keys` | present |

### FR-07: Schema Migration(Alembic 三步演進)

| TC ID | AC | Category | Pri | Description | Input | Expected output | Test function | Status |
|---|---|---|---|---|---|---|---|---|
| TC-FR07-01 | AC-7.1 | Positive | P0 | Each revision is reversible | v1, v2, v3 upgrade then downgrade on a SQLite file | all succeed | `test_fr07_three_revisions_each_have_working_downgrade` | present |
| TC-FR07-02 | AC-7.2 | Positive | P0 | v1 tables | upgrade v1, downgrade base | tasks, api_keys, rate_buckets created then dropped | `test_fr07_v1_upgrade_creates_and_downgrade_drops_three_tables` | present |
| TC-FR07-03 | AC-7.3 | Positive | P1 | v2 schema | upgrade v2 | tags, task_tags and unique index on tasks.name | `test_fr07_v2_adds_tags_task_tags_and_unique_name_index` | present |
| TC-FR07-04 | AC-7.3 | Negative | P0 | v2 downgrade keeps v1 data | 3 tasks, downgrade v2 | 3 tasks unchanged | `test_fr07_v2_downgrade_preserves_v1_data` | present |
| TC-FR07-05 | AC-7.4 | Positive | P0 | v3 data migration up | 2 rows with result_json | 2 task_results rows; result_json removed | `test_fr07_v3_upgrade_moves_result_json_into_task_results` | present |
| TC-FR07-06 | AC-7.4 | Positive | P0 | v3 data migration down | 2 task_results rows | result_json restored; no loss | `test_fr07_v3_downgrade_restores_result_json_without_data_loss` | present |
| TC-FR07-07 | AC-7.5 | Boundary | P0 | Full up and down | alembic upgrade head, then downgrade base | both exit 0; no application tables left | `test_fr07_upgrade_head_and_downgrade_base_leave_no_tables` | present |
| TC-FR07-08 | AC-7.6 | Edge | P0 | Round trip column equality | 3 tasks with 2 runs each; downgrade -1, upgrade head | every column identical | `test_fr07_roundtrip_downgrade_one_upgrade_head_preserves_every_column` | present |
| TC-FR07-09 | AC-7.7 | Negative | P1 | No destructive downgrade shortcut | scan migrations/versions | no raw DROP TABLE | `test_fr07_downgrades_use_no_destructive_drop_table_shortcut` | present |
| TC-FR07-10 | AC-7.8 | Edge | P2 | Offline SQL | alembic offline mode, sqlite | expected DDL and copy statements | `test_fr07_migrations_offline_sql_matches_expected_statements` | present |
| TC-FR07-11 | AC-7.9 | Positive | P1 | Columns match SPEC | inspect each table at head | all listed columns present | `test_fr07_schema_columns_match_spec_tables` | present |
| TC-FR07-12 | AC-7.10 | Positive | P1 | migrate command | python -m taskq_api migrate | exit 0; current == head | `test_fr07_migrate_command_upgrades_database_to_head` | present |
| TC-FR07-13 | - | Edge | P1 | v3 data round trip (property) | generated result rows | rows identical after down and up | `test_fr07_v3_result_data_roundtrip_property` | present |

### FR-08: 非同步執行器

| TC ID | AC | Category | Pri | Description | Input | Expected output | Test function | Status |
|---|---|---|---|---|---|---|---|---|
| TC-FR08-01 | AC-8.1 | Positive | P1 | TaskGroup management | 2 workers | workers live in one TaskGroup | `test_fr08_background_runs_managed_by_taskgroup` | present |
| TC-FR08-02 | AC-8.2 | Positive | P0 | Graceful drain | "sleep 1", drain timeout 10 s, shut down | run finishes before shutdown returns | `test_fr08_shutdown_drains_in_flight_tasks` | present |
| TC-FR08-03 | AC-8.2 | Boundary | P0 | Drain deadline | "sleep 30", drain timeout 0.5 s | interrupted; child process gone | `test_fr08_drain_timeout_marks_task_interrupted` | present |
| TC-FR08-04 | AC-8.2 | Boundary | P2 | Drain timeout default | TASKQ_DRAIN_TIMEOUT empty | 30.0 | `test_fr08_drain_timeout_config_default_30` | present |
| TC-FR08-05 | AC-8.3 | Boundary | P0 | Concurrency cap | max 2, 6 runs of "sleep 0.3" | peak 2; all 6 finish | `test_fr08_concurrency_capped_and_excess_runs_queue` | present |
| TC-FR08-06 | AC-8.3 | Boundary | P2 | Concurrency default | TASKQ_MAX_CONCURRENT empty | 8 | `test_fr08_max_concurrent_config_default_8` | present |
| TC-FR08-07 | AC-8.4 | Edge | P0 | Kill and reap on timeout | sh -c 'sleep 30 & wait', timeout 0.5 s | parent and child gone | `test_fr08_timeout_kills_and_reaps_subprocess_leaving_no_orphan` | present |
| TC-FR08-08 | AC-8.5 | Negative | P0 | Cancellation propagates | cancel "sleep 30" after 0.2 s | CancelledError reaches the caller | `test_fr08_cancelled_error_propagates_from_runner` | present |
| TC-FR08-09 | - | Edge | P0 | Queued runs at shutdown | max 1, 3 runs of "sleep 30", drain 0.5 s | all interrupted; no child left | `test_fr08_shutdown_marks_queued_runs_interrupted` | present |
| TC-FR08-10 | - | Negative | P1 | Worker survives a recording fault | fault while recording one run | task interrupted; next run done; no private text logged | `test_fr08_worker_survives_run_that_cannot_be_recorded` | present |
| TC-FR08-11 | - | Boundary | P1 | Timed-out run status | run exceeding the deadline | task timeout; exit_code null | `test_fr08_timed_out_run_marks_task_timeout` | present |
| TC-FR08-12 | - | Negative | P0 | Second run while running | POST run twice | 409; one child process | `test_fr08_second_run_of_running_task_is_rejected` | present |
| TC-FR08-13 | - | Positive | P1 | Finished run listed | run then GET runs | 200 with run_id, exit 0, output | `test_fr08_finished_run_is_listed` | present |
| TC-FR08-14 | - | Negative | P1 | Runner start failure | command that cannot be executed | exit_code 127, fixed stderr message | `test_fr08_command_that_cannot_start_is_a_failed_run` | present |
| TC-FR08-15 | - | Boundary | P1 | Runner overlong line | overlong line followed by "end" | [REDACTED] then end | `test_fr08_overlong_output_line_is_redacted` | present |

### FR-09: 健康檢查與可觀測性

| TC ID | AC | Category | Pri | Description | Input | Expected output | Test function | Status |
|---|---|---|---|---|---|---|---|---|
| TC-FR09-01 | AC-9.1 | Positive | P0 | Liveness | GET /healthz | 200 {"status":"ok"} | `test_fr09_healthz_returns_200_status_ok` | present |
| TC-FR09-02 | AC-9.2 | Positive | P0 | Readiness | database up, revision head | 200 | `test_fr09_readyz_returns_200_when_db_up_and_at_head` | present |
| TC-FR09-03 | AC-9.3 | Negative | P0 | Database down | GET /readyz with database unavailable | 503 naming the database | `test_fr09_readyz_returns_503_naming_db_unavailable` | present |
| TC-FR09-04 | AC-9.4 | Boundary | P0 | One revision behind | head-1 | 503 naming the migration | `test_fr09_readyz_returns_503_naming_migration_behind_head` | present |
| TC-FR09-05 | AC-9.5 | Positive | P1 | Metrics content | 3 done, 1 failed, 2 rejections, known durations, admin key | task counts, p50/p95/p99, rejection total | `test_fr09_metrics_reports_task_counts_latency_p50_p95_p99_and_rejections` | present |
| TC-FR09-06 | AC-9.5 | Negative | P0 | Metrics scope | write key on /v1/metrics | 403 | `test_fr09_metrics_requires_admin_scope` | present |
| TC-FR09-07 | AC-9.6 | Positive | P1 | Configured listen address | make run with host 127.0.0.1, port 18765 | /healthz 200 on that port | `test_fr09_uvicorn_starts_app_on_configured_host_and_port` | present |
| TC-FR09-08 | AC-9.6 | Boundary | P2 | Host and port defaults | TASKQ_HOST and TASKQ_PORT empty | 127.0.0.1:8000 | `test_fr09_host_port_config_defaults` | present |
| TC-FR09-09 | AC-9.7 | Boundary | P2 | Log level and format values | empty, DEBUG/text, WARNING/json and other listed values | accepted; defaults INFO/json | `test_fr09_log_level_and_format_accept_listed_values_with_defaults` | present |
| TC-FR09-10 | AC-9.8 | Edge | P1 | healthcheck command | python -m taskq_api healthcheck with service up and down | exit 0 up; non-zero down | `test_fr09_healthcheck_command_reports_service_health` | present |
| TC-FR09-11 | - | Positive | P0 | Stated start command | uvicorn taskq_api.app:app | /healthz 200 from the spawned process | `test_fr09_uvicorn_as_stated_command_serves_healthz` | present |

### FR-10: 錯誤契約(RFC 7807)

| TC ID | AC | Category | Pri | Description | Input | Expected output | Test function | Status |
|---|---|---|---|---|---|---|---|---|
| TC-FR10-01 | AC-10.1 | Negative | P0 | All non-2xx are problem+json | 10 error triggers | Content-Type application/problem+json | `test_fr10_all_non_2xx_responses_are_problem_json` | present |
| TC-FR10-02 | AC-10.2 | Positive | P0 | Problem body fields | trigger a 404 | type, title, status, detail, instance, correlation_id | `test_fr10_problem_body_has_all_required_fields` | present |
| TC-FR10-03 | AC-10.3 | Negative | P0 | No internal detail leaks | injected exception text with SQL, path, Traceback | 500 without any of them | `test_fr10_internal_error_detail_leaks_no_sql_trace_path_or_schema` | present |
| TC-FR10-04 | AC-10.4 | Positive | P1 | Correlation id | trigger a 404 with JSON logging | same id in header, body and log | `test_fr10_correlation_id_matches_header_body_and_log` | present |
| TC-FR10-05 | AC-10.5 | Positive | P0 | Status to type mapping | 8 statuses of AC-10.5 | type URI matches the table | `test_fr10_status_to_type_uri_mapping_matches_table` | present |
| TC-FR10-06 | AC-10.6 | Edge | P0 | CancelledError is not a 500 | raise CancelledError in a request | propagates | `test_fr10_cancelled_error_is_not_converted_to_500` | present |
| TC-FR10-07 | - | Boundary | P1 | Failure after response started | streaming route raising after first chunk | error raised; only one response start | `test_fr10_failure_after_response_start_is_raised_and_not_answered_twice` | present |
| TC-FR10-08 | - | Edge | P2 | Non-HTTP ASGI scope | non-http scope through middleware | forwarded unchanged; no correlation id | `test_fr10_non_http_scope_is_forwarded_unchanged_without_correlation_id` | present |

## 5. Non-functional requirement test cases

### NFR-01: 效能與查詢效率 (performance)

| TC ID | AC | Category | Pri | Description | Input | Expected output | Test function | Status |
|---|---|---|---|---|---|---|---|---|
| TC-N01-01 | AC-N1.1 | Boundary | P1 | GET task latency | 10,000 rows, 200 rounds, SQLite file | p95 < 30 ms | `test_nfr01_get_task_p95_under_30ms_with_10000_rows` | present |
| TC-N01-02 | AC-N1.2 | Boundary | P1 | List latency | 10,000 rows, limit=50, 100 rounds | p95 < 80 ms | `test_nfr01_list_tasks_limit_50_p95_under_80ms_with_10000_rows` | present |
| TC-N01-03 | AC-N1.3 | Edge | P0 | Constant statement count | list with 1 row and 50 rows | same SQL count | `test_nfr01_list_sql_statement_count_constant_across_row_counts` | present |
| TC-N01-04 | AC-N1.4 | Positive | P2 | Measurement tool | inspect latency tests | use pytest-benchmark | `test_nfr01_latency_tests_measure_with_pytest_benchmark` | present |

### NFR-02: HTTP 與資料層安全 (security)

| TC ID | AC | Category | Pri | Description | Input | Expected output | Test function | Status |
|---|---|---|---|---|---|---|---|---|
| TC-N02-01 | AC-N2.1 | Negative | P0 | No shell, eval, exec | scan 03-development/src (builtin-call reading, SRS 7 NFR-99 a) | 0 hits | `test_nfr02_no_shell_eval_exec` | present |
| TC-N02-02 | AC-N2.2 | Negative | P0 | No SQL built by f-string, % or + | scan sources | 0 hits | `test_nfr02_no_sql_built_by_fstring_percent_or_plus` | present |
| TC-N02-03 | AC-N2.3 | Positive | P0 | Hashed key, constant-time compare | create and verify a key | hash stored; compare_digest used | `test_nfr02_api_key_hashed_and_compared_in_constant_time` | present |
| TC-N02-04 | AC-N2.4 | Negative | P0 | 403 hides existence | write key DELETE on existing and unknown id | identical 403 | `test_nfr02_forbidden_response_does_not_reveal_resource_existence` | present |
| TC-N02-05 | AC-N2.5 | Negative | P0 | Error bodies leak nothing | statuses 401,403,404,409,422,429,500,503 | no trace, SQL or path | `test_nfr02_error_bodies_contain_no_trace_sql_or_path` | present |
| TC-N02-06 | AC-N2.6 | Boundary | P0 | CORS default deny | TASKQ_CORS_ORIGINS="", Origin https://evil.example | no allow-origin header; preflight 403 problem+json | `test_nfr02_cors_rejects_all_origins_by_default` | present |
| TC-N02-07 | AC-N2.6 | Negative | P0 | CORS allow list | list=https://ok.example; listed and unlisted origins | listed allowed; unlisted not | `test_nfr02_cors_allows_only_listed_origins` | present |
| TC-N02-08 | AC-N2.7 | Positive | P0 | bandit | bandit -r 03-development/src/ | 0 HIGH, 0 MEDIUM | `test_nfr02_bandit_reports_no_high_or_medium` | present |

### NFR-03: 錯誤處理、交易與非同步正確性 (error_handling)

| TC ID | AC | Category | Pri | Description | Input | Expected output | Test function | Status |
|---|---|---|---|---|---|---|---|---|
| TC-N03-01 | AC-N3.1 | Negative | P0 | Commit or rollback per request | no fault and raise after insert | 1 row; 0 rows | `test_nfr03_transaction_commits_or_rolls_back_per_request` | present |
| TC-N03-02 | AC-N3.2 | Negative | P1 | No bare except or silent pass | AST scan of sources | 0 hits | `test_nfr03_no_bare_except_or_except_exception_pass` | present |
| TC-N03-03 | AC-N3.3 | Edge | P0 | CancelledError re-raised | cancel in-flight work; inspect handlers | always propagates | `test_nfr03_cancelled_error_is_always_reraised` | present |
| TC-N03-04 | AC-N3.4 | Negative | P0 | No endless retry | GET /readyz with database down | 503 after a single attempt | `test_nfr03_db_connection_failure_returns_503_without_endless_retry` | present |
| TC-N03-05 | AC-N3.5 | Edge | P0 | No orphan after timeout | "sleep 30", timeout 0.5 s | no live child | `test_nfr03_task_timeout_leaves_no_orphan_process` | present |
| TC-N03-06 | AC-N3.6 | Edge | P0 | Failed migration rolls back | v2 data with result_json "not-json"; upgrade | database stays at v2 | `test_nfr03_failed_migration_rolls_back_to_previous_revision` | present |

### NFR-04: 敏感資料遮蔽 (security)

| TC ID | AC | Category | Pri | Description | Input | Expected output | Test function | Status |
|---|---|---|---|---|---|---|---|---|
| TC-N04-01 | AC-N4.1 | Negative | P0 | Redaction patterns | one line per AC-N4.1 secret pattern | whole line becomes [REDACTED] | `test_nfr04_redacts_whole_line_for_each_secret_pattern` | present |
| TC-N04-02 | AC-N4.1 | Negative | P0 | Redaction in tails, logs, errors | sk- token on stdout, stderr and in a rejected command | secret absent everywhere | `test_nfr04_secrets_redacted_in_stored_tails_logs_and_error_bodies` | present |
| TC-N04-03 | AC-N4.2 | Negative | P0 | Database URL never exposed | postgresql URL with password; database down and up | password absent from logs, 503 body and metrics | `test_nfr04_db_url_absent_from_logs_errors_and_metrics` | present |
| TC-N04-04 | AC-N4.3 | Negative | P0 | Key plaintext not persisted | create admin key, search DB file and logs | 0 hits | `test_nfr04_api_key_plaintext_never_persisted` | present |
| TC-N04-05 | - | Negative | P0 | Configured logger redacts | record containing an sk- token | [REDACTED]; secret absent | `test_nfr04_configured_logger_emits_redacted_for_secret` | present |
| TC-N04-06 | - | Negative | P0 | Error detail redacted | AppError whose detail holds a secret | detail is [REDACTED] | `test_nfr04_error_body_replaces_secret_detail_with_redacted` | present |
| TC-N04-07 | - | Edge | P2 | Redaction idempotence (property) | generated text | redact(redact(x)) == redact(x) | `test_nfr04_redaction_idempotent_property` | present |

### NFR-05: 文件覆蓋 (documentation)

| TC ID | AC | Category | Pri | Description | Input | Expected output | Test function | Status |
|---|---|---|---|---|---|---|---|---|
| TC-N05-01 | AC-N5.1 | Positive | P2 | Docstrings with requirement refs | scan public symbols | 100% with [FR-XX] or [NFR-XX] | `test_nfr05_public_symbols_have_docstrings_with_requirement_refs` | present |
| TC-N05-02 | AC-N5.2 | Positive | P2 | OpenAPI summary and description | GET /openapi.json | no operation lacks either | `test_nfr05_openapi_every_endpoint_has_summary_and_description` | present |

### NFR-06: 架構分層契約 (architecture_constraints)

| TC ID | AC | Category | Pri | Description | Input | Expected output | Test function | Status |
|---|---|---|---|---|---|---|---|---|
| TC-N06-01 | AC-N6.1 | Positive | P1 | Layers and independence contracts | parse .importlinter | api > service > repository > models; config/errors independent | `test_nfr06_importlinter_declares_layers_and_independence_contracts` | present |
| TC-N06-02 | AC-N6.2 | Positive | P1 | Forbidden sqlalchemy contract | parse .importlinter | forbidden for every non-repository module | `test_nfr06_importlinter_forbids_sqlalchemy_outside_repository` | present |
| TC-N06-03 | AC-N6.3 | Positive | P1 | lint-imports | run lint-imports | exit 0 | `test_nfr06_lint_imports_exits_zero` | present |
| TC-N06-04 | AC-N6.3 | Negative | P1 | Contract rejects a violation | temporary copy with sqlalchemy import in service or api | lint-imports fails | `test_nfr06_lint_imports_rejects_sqlalchemy_import_in_service_or_api` | present |
| TC-N06-05 | AC-N6.4 | Negative | P2 | No contract weakening | parse .importlinter | no wildcard ignore_imports; no downgraded contract | `test_nfr06_importlinter_has_no_wildcard_ignore_or_downgraded_contract` | present |
| TC-N06-06 | AC-N6.5 | Edge | P2 | CRG cohesion rule untouched | inspect configuration | crg_cohesion_healthy at default | `test_nfr06_crg_cohesion_healthy_left_at_default` | present |

### NFR-07: 依賴與授權合規 (license_compliance)

| TC ID | AC | Category | Pri | Description | Input | Expected output | Test function | Status |
|---|---|---|---|---|---|---|---|---|
| TC-N07-01 | AC-N7.1 | Positive | P1 | Pins and lock | requirements.txt and requirements.lock | every runtime line ==; transitive locked | `test_nfr07_requirements_pinned_and_lock_covers_transitive` | present |
| TC-N07-02 | AC-N7.2 | Negative | P1 | Licence allow list | every dependency in scope | only MIT, MIT-0, BSD-2/3, Apache-2.0, PSF | `test_nfr07_every_dependency_license_is_in_allowlist` | present |
| TC-N07-03 | AC-N7.3 | Edge | P1 | Runtime tree licences | pip-licenses over runtime tree (SRS 7 NFR-99 b) | all allowed | `test_nfr07_runtime_dependency_licenses` | present |
| TC-N07-04 | AC-N7.4 | Positive | P2 | SBOM | 08-config/SBOM.json | name, version, license, direct or transitive per entry | `test_nfr07_sbom_lists_name_version_license_and_relation` | present |
| TC-N07-05 | AC-N7.5 | Positive | P2 | Dev requirements | requirements-dev.txt | import-linter, pip-licenses, mutmut, pytest-benchmark, httpx declared | `test_nfr07_requirements_dev_declares_required_tools` | present |

### NFR-08: 變異測試 (mutation_testing)

| TC ID | AC | Category | Pri | Description | Input | Expected output | Test function | Status |
|---|---|---|---|---|---|---|---|---|
| TC-N08-01 | AC-N8.1 | Positive | P1 | Mutation testing enabled | .methodology/harness_config.json | features.mutation_testing true | `test_nfr08_harness_config_enables_mutation_testing` | present |
| TC-N08-02 | AC-N8.2 | Boundary | P1 | Mutation score threshold | mutmut run on service/ and repository/ | score >= 70 | none: verified by harness mutation_testing dimension (mutmut run) | harness |
| TC-N08-03 | AC-N8.3 | Positive | P2 | Mutation scope and reason | harness_config.json | service and repository only, reason recorded | `test_nfr08_mutation_scope_limited_to_service_and_repository_with_reason` | present |

### NFR-09: 驗證真實性(零 skip 鐵律) (test_assertion_quality)

| TC ID | AC | Category | Pri | Description | Input | Expected output | Test function | Status |
|---|---|---|---|---|---|---|---|---|
| TC-N09-01 | AC-N9.1 | Negative | P0 | No skip or xfail | scan test sources | 0 skip, skipif, xfail | `test_nfr09_no_skip_skipif_xfail_in_test_sources` | present |
| TC-N09-02 | AC-N9.2 | Boundary | P0 | Zero skipped, all green | pytest 03-development/tests -q | skipped = 0; no failures | none: verified by harness suite run zero-skip check (phase_truth_verifier) | harness |
| TC-N09-03 | AC-N9.3 | Negative | P0 | Every test asserts | AST scan of tests | zero_assert = 0 | `test_nfr09_every_test_function_has_an_assert` | present |
| TC-N09-04 | AC-N9.4 | Negative | P0 | No test exclusion | scan configuration and commands | no --ignore, -k, --deselect, collect_ignore, removed testpaths | `test_nfr09_no_test_exclusion_via_ignore_deselect_or_testpaths` | present |
| TC-N09-05 | AC-N9.5 | Edge | P1 | Migration tests use a real file | inspect FR-07 tests | SQLite file, not in-memory | `test_nfr09_migration_tests_use_sqlite_file_not_in_memory` | present |
| TC-N09-06 | AC-N9.6 | Positive | P1 | Traceability status | TRACEABILITY_MATRIX.md | VERIFIED only for executed, passing tests | none: verified by harness-rendered TRACEABILITY_MATRIX.md from live test results | harness |
| TC-N09-07 | AC-N9.7 | Edge | P1 | High-risk modules tested | four modules of AC-N9.7 | each has dedicated tests | `test_nfr09_high_risk_modules_each_have_dedicated_tests` | present |

### NFR-10: 整合覆蓋 (integration_coverage)

| TC ID | AC | Category | Pri | Description | Input | Expected output | Test function | Status |
|---|---|---|---|---|---|---|---|---|
| TC-N10-01 | AC-N10.1 | Boundary | P0 | Integration line coverage | pytest 03-development/tests/integration --cov | >= 80% | none: verified by harness integration_coverage dimension (pytest-cov on the integration suite) | harness |
| TC-N10-02 | AC-N10.2 | Negative | P1 | Tests drive the app over ASGI | scan integration tests | ASGITransport; no direct handler calls | `test_nfr10_integration_tests_drive_app_via_asgitransport` | present |
| TC-N10-03 | AC-N10.3 | Positive | P1 | Required scenarios present | scan integration suite | CRUD chain, 401/403/404/409/422/429/503, migration, rate limit, drain | `test_nfr10_integration_suite_covers_required_scenarios` | present |
| TC-N10-04 | AC-N10.4 | Boundary | P0 | Total line coverage | pytest 03-development/tests --cov | TOTAL 100% | none: verified by harness test_coverage dimension (pytest-cov over the whole suite) | harness |

### NFR-11: 可讀性 (readability)

| TC ID | AC | Category | Pri | Description | Input | Expected output | Test function | Status |
|---|---|---|---|---|---|---|---|---|
| TC-N11-01 | AC-N11.1 | Boundary | P1 | Maintainability index | LLOC-weighted radon MI | >= 80 | `test_nfr11_project_maintainability_index_at_least_80` | present |
| TC-N11-02 | AC-N11.2 | Boundary | P1 | Cyclomatic complexity | every function | <= 10 | `test_nfr11_function_cyclomatic_complexity_at_most_10` | present |
| TC-N11-03 | AC-N11.3 | Boundary | P2 | File and directory size | all source files and directories | <= 400 lines; <= 15 files | `test_nfr11_file_line_and_directory_file_limits` | present |
| TC-N11-04 | AC-N11.4 | Boundary | P2 | Handler length | every API handler | <= 40 lines | `test_nfr11_api_handlers_at_most_40_lines` | present |

### NFR-12: 系統驗證目標 (execute_verification_target)

| TC ID | AC | Category | Pri | Description | Input | Expected output | Test function | Status |
|---|---|---|---|---|---|---|---|---|
| TC-N12-01 | AC-N12.1 | Positive | P1 | verify-system chain | parse Makefile | upgrade, tests, /healthz and /readyz smoke, downgrade base, upgrade | `test_nfr12_makefile_verify_system_chains_required_steps` | present |
| TC-N12-02 | AC-N12.2 | Positive | P0 | verify-system result | make verify-system | exit 0 and stdout verify-system: PASS | none: verified by harness execute_verification_target dimension (make verify-system) | harness |
| TC-N12-03 | AC-N12.3 | Boundary | P2 | .env.example variables | grep -c "^TASKQ_" .env.example | 12, each commented | `test_nfr12_env_example_declares_twelve_commented_taskq_variables` | present |

## 6. Cross-requirement integration cases

| TC ID | AC | Category | Pri | Description | Input | Expected output | Test function | Status |
|---|---|---|---|---|---|---|---|---|
| TC-INT-01 | - | Positive | P0 | CRUD and run chain | create, list, run, metrics, delete over ASGI | each step succeeds | `test_task_lifecycle_from_creation_to_deletion` | present |
| TC-INT-02 | - | Negative | P1 | Unsuccessful run | failing and timing-out commands | recorded as failed or timeout | `test_unsuccessful_run_is_recorded` | present |
| TC-INT-03 | - | Negative | P0 | Error codes end to end | 401, 403, 404, 409, 422 triggers | matching problem documents | `test_rejected_requests_answer_with_problem_documents` | present |
| TC-INT-04 | - | Boundary | P0 | Limit and recovery end to end | burst=2, rate=2, wait Retry-After | 200, 200, 429, 200 | `test_rate_limit_triggers_and_recovers` | present |
| TC-INT-05 | - | Edge | P0 | Migration versus readiness | downgrade then upgrade a served database | 503 then 200; task kept | `test_migration_round_trip_moves_readiness_and_keeps_tasks` | present |
| TC-INT-06 | - | Positive | P1 | Drain end to end | shutdown with a run in flight | task done | `test_shutdown_drains_the_run_in_flight` | present |
| TC-INT-07 | - | Positive | P2 | Seed then list | python -m taskq_api seed | 3 tasks listed | `test_seed_command_adds_tasks_that_the_api_lists` | present |
| TC-INT-08 | - | Positive | P1 | Served app starts and answers health routes | GET each parametrized health route | the expected status | `test_app_starts_and_health_endpoint_returns_200` | present |
| TC-INT-09 | - | Positive | P0 | API, database and runner wired through `taskq_api.app` | create and run "echo wired" | done; exit_code 0; stdout "wired"; task_results row for the run | `test_e2e_api_to_database_and_runner_wired` | present |

## 7. Coverage summary

| Requirement | Cases | Positive | Negative | Boundary | Edge | present |
|---|---|---|---|---|---|---|
| FR-01 | 25 | 5 | 11 | 4 | 5 | 25 |
| FR-02 | 23 | 6 | 9 | 4 | 4 | 23 |
| FR-03 | 9 | 4 | 3 | 1 | 1 | 9 |
| FR-04 | 6 | 1 | 2 | 1 | 2 | 6 |
| FR-05 | 13 | 2 | 1 | 6 | 4 | 13 |
| FR-06 | 9 | 3 | 3 | 2 | 1 | 9 |
| FR-07 | 13 | 7 | 2 | 1 | 3 | 13 |
| FR-08 | 15 | 3 | 4 | 6 | 2 | 15 |
| FR-09 | 11 | 5 | 2 | 3 | 1 | 11 |
| FR-10 | 8 | 3 | 2 | 1 | 2 | 8 |
| NFR-01 | 4 | 1 | 0 | 2 | 1 | 4 |
| NFR-02 | 8 | 2 | 5 | 1 | 0 | 8 |
| NFR-03 | 6 | 0 | 3 | 0 | 3 | 6 |
| NFR-04 | 7 | 0 | 6 | 0 | 1 | 7 |
| NFR-05 | 2 | 2 | 0 | 0 | 0 | 2 |
| NFR-06 | 6 | 3 | 2 | 0 | 1 | 6 |
| NFR-07 | 5 | 3 | 1 | 0 | 1 | 5 |
| NFR-08 | 3 | 2 | 0 | 1 | 0 | 2 |
| NFR-09 | 7 | 1 | 3 | 1 | 2 | 5 |
| NFR-10 | 4 | 1 | 1 | 2 | 0 | 2 |
| NFR-11 | 4 | 0 | 0 | 4 | 0 | 4 |
| NFR-12 | 3 | 2 | 0 | 1 | 0 | 2 |
