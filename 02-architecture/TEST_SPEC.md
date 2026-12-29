# TEST_SPEC.md — taskq-api named test-case catalog

**Project**: taskq-api  
**SRS version**: 01-requirements/SRS.md (2026-12-28)  
**SAD version**: 02-architecture/SAD.md  
**TEST_INVENTORY.yaml version**: format 1.1 (naming authority; its names are used verbatim)  
**Generated**: 2026-12-29

## Conventions

- Rows that share a test function name are the scenarios of one parametrized test: one collected test item per row, each with its own Inputs and Expected.
- `state_mode="isolate_per_test"`: function-scoped database file, app instance and rate buckets.
- `subprocess_mode="in_process"`: the app runs in the test process over `httpx.ASGITransport` with the lifespan entered; only the task command is a child process.
- `subprocess_mode="out_of_process"`: a CLI or server child sharing a SQLite file with the test (`shared_state`). `PYTHONPATH` is propagated to the child, except with `launch="as_stated"`: the command runs verbatim from the project root with `PYTHONPATH` removed (environment such as `TASKQ_DB_URL` is still set).
- Subprocess, HTTP, database and concurrency cases live under `03-development/tests/integration/`; this includes every case forced by `SAD:` triggers.
- `result…` names in predicates are observations made by the test on the product.

## NFR Pattern Activation

| Pattern | Trigger (SRS keyword / SAD module / SEC threat) | Activated |
|---|---|---|
| NP-01 (auth 401) | SRS: API key; SEC: T-01 | ✅ |
| NP-02 (authz 403) | SRS: scope; SEC: T-02 | ✅ |
| NP-03 (rate limit 429) | SRS: rate limit; SEC: T-03, T-07 | ✅ |
| NP-04 (validation 422) | SRS: validation; SEC: T-05, T-08 | ✅ |
| NP-05 (idempotency) | not found | ❌ |
| NP-06 (latency SLA) | SRS: p95 | ✅ |
| NP-07 (dependency fault) | SRS: DB unavailable (NFR-03). No cache or network client in SAD | ✅ |
| NP-08 (security attack) | SRS: injection; SEC: T-04, T-05, T-06, T-08, T-09, T-10, T-11 | ✅ |
| NP-09 (audit log) | SRS: log, correlation_id | ✅ |
| NP-10 (data round-trip) | SRS: migration round-trip | ✅ |
| NP-11 (backward compat) | SRS: revision, migration | ✅ |
| NP-12 (pagination) | SRS: limit, cursor | ✅ |
| NP-13 (concurrency) | SAD: service.runner, service.rate_limit, service.runner.runs (D-3) | ✅ |
| NP-14 (encryption) | SEC: T-04, T-06, T-09, T-10, T-11 (covered as hashing at rest and non-disclosure; SPEC.md states no TLS or at-rest encryption) | ✅ |
| NP-15 (timeout) | SRS: timeout; SAD: service.runner.process | ✅ |

SEC threat rows: T-01 FR-03; T-02 FR-04; T-03 FR-05; T-05 FR-01; T-06 FR-02; T-07 FR-08; T-09 FR-03; T-10 FR-10. T-04 (`taskq_api.api.middleware`, CORS) and T-11 (`models.redaction`) verify NFR-02 and NFR-04 and are placed in those sections. T-08 is verified by the static NFR-02 test in the downstream table.

## Functional Requirement Test Cases

### FR-01: 任務資源 CRUD API

**Classification**: API_ENDPOINT, DATA_ENTITY  
**Active Patterns**: NP-04, NP-08, NP-12

| # | Test Function | Inputs | Expected | Type | Derivation |
|---|---|---|---|---|---|
| 1 | `test_fr01_post_task_valid_write_key_returns_201_with_id` | scope="write"; command="echo hello"; name="job-a"; state_mode="isolate_per_test"; subprocess_mode="in_process"; expected_status="201" | 201 and uuid task id | happy_path | Q1; AC-1.1 |
| 2 | `test_fr01_task_create_model_accepts_command_and_optional_name_and_no_tags` | command="echo hello"; extra_field="tags" | model accepts command/name, rejects tags | validation | Q2; AC-1.1 |
| 3 | `test_fr01_get_task_returns_all_fields_without_tags` | scope="read"; command="echo hello"; name="job-a"; state_mode="isolate_per_test"; expected_status="200" | 200; id, command, name, status, created_at; no tags | happy_path | Q1; AC-1.2 |
| 4 | `test_fr01_list_tasks_filters_by_status` | status_filter="done"; seeded_done="2"; seeded_pending="3"; state_mode="isolate_per_test"; expected_status="200" | only the 2 done tasks | happy_path | Q1; AC-1.3 |
| 5 | `test_fr01_list_tasks_returns_newest_first` | seeded="3"; order="newest_first"; state_mode="isolate_per_test"; expected_status="200" | HTTP 200 | happy_path | Q1; AC-1.3 |
| 6 | `test_fr01_list_tasks_items_carry_no_tags` | seeded="3"; state_mode="isolate_per_test"; expected_status="200" | HTTP 200 | negative_constraint | Q8; AC-1.3 |
| 7 | `test_fr01_delete_task_removes_task_and_results_returns_204_empty` | scope="admin"; task_status="done"; seeded_results="2"; state_mode="isolate_per_test"; expected_status="204" | HTTP 204 | happy_path | Q1; AC-1.4 |
| 8 | `test_fr01_delete_task_failure_rolls_back_task_and_results` | fault="error_after_result_delete"; seeded_results="2"; state_mode="isolate_per_test" | task and results both remain | fault_injection | Q5; AC-1.4 |
| 9 | `test_fr01_rejects_empty_command` | command="" | validation error | validation | Q2; AC-1.5 |
| 10 | `test_fr01_command_length_boundary_1000_accepted_1001_rejected` | command_length="1000"; expected_rejected="False" | accepted | boundary | Q3; AC-1.5 |
| 11 | `test_fr01_command_length_boundary_1000_accepted_1001_rejected` | command_length="1001"; expected_rejected="True" | rejected | boundary | Q3; AC-1.5 |
| 12 | `test_fr01_rejects_nul_character_in_command` | command_prefix="echo a"; bad_codepoint="0" | rejected (command_prefix + chr(0)) | validation | Q2; AC-1.5 |
| 13 | `test_fr01_rejects_command_not_utf8_encodable` | command_prefix="echo a"; bad_codepoint="55296" | rejected (command_prefix + lone surrogate U+D800) | validation | Q2; AC-1.5 |
| 14 | `test_fr01_rejects_each_injection_blacklist_character` | command_prefix="echo a"; bad_codepoint="59"; command_suffix=" ls" | rejected | nfr_pattern | Q6/1c/NP-08; Q6/NP-04; AC-1.5 |
| 15 | `test_fr01_rejects_each_injection_blacklist_character` | command_prefix="echo a "; bad_codepoint="124"; command_suffix=" wc" | rejected | nfr_pattern | Q6/1c/NP-08; Q6/NP-04; AC-1.5 |
| 16 | `test_fr01_rejects_each_injection_blacklist_character` | command_prefix="echo a "; bad_codepoint="38"; command_suffix=" ls" | rejected | nfr_pattern | Q6/1c/NP-08; Q6/NP-04; AC-1.5 |
| 17 | `test_fr01_rejects_each_injection_blacklist_character` | command_prefix="echo "; bad_codepoint="36"; command_suffix="HOME" | rejected | nfr_pattern | Q6/1c/NP-08; Q6/NP-04; AC-1.5 |
| 18 | `test_fr01_rejects_each_injection_blacklist_character` | command_prefix="echo a "; bad_codepoint="62"; command_suffix=" out" | rejected | nfr_pattern | Q6/1c/NP-08; Q6/NP-04; AC-1.5 |
| 19 | `test_fr01_rejects_each_injection_blacklist_character` | command_prefix="echo a "; bad_codepoint="60"; command_suffix=" in" | rejected | nfr_pattern | Q6/1c/NP-08; Q6/NP-04; AC-1.5 |
| 20 | `test_fr01_rejects_each_injection_blacklist_character` | command_prefix="echo "; bad_codepoint="96"; command_suffix="id" | rejected | nfr_pattern | Q6/1c/NP-08; Q6/NP-04; AC-1.5 |
| 21 | `test_fr01_accepts_newline_in_command` | first_line="echo a"; second_line="echo b"; joiner_codepoint="10" | accepted (two lines joined by newline) | boundary | Q3; AC-1.5 |
| 22 | `test_fr01_invalid_body_returns_422_problem_json` | command=""; state_mode="isolate_per_test"; expected_status="422" | HTTP 422 | nfr_pattern | Q6/NP-04; AC-1.5 |
| 23 | `test_fr01_duplicate_name_returns_409` | name="job-a"; command="echo b"; state_mode="isolate_per_test"; expected_status="409" | HTTP 409 | validation | Q2; AC-1.6 |
| 24 | `test_fr01_omitted_name_is_not_subject_to_uniqueness` | command="echo a"; posts="2"; state_mode="isolate_per_test"; expected_status="201" | 201 twice | boundary | Q3; AC-1.6 |
| 25 | `test_fr01_unknown_task_id_returns_404_problem_json` | route="GET /v1/tasks/{id}"; scope="read"; task_id="00000000-0000-0000-0000-000000000000"; state_mode="isolate_per_test"; expected_status="404" | HTTP 404 | validation | Q2; AC-1.7 |
| 26 | `test_fr01_cursor_pagination_walks_all_tasks_without_duplicates_or_gaps` | seeded="125"; limit="50"; state_mode="isolate_per_test"; expected_status="200" | 3 pages, 125 distinct ids | nfr_pattern | Q6/NP-12; AC-1.8 |
| 27 | `test_fr01_cursor_pagination_issues_no_sql_offset` | seeded="60"; limit="50"; pages_requested="2"; precondition="request page 1, then follow its next cursor to page 2; record SQL and bound parameters of every statement of both requests; count a statement only when the value of its OFFSET is non-zero (SQLite renders OFFSET 0 for a LIMIT-only select)"; state_mode="isolate_per_test"; expected_status="200" | HTTP 200 | negative_constraint | Q8; AC-1.8 |
| 28 | `test_fr01_list_default_limit_is_50` | seeded="60"; state_mode="isolate_per_test"; expected_status="200" | HTTP 200 | boundary | Q3; AC-1.9 |
| 29 | `test_fr01_list_limit_200_accepted_201_returns_422` | limit="200"; state_mode="isolate_per_test"; expected_status="200" | HTTP 200 | boundary | Q3; Q6/NP-12; AC-1.9 |
| 30 | `test_fr01_list_limit_200_accepted_201_returns_422` | limit="201"; state_mode="isolate_per_test"; expected_status="422" | HTTP 422 | boundary | Q3; Q6/NP-12; AC-1.9 |
| 31 | `test_fr01_delete_running_task_returns_409_and_keeps_task` | task_status="running"; scope="admin"; state_mode="isolate_per_test"; expected_status="409" | HTTP 409 | state_transition | Q4; AC-1.10 |
| 32 | `test_fr01_unknown_task_id_returns_404_problem_json` | route="DELETE /v1/tasks/{id}"; scope="admin"; task_id="00000000-0000-0000-0000-000000000000"; state_mode="isolate_per_test"; expected_status="404" | HTTP 404 | validation | Q2; AC-1.7; SAD 3.2 |
| 33 | `test_fr01_malformed_cursor_returns_422_problem_json` | cursor="not-a-valid-cursor!"; scope="read"; state_mode="isolate_per_test"; expected_status="422" | HTTP 422 | validation | Q2; AC-1.8; SAD 3.2 |

**Sub-assertions**

| rule_id | predicate | applies_to |
|---|---|---|
| FR-01-S01 | `result_status == int(expected_status)` | 1, 3, 4, 5, 6, 7, 22, 23, 24, 25, 26, 27, 28, 29, 30, 31, 32, 33 |
| FR-01-S02 | `len(result_task_id) == 36` | 1 |
| FR-01-S03 | `result_model_command == command` | 2 |
| FR-01-S04 | `result_model_name == None` | 2 |
| FR-01-S05 | `extra_field in result_error_fields` | 2 |
| FR-01-S06 | `result_body_command == command` | 3 |
| FR-01-S07 | `"tags" not in result_body_keys` | 3 |
| FR-01-S08 | `len(result_items) == 2` | 4 |
| FR-01-S09 | `all(item == status_filter for item in result_item_statuses)` | 4 |
| FR-01-S10 | `result_names_in_order == result_names_newest_first` | 5 |
| FR-01-S11 | `"tags" not in result_item_keys` | 6 |
| FR-01-S12 | `result_body == ""` | 7 |
| FR-01-S13 | `result_task_rows == 0` | 7 |
| FR-01-S14 | `result_result_rows == 0` | 7 |
| FR-01-S15 | `result_status == 500` | 8 |
| FR-01-S16 | `result_task_rows == 1` | 8, 31 |
| FR-01-S17 | `result_result_rows == int(seeded_results)` | 8 |
| FR-01-S18 | `result_rejected == True` | 9, 12, 13, 14, 15, 16, 17, 18, 19, 20 |
| FR-01-S19 | `result_rejected == bool(int(command_length) > 1000)` | 10, 11 |
| FR-01-S20 | `chr(int(bad_codepoint)) in result_command` | 14, 15, 16, 17, 18, 19, 20 |
| FR-01-S21 | `result_rejected == False` | 21 |
| FR-01-S22 | `result_content_type == "application/problem+json"` | 22 |
| FR-01-S23 | `result_problem_type == "/errors/conflict"` | 23 |
| FR-01-S24 | `len(set(result_task_ids)) == 2` | 24 |
| FR-01-S25 | `result_problem_type == "/errors/not-found"` | 25, 32 |
| FR-01-S26 | `len(result_all_ids) == 125` | 26 |
| FR-01-S27 | `len(set(result_all_ids)) == 125` | 26 |
| FR-01-S28 | `result_page_sizes == [50, 50, 25]` | 26 |
| FR-01-S29 | `result_nonzero_offset_statement_count == 0` | 27 |
| FR-01-S35 | `result_page_sizes == [50, 10]` | 27 |
| FR-01-S30 | `len(result_items) == 50` | 28 |
| FR-01-S31 | `result_limit_accepted == True` | 29 |
| FR-01-S32 | `result_limit_accepted == False` | 30 |
| FR-01-S33 | `result_problem_type == "/errors/validation"` | 33 |
| FR-01-S34 | `all(k in result_body_keys for k in ["id", "command", "name", "status", "created_at"])` | 3 |

**Properties**

| property_id | invariant | applies_to | test_function | review_ref | generator_strategy |
|---|---|---|---|---|---|
| PROP-FR01-cursor-roundtrip | `decode_cursor(encode_cursor(position)) == position` | 26 | `test_fr01_cursor_codec_roundtrip_property` | `02-architecture/TEST_SPEC.md` | position = (created_at, id) pairs, any microsecond and uuid |

### FR-02: 任務執行端點

**Classification**: API_ENDPOINT, STATE_MACHINE, INTEGRATION  
**Active Patterns**: NP-08, NP-13, NP-14, NP-15

| # | Test Function | Inputs | Expected | Type | Derivation |
|---|---|---|---|---|---|
| 1 | `test_fr02_run_returns_202_with_run_id` | scope="write"; command="echo hi"; state_mode="isolate_per_test"; subprocess_mode="in_process"; expected_status="202" | HTTP 202 | happy_path | Q1; AC-2.1 |
| 2 | `test_fr02_rerun_accepted_from_any_non_running_status` | start_status="pending"; state_mode="isolate_per_test"; subprocess_mode="in_process"; expected_status="202" | HTTP 202 | state_transition | Q4; AC-2.1 |
| 3 | `test_fr02_rerun_accepted_from_any_non_running_status` | start_status="done"; state_mode="isolate_per_test"; subprocess_mode="in_process"; expected_status="202" | HTTP 202 | state_transition | Q4; AC-2.1 |
| 4 | `test_fr02_rerun_accepted_from_any_non_running_status` | start_status="failed"; state_mode="isolate_per_test"; subprocess_mode="in_process"; expected_status="202" | HTTP 202 | state_transition | Q4; AC-2.1 |
| 5 | `test_fr02_rerun_accepted_from_any_non_running_status` | start_status="timeout"; state_mode="isolate_per_test"; subprocess_mode="in_process"; expected_status="202" | HTTP 202 | state_transition | Q4; AC-2.1 |
| 6 | `test_fr02_rerun_accepted_from_any_non_running_status` | start_status="interrupted"; state_mode="isolate_per_test"; subprocess_mode="in_process"; expected_status="202" | HTTP 202 | state_transition | Q4; AC-2.1 |
| 7 | `test_fr02_run_on_running_task_returns_409` | start_status="running"; state_mode="isolate_per_test"; expected_status="409" | HTTP 409 | state_transition | Q4; AC-2.1 |
| 8 | `test_fr02_run_state_transition_under_concurrent_load` | callers="10"; command="sleep 5"; start_status="pending"; state_mode="isolate_per_test"; subprocess_mode="in_process" | exactly one 202, nine 409 | nfr_pattern | Q6/1b/NP-13 |
| 9 | `test_fr02_runner_uses_create_subprocess_exec_with_shlex_split` | command="printf '%s' 'a b'"; subprocess_mode="in_process" | argv = [printf, %s, a b]; no shell | negative_constraint | Q8; AC-2.2 |
| 10 | `test_fr02_task_timeout_config_default_and_env_override` | env_value=""; expected_timeout="10.0" | default 10.0 | boundary | Q3; AC-2.3 |
| 11 | `test_fr02_task_timeout_config_default_and_env_override` | env_value="2.5"; expected_timeout="2.5" | override 2.5 | boundary | Q3; AC-2.3 |
| 12 | `test_fr02_runner_applies_configured_task_timeout` | env_var="TASKQ_TASK_TIMEOUT"; timeout_s="0.5"; precondition="the 0.5 s value is supplied only through env_var and read by config.py, never passed to the runner by the test"; command="sleep 30"; state_mode="isolate_per_test"; subprocess_mode="in_process" | run ends near the configured deadline, well below the 10.0 s default | nfr_pattern | Q6/1b/NP-15; AC-2.3 |
| 13 | `test_fr02_state_pending_running_done_on_exit_zero` | command="true"; state_mode="isolate_per_test"; subprocess_mode="in_process" | pending, running, done | state_transition | Q4; AC-2.4 |
| 14 | `test_fr02_state_failed_on_nonzero_exit` | command="false"; state_mode="isolate_per_test"; subprocess_mode="in_process" | failed | state_transition | Q4; AC-2.4 |
| 15 | `test_fr02_state_timeout_on_deadline_exceeded` | command="sleep 30"; timeout_s="0.5"; state_mode="isolate_per_test"; subprocess_mode="in_process" | timeout | state_transition | Q4; Q6/1b/NP-15; AC-2.4 |
| 16 | `test_fr02_run_result_persisted_with_all_result_columns` | command="echo hi"; state_mode="isolate_per_test"; subprocess_mode="in_process" | row with 5 result columns | integration | Q7/FR-07; AC-2.5 |
| 17 | `test_fr02_output_tails_keep_last_2000_characters` | stream="stdout"; emitted_chars="2500"; kept_chars="2000" | last 2000 characters | boundary | Q3; AC-2.5 |
| 18 | `test_fr02_list_runs_returns_history_newest_first` | scope="read"; seeded_runs="3"; state_mode="isolate_per_test"; expected_status="200" | HTTP 200 | happy_path | Q1; AC-2.6 |
| 19 | `test_fr02_timed_out_task_reads_as_200_with_status_timeout` | command="sleep 30"; timeout_s="0.5"; state_mode="isolate_per_test"; subprocess_mode="in_process"; expected_status="200" | HTTP 200 | validation | Q2; AC-2.7 |
| 20 | `test_sec_t06_subprocess_env_excludes_taskq_variables` | command="env"; leaked_prefix="TASKQ_"; leaked_canary="TASKQ_CANARY"; control_name="CONTROL_CANARY"; canary_value="canary-7f3a"; precondition="parent environment reduced to PATH, TASKQ_DB_URL, leaked_canary and control_name, both canaries set to canary_value"; state_mode="isolate_per_test"; subprocess_mode="in_process" | control variable printed, no TASKQ_* in child output | nfr_pattern | Q6/1c/NP-08; Q6/1c/NP-14 (T-06) |
| 21 | `test_fr02_unknown_task_id_returns_404_problem_json` | route="POST /v1/tasks/{id}/run"; scope="write"; task_id="00000000-0000-0000-0000-000000000000"; state_mode="isolate_per_test"; expected_status="404" | 404, not 409 | validation | Q2; SAD 3.2 |
| 22 | `test_fr02_unknown_task_id_returns_404_problem_json` | route="GET /v1/tasks/{id}/runs"; scope="read"; task_id="00000000-0000-0000-0000-000000000000"; state_mode="isolate_per_test"; expected_status="404" | HTTP 404 | validation | Q2; SAD 3.2 |
| 23 | `test_fr02_overlong_output_line_becomes_redacted` | emitted_line_chars="1000000"; filler_char="a"; newline_count="0"; state_mode="isolate_per_test"; subprocess_mode="in_process" | line stored as [REDACTED]; run done | boundary | Q3; SAD 3.5 |
| 24 | `test_fr02_output_tails_keep_last_2000_characters` | stream="stderr"; emitted_chars="2500"; kept_chars="2000" | last 2000 characters of stderr | boundary | Q3; AC-2.5 |

**Sub-assertions**

| rule_id | predicate | applies_to |
|---|---|---|
| FR-02-S01 | `result_status == int(expected_status)` | 1, 2, 3, 4, 5, 6, 7, 18, 19, 21, 22 |
| FR-02-S02 | `len(result_run_id) == 36` | 1 |
| FR-02-S03 | `result_problem_type == "/errors/conflict"` | 7 |
| FR-02-S04 | `result_accepted_count == 1` | 8 |
| FR-02-S05 | `result_conflict_count == int(callers) - 1` | 8 |
| FR-02-S06 | `result_argv == ["printf", "%s", "a b"]` | 9 |
| FR-02-S07 | `result_shell_used == False` | 9 |
| FR-02-S08 | `result_timeout == float(expected_timeout)` | 10, 11 |
| FR-02-S09 | `result_task_status == "timeout"` | 12, 15, 19 |
| FR-02-S10 | `result_elapsed_s < 5` | 12 |
| FR-02-S11 | `result_state_sequence == ["pending", "running", "done"]` | 13 |
| FR-02-S12 | `result_exit_code == 0` | 13, 16 |
| FR-02-S13 | `result_task_status == "failed"` | 14 |
| FR-02-S14 | `result_exit_code != 0` | 14 |
| FR-02-S15 | `"hi" in result_stdout_tail` | 16 |
| FR-02-S16 | `result_stderr_tail == ""` | 16 |
| FR-02-S17 | `result_duration_ms >= 0` | 16 |
| FR-02-S18 | `result_finished_at != None` | 16 |
| FR-02-S19 | `len(result_stdout_tail) == 2000` | 17 |
| FR-02-S20 | `result_stdout_tail == result_emitted[-2000:]` | 17 |
| FR-02-S21 | `len(result_runs) == 3` | 18 |
| FR-02-S22 | `result_finished_at_order == result_finished_at_newest_first` | 18 |
| FR-02-S23 | `leaked_prefix not in result_stdout_tail` | 20 |
| FR-02-S24 | `result_task_status == "done"` | 20, 23 |
| FR-02-S25 | `result_problem_type == "/errors/not-found"` | 21, 22 |
| FR-02-S26 | `result_stdout_tail.strip() == "[REDACTED]"` | 23 |
| FR-02-S27 | `control_name in result_stdout_tail` | 20 |
| FR-02-S28 | `leaked_canary not in result_stdout_tail` | 20 |
| FR-02-S29 | `len(result_stderr_tail) == 2000` | 24 |
| FR-02-S30 | `result_stderr_tail == result_emitted[-2000:]` | 24 |

### FR-03: API Key 認證

**Classification**: SECURITY_CONTROL  
**Active Patterns**: NP-01, NP-08, NP-14

| # | Test Function | Inputs | Expected | Type | Derivation |
|---|---|---|---|---|---|
| 1 | `test_fr03_missing_api_key_returns_401_problem_json` | api_key=""; route="GET /v1/tasks"; state_mode="isolate_per_test"; expected_status="401" | HTTP 401 | nfr_pattern | Q6/NP-01; AC-3.1 |
| 2 | `test_fr03_invalid_api_key_returns_401_problem_json` | api_key="not-a-real-key"; route="GET /v1/tasks"; state_mode="isolate_per_test"; expected_status="401" | HTTP 401 | nfr_pattern | Q6/1c/NP-01 (T-01); AC-3.1 |
| 3 | `test_fr03_key_stored_as_sha256_64_hex_without_plaintext` | scope="write"; hash_length="64"; state_mode="isolate_per_test" | SHA-256 hex only | nfr_pattern | Q6/1c/NP-14; AC-3.2 |
| 4 | `test_fr03_key_comparison_uses_hmac_compare_digest` | presented="abc"; stored="abd" | compare_digest called; mismatch | validation | Q2; AC-3.3 |
| 5 | `test_fr03_key_create_cli_prints_plaintext_once_with_scope` | command="python -m taskq_api key create --scope write"; launch="as_stated"; scope="write"; state_mode="isolate_per_test"; subprocess_mode="out_of_process"; shared_state="sqlite_file" | exit 0; plaintext printed once | interface_contract | Step 2.5; AC-3.4 |
| 6 | `test_fr03_revoked_key_returns_401` | revoked_at="2026-01-01T00:00:00"; state_mode="isolate_per_test"; expected_status="401" | HTTP 401 | validation | Q2; AC-3.5 |
| 7 | `test_fr03_healthz_and_readyz_require_no_api_key` | route="/healthz"; api_key=""; state_mode="isolate_per_test"; expected_status="200" | HTTP 200 | happy_path | Q1; AC-3.6 |
| 8 | `test_fr03_healthz_and_readyz_require_no_api_key` | route="/readyz"; api_key=""; state_mode="isolate_per_test"; expected_status="200" | HTTP 200 | happy_path | Q1; AC-3.6 |
| 9 | `test_nfr04_api_key_plaintext_never_persisted` | scope="admin"; persisted_hits="0"; state_mode="isolate_per_test"; subprocess_mode="out_of_process"; shared_state="sqlite_file" | plaintext absent from DB file and logs | nfr_pattern | Q6/1c/NP-08; Q6/1c/NP-14 (T-09); AC-N4.3 |

**Sub-assertions**

| rule_id | predicate | applies_to |
|---|---|---|
| FR-03-S01 | `result_status == int(expected_status)` | 1, 2, 6, 7, 8 |
| FR-03-S02 | `result_content_type == "application/problem+json"` | 1 |
| FR-03-S03 | `result_problem_type == "/errors/unauthenticated"` | 2, 6 |
| FR-03-S04 | `len(result_key_hash) == 64` | 3 |
| FR-03-S05 | `result_key_hash == result_sha256_of_plaintext` | 3 |
| FR-03-S06 | `result_plaintext_hits == 0` | 3 |
| FR-03-S07 | `result_compare_digest_calls >= 1` | 4 |
| FR-03-S08 | `result_match == False` | 4 |
| FR-03-S09 | `result_exit_code == 0` | 5 |
| FR-03-S10 | `result_plaintext_occurrences == 1` | 5 |
| FR-03-S11 | `result_stored_scope == scope` | 5 |
| FR-03-S12 | `result_auth_calls == 0` | 7, 8 |
| FR-03-S13 | `result_plaintext_hits_in_db == 0` | 9 |
| FR-03-S14 | `result_plaintext_hits_in_logs == 0` | 9 |

### FR-04: Scope 授權

**Classification**: SECURITY_CONTROL  
**Active Patterns**: NP-02

| # | Test Function | Inputs | Expected | Type | Derivation |
|---|---|---|---|---|---|
| 1 | `test_fr04_scope_hierarchy_read_write_admin_inclusion` | held="read"; required="read"; held_rank="1"; required_rank="1" | allowed | boundary | Q3; AC-4.1 |
| 2 | `test_fr04_scope_hierarchy_read_write_admin_inclusion` | held="read"; required="write"; held_rank="1"; required_rank="2" | denied | boundary | Q3; AC-4.1 |
| 3 | `test_fr04_scope_hierarchy_read_write_admin_inclusion` | held="read"; required="admin"; held_rank="1"; required_rank="3" | denied | boundary | Q3; AC-4.1 |
| 4 | `test_fr04_scope_hierarchy_read_write_admin_inclusion` | held="write"; required="read"; held_rank="2"; required_rank="1" | allowed | boundary | Q3; AC-4.1 |
| 5 | `test_fr04_scope_hierarchy_read_write_admin_inclusion` | held="write"; required="write"; held_rank="2"; required_rank="2" | allowed | boundary | Q3; AC-4.1 |
| 6 | `test_fr04_scope_hierarchy_read_write_admin_inclusion` | held="write"; required="admin"; held_rank="2"; required_rank="3" | denied | boundary | Q3; AC-4.1 |
| 7 | `test_fr04_scope_hierarchy_read_write_admin_inclusion` | held="admin"; required="read"; held_rank="3"; required_rank="1" | allowed | boundary | Q3; AC-4.1 |
| 8 | `test_fr04_scope_hierarchy_read_write_admin_inclusion` | held="admin"; required="write"; held_rank="3"; required_rank="2" | allowed | boundary | Q3; AC-4.1 |
| 9 | `test_fr04_scope_hierarchy_read_write_admin_inclusion` | held="admin"; required="admin"; held_rank="3"; required_rank="3" | allowed | boundary | Q3; AC-4.1 |
| 10 | `test_fr04_each_endpoint_enforces_its_required_scope` | route="POST /v1/tasks"; required="write"; lower_scope="read"; expected_status="201"; state_mode="isolate_per_test" | 201 with write; 403 with read; 401 without key | nfr_pattern | Q6/NP-02; AC-4.2 |
| 11 | `test_fr04_each_endpoint_enforces_its_required_scope` | route="GET /v1/tasks/{id}"; required="read"; lower_scope=""; expected_status="200"; state_mode="isolate_per_test" | 200 with read; 401 without key | happy_path | Q6/NP-02; AC-4.2 |
| 12 | `test_fr04_each_endpoint_enforces_its_required_scope` | route="GET /v1/tasks"; required="read"; lower_scope=""; expected_status="200"; state_mode="isolate_per_test" | 200 with read; 401 without key | nfr_pattern | Q6/NP-02; AC-4.2 |
| 13 | `test_fr04_each_endpoint_enforces_its_required_scope` | route="DELETE /v1/tasks/{id}"; required="admin"; lower_scope="write"; expected_status="204"; state_mode="isolate_per_test" | 204 with admin; 403 with write; 401 without key | nfr_pattern | Q6/NP-02; AC-4.2 |
| 14 | `test_fr04_each_endpoint_enforces_its_required_scope` | route="POST /v1/tasks/{id}/run"; required="write"; lower_scope="read"; expected_status="202"; state_mode="isolate_per_test" | 202 with write; 403 with read; 401 without key | nfr_pattern | Q6/NP-02; AC-4.2 |
| 15 | `test_fr04_each_endpoint_enforces_its_required_scope` | route="GET /v1/tasks/{id}/runs"; required="read"; lower_scope=""; expected_status="200"; state_mode="isolate_per_test" | 200 with read; 401 without key | nfr_pattern | Q6/NP-02; AC-4.2 |
| 16 | `test_fr04_each_endpoint_enforces_its_required_scope` | route="GET /v1/metrics"; required="admin"; lower_scope="write"; expected_status="200"; state_mode="isolate_per_test" | 200 with admin; 403 with write; 401 without key | nfr_pattern | Q6/NP-02; AC-4.2 |
| 17 | `test_fr04_insufficient_scope_returns_403_problem_json` | held="write"; route="DELETE /v1/tasks/{id}"; state_mode="isolate_per_test"; expected_status="403" | HTTP 403 | validation | Q6/NP-02; AC-4.3 |
| 18 | `test_fr04_forbidden_body_identical_for_existing_and_unknown_resource` | held="write"; route="DELETE /v1/tasks/{id}"; state_mode="isolate_per_test"; expected_status="403" | same 403 body apart from correlation_id and instance | nfr_pattern | Q6/1c/NP-02 (T-02); AC-4.3 |
| 19 | `test_fr04_authorization_decided_before_resource_query` | held="read"; route="DELETE /v1/tasks/{id}"; state_mode="isolate_per_test"; expected_status="403" | HTTP 403 | negative_constraint | Q8; AC-4.4 |
| 20 | `test_fr04_every_v1_route_uses_the_same_auth_dependency` | route_prefix="/v1"; v1_route_count="7" | 7 routes, one guard | integration | Q7/FR-03; AC-4.5 |

**Sub-assertions**

| rule_id | predicate | applies_to |
|---|---|---|
| FR-04-S01 | `result_allowed == bool(int(held_rank) >= int(required_rank))` | 1, 2, 3, 4, 5, 6, 7, 8, 9 |
| FR-04-S02 | `result_status_with_required_scope == int(expected_status)` | 10, 11, 12, 13, 14, 15, 16 |
| FR-04-S03 | `result_status_with_lower_scope == 403` | 10, 13, 14, 16 |
| FR-04-S04 | `result_status_without_key == 401` | 10, 11, 12, 13, 14, 15, 16 |
| FR-04-S05 | `result_status == int(expected_status)` | 17, 18, 19 |
| FR-04-S06 | `result_problem_type == "/errors/forbidden"` | 17 |
| FR-04-S07 | `result_body_existing_without_correlation == result_body_unknown_without_correlation` | 18 |
| FR-04-S08 | `result_task_table_statements == 0` | 19 |
| FR-04-S09 | `result_guarded_count == int(v1_route_count)` | 20 |
| FR-04-S10 | `len(set(result_guard_callables)) == 1` | 20 |

### FR-05: 流量控制

**Classification**: SECURITY_CONTROL, STATE_MACHINE  
**Active Patterns**: NP-03, NP-13

| # | Test Function | Inputs | Expected | Type | Derivation |
|---|---|---|---|---|---|
| 1 | `test_fr05_rate_limit_config_defaults_burst_20_rate_5` | env_burst=""; env_rate="" | 20 and 5.0 | boundary | Q3; AC-5.1 |
| 2 | `test_fr05_token_bucket_refills_at_rate_and_caps_at_burst` | tokens="0"; elapsed_s="1.0"; rate="5.0"; burst="20"; expected_tokens="5.0" | 5.0 tokens | boundary | Q3; AC-5.1 |
| 3 | `test_fr05_token_bucket_refills_at_rate_and_caps_at_burst` | tokens="0"; elapsed_s="100.0"; rate="5.0"; burst="20"; expected_tokens="20.0" | 20.0 tokens | boundary | Q3; AC-5.1 |
| 4 | `test_fr05_token_bucket_refills_at_rate_and_caps_at_burst` | tokens="19"; elapsed_s="0.0"; rate="5.0"; burst="20"; expected_tokens="19.0" | 19.0 tokens | boundary | Q3; AC-5.1 |
| 5 | `test_fr05_over_limit_returns_429_problem_json_with_retry_after` | burst="2"; rate="0.1"; requests="3"; state_mode="isolate_per_test"; expected_status="429" | third request 429 with Retry-After | validation | Q6/NP-03; AC-5.2 |
| 6 | `test_fr05_rate_limit_recovers_after_refill` | burst="1"; rate="10.0"; wait_s="0.2"; state_mode="isolate_per_test"; expected_status="200" | HTTP 200 | state_transition | Q4; AC-5.2 |
| 7 | `test_fr05_bucket_state_shared_across_workers_via_database` | burst="3"; rate="0.001"; workers="2"; requests="4"; state_mode="isolate_per_test"; shared_state="sqlite_file" | 3 allowed in total, 1 rejected | integration | Q5; AC-5.3 |
| 8 | `test_fr05_consume_state_transition_under_concurrent_load` | burst="5"; rate="0.001"; callers="20"; state_mode="isolate_per_test"; shared_state="sqlite_file" | exactly 5 allowed | nfr_pattern | Q6/1b/NP-13 |
| 9 | `test_fr05_bucket_update_single_transaction_with_row_lock` | dialect="postgresql"; lock_clause="FOR UPDATE"; precondition="no PostgreSQL server (ADR-015): consume runs on a SQLite file; the locking select is captured at Session.execute and compiled with the SQLAlchemy postgresql dialect; transactions are counted by the after_begin events of the same unit of work"; state_mode="isolate_per_test" | locked read and update in one transaction | nfr_pattern | Q6/1c/NP-03 (T-03); AC-5.3 |
| 10 | `test_fr05_bucket_update_single_transaction_with_row_lock` | dialect="sqlite"; lock_clause="BEGIN IMMEDIATE"; state_mode="isolate_per_test" | write lock taken | nfr_pattern | Q6/1c/NP-03 (T-03); AC-5.3 |
| 11 | `test_fr05_health_endpoints_are_not_rate_limited` | route="/healthz"; burst="1"; requests="5"; state_mode="isolate_per_test"; expected_status="200" | HTTP 200 | negative_constraint | Q8; AC-5.4 |
| 12 | `test_fr05_health_endpoints_are_not_rate_limited` | route="/readyz"; burst="1"; requests="5"; state_mode="isolate_per_test"; expected_status="200" | HTTP 200 | negative_constraint | Q8; AC-5.4 |
| 13 | `test_fr05_request_within_limit_returns_200` | route="GET /v1/tasks"; burst="20"; rate="5.0"; requests="1"; state_mode="isolate_per_test"; expected_status="200" | HTTP 200 | happy_path | Q1; AC-5.2 |
| 14 | `test_fr05_token_buckets_are_independent_per_key` | burst="1"; rate="0.001"; keys="2"; requests_key_a="2"; requests_key_b="1"; state_mode="isolate_per_test"; expected_status="200" | key A gets 429 once exhausted; key B then gets 200 | validation | Q2/NP-03; AC-5.1 |

**Sub-assertions**

| rule_id | predicate | applies_to |
|---|---|---|
| FR-05-S01 | `result_burst == 20` | 1 |
| FR-05-S02 | `result_rate == 5.0` | 1 |
| FR-05-S03 | `result_tokens == float(expected_tokens)` | 2, 3, 4 |
| FR-05-S04 | `result_status == int(expected_status)` | 5, 6, 11, 12, 13, 14 |
| FR-05-S05 | `result_problem_type == "/errors/rate-limited"` | 5 |
| FR-05-S06 | `result_retry_after_s >= 1` | 5 |
| FR-05-S07 | `result_status_before_wait == 429` | 6 |
| FR-05-S08 | `result_allowed_count == int(burst)` | 7, 8 |
| FR-05-S09 | `result_rejected_count == 1` | 7 |
| FR-05-S10 | `result_rejected_count == int(callers) - int(burst)` | 8 |
| FR-05-S11 | `lock_clause in result_select_sql` | 9 |
| FR-05-S12 | `result_transaction_count == 1` | 9, 10 |
| FR-05-S13 | `lock_clause in result_begin_sql` | 10 |
| FR-05-S14 | `result_429_count == 0` | 11, 12 |
| FR-05-S15 | `result_status_key_a == 429` | 14 |

**Properties**

| property_id | invariant | applies_to | test_function | review_ref | generator_strategy |
|---|---|---|---|---|---|
| PROP-FR05-bucket-bounds | `0 <= refill(tokens_now, elapsed_s, rate_per_sec, capacity) <= capacity` | 2 | `test_fr05_refill_stays_within_bounds_property` | `02-architecture/TEST_SPEC.md` | tokens_now in [0, capacity], elapsed_s >= 0, rate_per_sec > 0, capacity >= 1 |

### FR-06: 持久化層與交易邊界

**Classification**: DATA_ENTITY, INFRASTRUCTURE  
**Active Patterns**: NP-06

| # | Test Function | Inputs | Expected | Type | Derivation |
|---|---|---|---|---|---|
| 1 | `test_fr06_business_layer_holds_no_session` | scan_root="03-development/src/taskq_api/service" | no Session in service | negative_constraint | Q8; AC-6.1 |
| 2 | `test_fr06_request_session_commits_on_success` | name="job-a"; state_mode="isolate_per_test" | row visible from a new session | happy_path | Q1; AC-6.2 |
| 3 | `test_fr06_request_session_rolls_back_on_exception` | name="job-a"; fault="raise_after_insert"; state_mode="isolate_per_test" | no row | validation | Q5; AC-6.2 |
| 4 | `test_fr06_no_string_built_sql_in_data_access` | scan_root="03-development/src" | no string-built SQL | negative_constraint | Q8; AC-6.3 |
| 5 | `test_fr06_relationship_queries_eager_load_with_constant_statement_count` | small_rows="1"; large_rows="20"; state_mode="isolate_per_test" | same statement count | nfr_pattern | Q6/NP-06; AC-6.4 |
| 6 | `test_fr06_engine_uses_configured_pool_size_and_pre_ping` | env_pool_size=""; expected_pool="5" | pool 5, pre_ping | boundary | Q3; AC-6.5 |
| 7 | `test_fr06_engine_uses_configured_pool_size_and_pre_ping` | env_pool_size="7"; expected_pool="7" | pool 7, pre_ping | boundary | Q3; AC-6.5 |
| 8 | `test_fr06_db_url_config_default_and_env_override` | env_url=""; expected_url="sqlite:///./taskq.db" | default URL | happy_path | Q1; AC-6.6 |
| 9 | `test_fr06_db_url_config_default_and_env_override` | env_url="sqlite:///./other.db"; expected_url="sqlite:///./other.db" | override URL | boundary | Q3; AC-6.6 |
| 10 | `test_fr06_single_orm_model_set_for_sqlite_and_postgresql` | first_dialect="sqlite"; second_dialect="postgresql" | one metadata compiles on both | integration | Q7/FR-07; AC-6.7 |
| 11 | `test_fr06_seed_command_inserts_sample_tasks_and_no_api_keys` | command="python -m taskq_api seed"; launch="as_stated"; state_mode="isolate_per_test"; subprocess_mode="out_of_process"; shared_state="sqlite_file" | exit 0; tasks > 0; api_keys 0 | interface_contract | Step 2.5; AC-6.8 |

**Sub-assertions**

| rule_id | predicate | applies_to |
|---|---|---|
| FR-06-S01 | `len(result_session_references) == 0` | 1 |
| FR-06-S02 | `result_files_scanned > 0` | 1, 4 |
| FR-06-S03 | `result_rows_after == 1` | 2 |
| FR-06-S04 | `result_rows_after == 0` | 3 |
| FR-06-S05 | `len(result_hits) == 0` | 4 |
| FR-06-S06 | `result_statements_small == result_statements_large` | 5 |
| FR-06-S07 | `result_pool_size == int(expected_pool)` | 6, 7 |
| FR-06-S08 | `result_pre_ping == True` | 6, 7 |
| FR-06-S09 | `result_db_url == expected_url` | 8, 9 |
| FR-06-S10 | `result_declarative_bases == 1` | 10 |
| FR-06-S11 | `result_compiled_tables_sqlite == result_compiled_tables_postgresql` | 10 |
| FR-06-S12 | `result_exit_code == 0` | 11 |
| FR-06-S13 | `result_task_rows > 0` | 11 |
| FR-06-S14 | `result_api_key_rows == 0` | 11 |

### FR-07: Schema Migration(Alembic 三步演進)

**Classification**: INFRASTRUCTURE, DATA_ENTITY  
**Active Patterns**: NP-10, NP-11

`rate_buckets` also carries `rejected_total` (SAD D-4), so the column check is a superset check.

| # | Test Function | Inputs | Expected | Type | Derivation |
|---|---|---|---|---|---|
| 1 | `test_fr07_three_revisions_each_have_working_downgrade` | revision="v1"; down_target="base"; state_mode="isolate_per_test"; db="sqlite_file" | upgrade then downgrade succeeds | state_transition | Q4; AC-7.1 |
| 2 | `test_fr07_three_revisions_each_have_working_downgrade` | revision="v2"; down_target="v1"; state_mode="isolate_per_test"; db="sqlite_file" | upgrade then downgrade succeeds | state_transition | Q4; AC-7.1 |
| 3 | `test_fr07_three_revisions_each_have_working_downgrade` | revision="v3"; down_target="v2"; state_mode="isolate_per_test"; db="sqlite_file" | upgrade then downgrade succeeds | state_transition | Q4; AC-7.1 |
| 4 | `test_fr07_v1_upgrade_creates_and_downgrade_drops_three_tables` | table_names="api_keys,rate_buckets,tasks"; state_mode="isolate_per_test"; db="sqlite_file" | created then dropped | happy_path | Q1; AC-7.2 |
| 5 | `test_fr07_v2_adds_tags_task_tags_and_unique_name_index` | new_tables="tags,task_tags"; state_mode="isolate_per_test"; db="sqlite_file" | tables and unique index | happy_path | Q1; AC-7.3 |
| 6 | `test_fr07_v2_downgrade_preserves_v1_data` | seeded_tasks="3"; state_mode="isolate_per_test"; db="sqlite_file" | 3 tasks unchanged | integration | Q6/NP-11; AC-7.3 |
| 7 | `test_fr07_v3_upgrade_moves_result_json_into_task_results` | seeded_results="2"; state_mode="isolate_per_test"; db="sqlite_file" | 2 rows moved, column removed | integration | Q6/NP-10; AC-7.4 |
| 8 | `test_fr07_v3_downgrade_restores_result_json_without_data_loss` | seeded_results="2"; state_mode="isolate_per_test"; db="sqlite_file" | 2 results restored | integration | Q6/NP-10; AC-7.4 |
| 9 | `test_fr07_upgrade_head_and_downgrade_base_leave_no_tables` | command="alembic upgrade head"; second_command="alembic downgrade base"; launch="as_stated"; state_mode="isolate_per_test"; subprocess_mode="out_of_process"; shared_state="sqlite_file" | both exit 0; no app tables | interface_contract | Step 2.5; AC-7.5 |
| 10 | `test_fr07_roundtrip_downgrade_one_upgrade_head_preserves_every_column` | seeded_tasks="3"; runs_per_task="2"; state_mode="isolate_per_test"; db="sqlite_file" | column-by-column equal | integration | Q6/NP-10; Q6/NP-11; AC-7.6 |
| 11 | `test_fr07_downgrades_use_no_destructive_drop_table_shortcut` | scan_root="migrations/versions"; forbidden_text="DROP TABLE" | no raw DROP TABLE | negative_constraint | Q8; AC-7.7 |
| 12 | `test_fr07_migrations_offline_sql_matches_expected_statements` | mode="offline"; dialect="sqlite" | offline SQL contains the DDL and copy | validation | Q2; AC-7.8 |
| 13 | `test_fr07_schema_columns_match_spec_tables` | table="tasks"; columns="command,created_at,id,name,status"; state_mode="isolate_per_test"; db="sqlite_file" | listed columns present at head | validation | Q2; AC-7.9 |
| 14 | `test_fr07_schema_columns_match_spec_tables` | table="api_keys"; columns="created_at,id,key_hash,revoked_at,scope"; state_mode="isolate_per_test"; db="sqlite_file" | listed columns present at head | validation | Q2; AC-7.9 |
| 15 | `test_fr07_schema_columns_match_spec_tables` | table="tags"; columns="id,label"; state_mode="isolate_per_test"; db="sqlite_file" | listed columns present at head | validation | Q2; AC-7.9 |
| 16 | `test_fr07_schema_columns_match_spec_tables` | table="task_tags"; columns="tag_id,task_id"; state_mode="isolate_per_test"; db="sqlite_file" | listed columns present at head | validation | Q2; AC-7.9 |
| 17 | `test_fr07_schema_columns_match_spec_tables` | table="task_results"; columns="duration_ms,exit_code,finished_at,id,stderr_tail,stdout_tail,task_id"; state_mode="isolate_per_test"; db="sqlite_file" | listed columns present at head | validation | Q2; AC-7.9 |
| 18 | `test_fr07_schema_columns_match_spec_tables` | table="rate_buckets"; columns="key_id,tokens,updated_at"; state_mode="isolate_per_test"; db="sqlite_file" | listed columns present at head | validation | Q2; AC-7.9 |
| 19 | `test_fr07_migrate_command_upgrades_database_to_head` | command="python -m taskq_api migrate"; launch="as_stated"; state_mode="isolate_per_test"; subprocess_mode="out_of_process"; shared_state="sqlite_file" | exit 0; current == head | interface_contract | Step 2.5; AC-7.10 |

**Sub-assertions**

| rule_id | predicate | applies_to |
|---|---|---|
| FR-07-S01 | `result_exit_code == 0` | 1, 2, 3, 19 |
| FR-07-S02 | `result_current_revision_is_down_target == True` | 1, 2, 3 |
| FR-07-S03 | `result_tables_after_upgrade == table_names.split(",")` | 4 |
| FR-07-S04 | `len(result_tables_after_downgrade) == 0` | 4 |
| FR-07-S05 | `all(t in result_tables for t in new_tables.split(","))` | 5 |
| FR-07-S06 | `result_name_index_unique == True` | 5 |
| FR-07-S07 | `result_tasks_after == result_tasks_before` | 6 |
| FR-07-S08 | `len(result_tasks_after) == 3` | 6 |
| FR-07-S09 | `len(result_task_result_rows) == 2` | 7 |
| FR-07-S10 | `"result_json" not in result_task_columns` | 7 |
| FR-07-S11 | `result_restored == result_original` | 8 |
| FR-07-S12 | `len(result_restored) == 2` | 8 |
| FR-07-S13 | `result_upgrade_exit_code == 0` | 9 |
| FR-07-S14 | `result_downgrade_exit_code == 0` | 9 |
| FR-07-S15 | `len(result_leftover_tables) == 0` | 9 |
| FR-07-S16 | `result_rows_after == result_rows_before` | 10 |
| FR-07-S17 | `len(result_rows_after) == 6` | 10 |
| FR-07-S18 | `forbidden_text not in result_migration_source` | 11 |
| FR-07-S19 | `result_files_scanned == 3` | 11 |
| FR-07-S20 | `"CREATE TABLE task_results" in result_sql` | 12 |
| FR-07-S21 | `"INSERT INTO task_results" in result_sql` | 12 |
| FR-07-S22 | `all(c in result_columns for c in columns.split(","))` | 13, 14, 15, 16, 17, 18 |
| FR-07-S23 | `result_primary_key != []` | 13, 14, 15, 16, 17, 18 |
| FR-07-S24 | `result_current == result_head` | 19 |

**Properties**

| property_id | invariant | applies_to | test_function | review_ref | generator_strategy |
|---|---|---|---|---|---|
| PROP-FR07-v3-roundtrip | `upgrade_v3(downgrade_v3(result_rows)) == result_rows` | 8 | `test_fr07_v3_result_data_roundtrip_property` | `02-architecture/TEST_SPEC.md` | 0..5 result rows per task, unicode tails, nullable exit_code |

### FR-08: 非同步執行器

**Classification**: STATE_MACHINE, INFRASTRUCTURE  
**Active Patterns**: NP-13, NP-15

The `sh -c` command is given to the runner directly; the create-time blacklist applies to the API, not to `run_command`.

| # | Test Function | Inputs | Expected | Type | Derivation |
|---|---|---|---|---|---|
| 1 | `test_fr08_background_runs_managed_by_taskgroup` | workers="2"; subprocess_mode="in_process" | workers live in one TaskGroup | happy_path | Q1; AC-8.1 |
| 2 | `test_fr08_shutdown_drains_in_flight_tasks` | command="sleep 1"; drain_timeout_s="10.0"; state_mode="isolate_per_test"; subprocess_mode="in_process" | task finishes before shutdown returns | integration | Q7/FR-02; AC-8.2 |
| 3 | `test_fr08_drain_timeout_marks_task_interrupted` | command="sleep 30"; drain_timeout_s="0.5"; state_mode="isolate_per_test"; subprocess_mode="in_process" | interrupted, child gone | validation | Q4; Q6/1b/NP-15; AC-8.2 |
| 4 | `test_fr08_drain_timeout_config_default_30` | env_value="" | 30.0 | boundary | Q3; AC-8.2 |
| 5 | `test_fr08_concurrency_capped_and_excess_runs_queue` | max_concurrent="2"; submitted="6"; command="sleep 0.3"; state_mode="isolate_per_test"; subprocess_mode="in_process" | peak 2, all 6 finish | nfr_pattern | Q6/1b/NP-13; AC-8.3 |
| 6 | `test_fr08_max_concurrent_config_default_8` | env_value="" | 8 | boundary | Q3; AC-8.3 |
| 7 | `test_fr08_timeout_kills_and_reaps_subprocess_leaving_no_orphan` | command="sh -c 'sleep 30 & wait'"; timeout_s="0.5"; state_mode="isolate_per_test"; subprocess_mode="in_process" | parent and child gone | nfr_pattern | Q6/1c/NP-03 (T-07); Q6/1b/NP-15; AC-8.4 |
| 8 | `test_fr08_cancelled_error_propagates_from_runner` | command="sleep 30"; cancel_after_s="0.2"; state_mode="isolate_per_test"; subprocess_mode="in_process" | CancelledError raised to caller | negative_constraint | Q8; AC-8.5 |
| 9 | `test_fr08_shutdown_marks_queued_runs_interrupted` | max_concurrent="1"; submitted="3"; command="sleep 30"; drain_timeout_s="0.5"; state_mode="isolate_per_test"; subprocess_mode="in_process" | running and queued runs all interrupted | state_transition | Q4; AC-8.2; SAD 3.5 |

**Sub-assertions**

| rule_id | predicate | applies_to |
|---|---|---|
| FR-08-S01 | `result_taskgroup_count == 1` | 1 |
| FR-08-S02 | `result_worker_tasks == int(workers)` | 1 |
| FR-08-S03 | `result_task_status == "done"` | 2 |
| FR-08-S04 | `result_task_status == "interrupted"` | 3 |
| FR-08-S05 | `result_child_alive == False` | 3, 8 |
| FR-08-S06 | `result_drain_timeout == 30.0` | 4 |
| FR-08-S07 | `result_peak_running == int(max_concurrent)` | 5 |
| FR-08-S08 | `result_done_count == int(submitted)` | 5 |
| FR-08-S09 | `result_max_concurrent == 8` | 6 |
| FR-08-S10 | `result_alive_pids == []` | 7 |
| FR-08-S11 | `result_returncode != None` | 7 |
| FR-08-S12 | `result_raised == "CancelledError"` | 8 |
| FR-08-S13 | `result_interrupted_count == int(submitted)` | 9 |

### FR-09: 健康檢查與可觀測性

**Classification**: API_ENDPOINT, INFRASTRUCTURE  
**Active Patterns**: NP-02, NP-07, NP-09, NP-11

| # | Test Function | Inputs | Expected | Type | Derivation |
|---|---|---|---|---|---|
| 1 | `test_fr09_healthz_returns_200_status_ok` | route="/healthz"; state_mode="isolate_per_test"; expected_status="200" | HTTP 200 | happy_path | Q1; AC-9.1 |
| 2 | `test_fr09_readyz_returns_200_when_db_up_and_at_head` | db_state="up"; revision="head"; state_mode="isolate_per_test"; expected_status="200" | HTTP 200 | happy_path | Q1; AC-9.2 |
| 3 | `test_fr09_readyz_returns_503_naming_db_unavailable` | db_state="down"; failed_check="database"; state_mode="isolate_per_test"; expected_status="503" | HTTP 503 | fault_injection | Q5; Q6/NP-07; AC-9.3 |
| 4 | `test_fr09_readyz_returns_503_naming_migration_behind_head` | revision="head-1"; failed_check="migration"; state_mode="isolate_per_test"; expected_status="503" | HTTP 503 | fault_injection | Q5; Q6/NP-11; AC-9.4 |
| 5 | `test_fr09_metrics_reports_task_counts_latency_p50_p95_p99_and_rejections` | scope="admin"; seeded_done="3"; seeded_failed="1"; rejections="2"; seeded_durations="60x10,36x100,4x1000"; expected_p50="10"; expected_p95="100"; expected_p99="1000"; precondition="100 task_results rows with those duration_ms values (count x ms) attached to the seeded tasks; quantiles reported in ms"; state_mode="isolate_per_test"; expected_status="200" | 200; counts, known quantiles, rejection total | happy_path | Q1; AC-9.5 |
| 6 | `test_fr09_metrics_requires_admin_scope` | scope="write"; route="/v1/metrics"; state_mode="isolate_per_test"; expected_status="403" | HTTP 403 | nfr_pattern | Q6/NP-02; AC-9.5 |
| 7 | `test_fr09_uvicorn_starts_app_on_configured_host_and_port` | command="make run"; host="127.0.0.1"; port="18765"; state_mode="isolate_per_test"; subprocess_mode="out_of_process"; shared_state="sqlite_file" | healthz 200 on the configured port | integration | Q7/FR-03; AC-9.6 |
| 8 | `test_fr09_uvicorn_as_stated_command_serves_healthz` | command="uvicorn taskq_api.app:app"; launch="as_stated"; state_mode="isolate_per_test"; subprocess_mode="out_of_process"; shared_state="sqlite_file" | healthz 200 from the spawned process (alive, bind logged) | interface_contract | Step 2.5; AC-9.6 |
| 9 | `test_fr09_host_port_config_defaults` | env_host=""; env_port="" | 127.0.0.1:8000 | boundary | Q3; AC-9.6 |
| 10 | `test_fr09_log_level_and_format_accept_listed_values_with_defaults` | env_level=""; env_format=""; expected_level="INFO"; expected_format="json" | INFO/json | boundary | Q3; Q6/NP-09; AC-9.7 |
| 11 | `test_fr09_log_level_and_format_accept_listed_values_with_defaults` | env_level="DEBUG"; env_format="text"; expected_level="DEBUG"; expected_format="text" | DEBUG/text | boundary | Q3; Q6/NP-09; AC-9.7 |
| 12 | `test_fr09_log_level_and_format_accept_listed_values_with_defaults` | env_level="WARNING"; env_format="json"; expected_level="WARNING"; expected_format="json" | WARNING/json | boundary | Q3; Q6/NP-09; AC-9.7 |
| 13 | `test_fr09_log_level_and_format_accept_listed_values_with_defaults` | env_level="ERROR"; env_format="json"; expected_level="ERROR"; expected_format="json" | ERROR/json | boundary | Q3; Q6/NP-09; AC-9.7 |
| 14 | `test_fr09_log_level_and_format_accept_listed_values_with_defaults` | env_level="INFO"; env_format="text"; expected_level="INFO"; expected_format="text" | INFO/text | boundary | Q3; Q6/NP-09; AC-9.7 |
| 15 | `test_fr09_healthcheck_command_reports_service_health` | command="python -m taskq_api healthcheck"; launch="as_stated"; service_state="up"; state_mode="isolate_per_test"; subprocess_mode="out_of_process"; shared_state="sqlite_file" | exit 0 | interface_contract | Step 2.5; AC-9.8 |
| 16 | `test_fr09_healthcheck_command_reports_service_health` | command="python -m taskq_api healthcheck"; launch="as_stated"; service_state="down"; state_mode="isolate_per_test"; subprocess_mode="out_of_process"; shared_state="sqlite_file" | non-zero exit | validation | Q2; AC-9.8 |

**Sub-assertions**

| rule_id | predicate | applies_to |
|---|---|---|
| FR-09-S01 | `result_status == int(expected_status)` | 1, 2, 3, 4, 5, 6 |
| FR-09-S02 | `result_health_status == "ok"` | 1 |
| FR-09-S03 | `len(result_failed_checks) == 0` | 2 |
| FR-09-S04 | `failed_check in result_detail` | 3, 4 |
| FR-09-S05 | `result_count_done == 3` | 5 |
| FR-09-S06 | `result_count_failed == 1` | 5 |
| FR-09-S07 | `result_p50 <= result_p95` | 5 |
| FR-09-S08 | `result_p95 <= result_p99` | 5 |
| FR-09-S09 | `result_rejections == int(rejections)` | 5 |
| FR-09-S10 | `result_problem_type == "/errors/forbidden"` | 6 |
| FR-09-S11 | `result_status == 200` | 7, 8 |
| FR-09-S12 | `result_bound_port == int(port)` | 7 |
| FR-09-S13 | `result_import_error == False` | 8 |
| FR-09-S14 | `result_host == "127.0.0.1"` | 9 |
| FR-09-S15 | `result_port == 8000` | 9 |
| FR-09-S16 | `result_level == expected_level` | 10, 11, 12, 13, 14 |
| FR-09-S17 | `result_format == expected_format` | 10, 11, 12, 13, 14 |
| FR-09-S18 | `result_exit_code == 0` | 15 |
| FR-09-S19 | `result_exit_code != 0` | 16 |
| FR-09-S20 | `result_server_alive == True` | 8 |
| FR-09-S21 | `"http://127.0.0.1:8000" in result_server_output` | 8 |
| FR-09-S22 | `result_p50 == float(expected_p50)` | 5 |
| FR-09-S23 | `result_p95 == float(expected_p95)` | 5 |
| FR-09-S24 | `result_p99 == float(expected_p99)` | 5 |

### FR-10: 錯誤契約(RFC 7807)

**Classification**: API_ENDPOINT, SECURITY_CONTROL  
**Active Patterns**: NP-08, NP-09, NP-14

| # | Test Function | Inputs | Expected | Type | Derivation |
|---|---|---|---|---|---|
| 1 | `test_fr10_all_non_2xx_responses_are_problem_json` | trigger="422"; state_mode="isolate_per_test"; expected_status="422" | HTTP 422 | validation | Q2; AC-10.1 |
| 2 | `test_fr10_all_non_2xx_responses_are_problem_json` | trigger="401"; state_mode="isolate_per_test"; expected_status="401" | HTTP 401 | validation | Q2; AC-10.1 |
| 3 | `test_fr10_all_non_2xx_responses_are_problem_json` | trigger="403"; state_mode="isolate_per_test"; expected_status="403" | HTTP 403 | validation | Q2; AC-10.1 |
| 4 | `test_fr10_all_non_2xx_responses_are_problem_json` | trigger="404"; state_mode="isolate_per_test"; expected_status="404" | HTTP 404 | validation | Q2; AC-10.1 |
| 5 | `test_fr10_all_non_2xx_responses_are_problem_json` | trigger="409"; state_mode="isolate_per_test"; expected_status="409" | HTTP 409 | validation | Q2; AC-10.1 |
| 6 | `test_fr10_all_non_2xx_responses_are_problem_json` | trigger="429"; state_mode="isolate_per_test"; expected_status="429" | HTTP 429 | validation | Q2; AC-10.1 |
| 7 | `test_fr10_all_non_2xx_responses_are_problem_json` | trigger="503"; state_mode="isolate_per_test"; expected_status="503" | HTTP 503 | validation | Q2; AC-10.1 |
| 8 | `test_fr10_all_non_2xx_responses_are_problem_json` | trigger="500"; state_mode="isolate_per_test"; expected_status="500" | HTTP 500 | validation | Q2; AC-10.1 |
| 9 | `test_fr10_problem_body_has_all_required_fields` | fields="correlation_id,detail,instance,status,title,type"; state_mode="isolate_per_test"; expected_status="404" | HTTP 404 | happy_path | Q1; AC-10.2 |
| 10 | `test_fr10_internal_error_detail_leaks_no_sql_trace_path_or_schema` | injected_message="SELECT * FROM tasks /srv/app/x.py Traceback"; state_mode="isolate_per_test"; expected_status="500" | HTTP 500 | nfr_pattern | Q6/1c/NP-08; Q6/1c/NP-14 (T-10); AC-10.3 |
| 11 | `test_fr10_correlation_id_matches_header_body_and_log` | log_format="json"; state_mode="isolate_per_test"; expected_status="404" | HTTP 404 | nfr_pattern | Q6/NP-09; AC-10.4 |
| 12 | `test_fr10_status_to_type_uri_mapping_matches_table` | expected_type_uri="/errors/validation"; state_mode="isolate_per_test"; expected_status="422" | HTTP 422 | validation | Q2; AC-10.5 |
| 13 | `test_fr10_status_to_type_uri_mapping_matches_table` | expected_type_uri="/errors/unauthenticated"; state_mode="isolate_per_test"; expected_status="401" | HTTP 401 | validation | Q2; AC-10.5 |
| 14 | `test_fr10_status_to_type_uri_mapping_matches_table` | expected_type_uri="/errors/forbidden"; state_mode="isolate_per_test"; expected_status="403" | HTTP 403 | validation | Q2; AC-10.5 |
| 15 | `test_fr10_status_to_type_uri_mapping_matches_table` | expected_type_uri="/errors/not-found"; state_mode="isolate_per_test"; expected_status="404" | HTTP 404 | validation | Q2; AC-10.5 |
| 16 | `test_fr10_status_to_type_uri_mapping_matches_table` | expected_type_uri="/errors/conflict"; state_mode="isolate_per_test"; expected_status="409" | HTTP 409 | validation | Q2; AC-10.5 |
| 17 | `test_fr10_status_to_type_uri_mapping_matches_table` | expected_type_uri="/errors/rate-limited"; state_mode="isolate_per_test"; expected_status="429" | HTTP 429 | validation | Q2; AC-10.5 |
| 18 | `test_fr10_status_to_type_uri_mapping_matches_table` | expected_type_uri="/errors/not-ready"; state_mode="isolate_per_test"; expected_status="503" | HTTP 503 | validation | Q2; AC-10.5 |
| 19 | `test_fr10_status_to_type_uri_mapping_matches_table` | expected_type_uri="/errors/internal"; state_mode="isolate_per_test"; expected_status="500" | HTTP 500 | validation | Q2; AC-10.5 |
| 20 | `test_fr10_cancelled_error_is_not_converted_to_500` | raised="CancelledError" | propagates | negative_constraint | Q8; AC-10.6 |
| 21 | `test_fr10_all_non_2xx_responses_are_problem_json` | trigger="unknown_route"; route="GET /v1/does-not-exist"; state_mode="isolate_per_test"; expected_status="404" | framework 404 as problem+json | validation | Q2; AC-10.1; SAD 2.3 |
| 22 | `test_fr10_all_non_2xx_responses_are_problem_json` | trigger="405"; route="PUT /v1/tasks"; state_mode="isolate_per_test"; expected_status="405" | framework 405 as problem+json | validation | Q2; AC-10.1; SAD 2.3 |

**Sub-assertions**

| rule_id | predicate | applies_to |
|---|---|---|
| FR-10-S01 | `result_status == int(expected_status)` | 1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12, 13, 14, 15, 16, 17, 18, 19, 21, 22 |
| FR-10-S02 | `result_content_type == "application/problem+json"` | 1, 2, 3, 4, 5, 6, 7, 8, 21, 22 |
| FR-10-S03 | `all(f in result_body_keys for f in fields.split(","))` | 9 |
| FR-10-S04 | `"SELECT" not in result_body_text` | 10 |
| FR-10-S05 | `"Traceback" not in result_body_text` | 10 |
| FR-10-S06 | `".py" not in result_body_text` | 10 |
| FR-10-S07 | `"tasks" not in result_detail` | 10 |
| FR-10-S08 | `result_header_correlation_id == result_body_correlation_id` | 11 |
| FR-10-S09 | `result_header_correlation_id in result_log_text` | 11 |
| FR-10-S10 | `result_problem_type == expected_type_uri` | 12, 13, 14, 15, 16, 17, 18, 19 |
| FR-10-S11 | `result_retry_after != None` | 17 |
| FR-10-S12 | `result_raised == raised` | 20 |
| FR-10-S13 | `result_500_count == 0` | 20 |
| FR-10-S14 | `result_problem_type == "/errors/not-found"` | 21 |

## Cross-Cutting Test Cases

Integration-level NFRs, verified by this catalog.

### NFR-01: 效能與查詢效率

**Active Patterns**: NP-06

| # | Test Function | Inputs | Expected | Type | Derivation |
|---|---|---|---|---|---|
| 1 | `test_nfr01_get_task_p95_under_30ms_with_10000_rows` | rows="10000"; p95_budget_ms="30"; rounds="200"; rate_burst="1000000"; state_mode="isolate_per_test"; db="sqlite_file" | p95 < 30 ms | nfr_pattern | Q6/NP-06; AC-N1.1 |
| 2 | `test_nfr01_list_tasks_limit_50_p95_under_80ms_with_10000_rows` | rows="10000"; limit="50"; p95_budget_ms="80"; rounds="100"; rate_burst="1000000"; state_mode="isolate_per_test"; db="sqlite_file" | p95 < 80 ms | nfr_pattern | Q6/NP-06; AC-N1.2 |
| 3 | `test_nfr01_list_sql_statement_count_constant_across_row_counts` | small_rows="1"; large_rows="50"; limit="50"; state_mode="isolate_per_test"; db="sqlite_file" | same count | nfr_pattern | Q6/NP-06; AC-N1.3 |

**Sub-assertions**

| rule_id | predicate | applies_to |
|---|---|---|
| NFR-01-S01 | `result_p95_ms < float(p95_budget_ms)` | 1, 2 |
| NFR-01-S02 | `result_status == 200` | 1, 2 |
| NFR-01-S03 | `len(result_items) == 50` | 2 |
| NFR-01-S04 | `result_statements_small == result_statements_large` | 3 |

### NFR-02: HTTP 與資料層安全

**Active Patterns**: NP-02, NP-08, NP-14

| # | Test Function | Inputs | Expected | Type | Derivation |
|---|---|---|---|---|---|
| 1 | `test_nfr02_forbidden_response_does_not_reveal_resource_existence` | held="write"; method="DELETE"; state_mode="isolate_per_test" | identical 403 | nfr_pattern | Q6/NP-02; AC-N2.4 |
| 2 | `test_nfr02_error_bodies_contain_no_trace_sql_or_path` | statuses="401,403,404,409,422,429,500,503"; leak_count="0"; state_mode="isolate_per_test" | no leaks | nfr_pattern | Q6/NP-08; AC-N2.5 |
| 3 | `test_nfr02_cors_rejects_all_origins_by_default` | cors_origins=""; origin="https://evil.example"; state_mode="isolate_per_test" | no allow-origin header; preflight 403 problem+json /errors/forbidden | nfr_pattern | Q6/1c/NP-08; Q6/1c/NP-14 (T-04); AC-N2.6 |
| 4 | `test_nfr02_cors_allows_only_listed_origins` | cors_origins="https://ok.example"; origin="https://ok.example"; expected_allow="https://ok.example"; state_mode="isolate_per_test" | allowed | validation | Q2; AC-N2.6 |
| 5 | `test_nfr02_cors_allows_only_listed_origins` | cors_origins="https://ok.example"; origin="https://evil.example"; expected_allow=""; state_mode="isolate_per_test" | not allowed | validation | Q2; AC-N2.6 |

**Sub-assertions**

| rule_id | predicate | applies_to |
|---|---|---|
| NFR-02-S01 | `result_status_existing == 403` | 1 |
| NFR-02-S02 | `result_status_unknown == 403` | 1 |
| NFR-02-S03 | `result_detail_existing == result_detail_unknown` | 1 |
| NFR-02-S04 | `result_leak_count == int(leak_count)` | 2 |
| NFR-02-S05 | `len(result_bodies) == 8` | 2 |
| NFR-02-S06 | `result_allow_origin == None` | 3, 5 |
| NFR-02-S07 | `result_preflight_status == 403` | 3 |
| NFR-02-S08 | `result_allow_origin == expected_allow` | 4 |
| NFR-02-S09 | `result_preflight_content_type == "application/problem+json"` | 3 |
| NFR-02-S10 | `result_preflight_problem_type == "/errors/forbidden"` | 3 |

### NFR-03: 錯誤處理、交易與非同步正確性

**Active Patterns**: NP-07, NP-15

| # | Test Function | Inputs | Expected | Type | Derivation |
|---|---|---|---|---|---|
| 1 | `test_nfr03_transaction_commits_or_rolls_back_per_request` | fault=""; expected_rows="1"; state_mode="isolate_per_test" | committed | nfr_pattern | Q1; AC-N3.1 |
| 2 | `test_nfr03_transaction_commits_or_rolls_back_per_request` | fault="raise_after_insert"; expected_rows="0"; state_mode="isolate_per_test" | rolled back | fault_injection | Q5; AC-N3.1 |
| 3 | `test_nfr03_db_connection_failure_returns_503_without_endless_retry` | route="GET /readyz"; db_state="down"; max_attempts="1"; state_mode="isolate_per_test" | 503 after one attempt | nfr_pattern | Q6/NP-07; AC-N3.4 |
| 4 | `test_nfr03_task_timeout_leaves_no_orphan_process` | command="sleep 30"; timeout_s="0.5"; state_mode="isolate_per_test"; subprocess_mode="in_process" | no live child | nfr_pattern | Q6/NP-15; AC-N3.5 |
| 5 | `test_nfr03_failed_migration_rolls_back_to_previous_revision` | from_revision="v2"; bad_result_json="not-json"; state_mode="isolate_per_test"; db="sqlite_file" | stays at v2 | fault_injection | Q5; AC-N3.6 |

**Sub-assertions**

| rule_id | predicate | applies_to |
|---|---|---|
| NFR-03-S01 | `result_rows == int(expected_rows)` | 1, 2 |
| NFR-03-S02 | `result_status == 503` | 3 |
| NFR-03-S03 | `result_connect_attempts == int(max_attempts)` | 3 |
| NFR-03-S04 | `result_alive_pids == []` | 4 |
| NFR-03-S05 | `result_exit_code != 0` | 5 |
| NFR-03-S06 | `result_current_revision == result_v2_revision` | 5 |
| NFR-03-S07 | `"task_results" not in result_tables` | 5 |

### NFR-04: 敏感資料遮蔽

**Active Patterns**: NP-08, NP-14

| # | Test Function | Inputs | Expected | Type | Derivation |
|---|---|---|---|---|---|
| 1 | `test_nfr04_secrets_redacted_in_stored_tails_logs_and_error_bodies` | secret="sk-abcdefgh12345678"; command="echo sk-abcdefgh12345678"; stream="stdout"; state_mode="isolate_per_test"; subprocess_mode="in_process" | [REDACTED] in stdout tail | nfr_pattern | Q6/1c/NP-08; Q6/1c/NP-14 (T-11); AC-N4.1 |
| 2 | `test_nfr04_secrets_redacted_in_stored_tails_logs_and_error_bodies` | secret="sk-abcdefgh12345678"; command="ls sk-abcdefgh12345678"; stream="stderr"; state_mode="isolate_per_test"; subprocess_mode="in_process" | [REDACTED] in stderr tail | nfr_pattern | Q6/1c/NP-08; Q6/1c/NP-14 (T-11); AC-N4.1 |
| 3 | `test_nfr04_secrets_redacted_in_stored_tails_logs_and_error_bodies` | secret="sk-abcdefgh12345678"; command="echo sk-abcdefgh12345678; true"; route="POST /v1/tasks"; scope="write"; state_mode="isolate_per_test"; subprocess_mode="in_process"; expected_status="422" | 422 problem+json; secret absent from the error body and logs | nfr_pattern | Q6/1c/NP-08; Q6/1c/NP-14 (T-11); AC-N4.1; AC-1.5 |
| 4 | `test_nfr04_db_url_absent_from_logs_errors_and_metrics` | db_url="postgresql+pg8000://taskq:s3cretpw@127.0.0.1:1/taskq"; db_password="s3cretpw"; db_state="unreachable"; route="GET /readyz"; state_mode="isolate_per_test"; expected_status="503" | password absent from logs and 503 body | negative_constraint | Q8; AC-N4.2 |
| 5 | `test_nfr04_db_url_absent_from_logs_errors_and_metrics` | db_url="postgresql+pg8000://taskq:s3cretpw@127.0.0.1:1/taskq"; db_password="s3cretpw"; db_state="up"; precondition="configured URL is db_url while the engine behind the unit of work is bound to a SQLite file, so admin authentication and metrics succeed"; state_mode="isolate_per_test"; expected_status="200" | 200 metrics without the password | negative_constraint | Q8; AC-N4.2 |
| 6 | `test_nfr04_configured_logger_emits_redacted_for_secret` | secret="sk-abcdefgh12345678"; precondition="configure_logging(settings) applied; a record holding secret is logged on a taskq_api logger; the output is read from the configured handler, not from caplog"; state_mode="isolate_per_test" | [REDACTED] in the emitted log line, secret absent | nfr_pattern | Q6/1c/NP-08; Q6/1c/NP-14 (T-11); AC-N4.1 |
| 7 | `test_nfr04_error_body_replaces_secret_detail_with_redacted` | secret="sk-abcdefgh12345678"; precondition="a test-only route raises an AppError subclass whose detail holds secret, handled by the api.problem handlers"; state_mode="isolate_per_test"; subprocess_mode="in_process" | [REDACTED] in the problem+json body, secret absent | nfr_pattern | Q6/1c/NP-08; Q6/1c/NP-14 (T-11); AC-N4.1 |

**Sub-assertions**

| rule_id | predicate | applies_to |
|---|---|---|
| NFR-04-S01 | `secret not in result_stdout_tail` | 1 |
| NFR-04-S02 | `secret not in result_log_text` | 1, 2, 3 |
| NFR-04-S03 | `secret not in result_error_body` | 3 |
| NFR-04-S04 | `"[REDACTED]" in result_stdout_tail` | 1 |
| NFR-04-S05 | `db_password not in result_log_text` | 4, 5 |
| NFR-04-S06 | `db_password not in result_error_body` | 4 |
| NFR-04-S07 | `db_password not in result_metrics_text` | 5 |
| NFR-04-S08 | `secret not in result_stderr_tail` | 2 |
| NFR-04-S09 | `"[REDACTED]" in result_stderr_tail` | 2 |
| NFR-04-S10 | `result_status == int(expected_status)` | 3, 4, 5 |
| NFR-04-S11 | `secret not in result_emitted_log_line` | 6 |
| NFR-04-S12 | `"[REDACTED]" in result_emitted_log_line` | 6 |
| NFR-04-S13 | `secret not in result_problem_body` | 7 |
| NFR-04-S14 | `"[REDACTED]" in result_problem_body` | 7 |

**Properties**

| property_id | invariant | applies_to | test_function | review_ref | generator_strategy |
|---|---|---|---|---|---|
| PROP-NFR04-redaction-idempotent | `redact(redact(raw_text)) == redact(raw_text)` | 1 | `test_nfr04_redaction_idempotent_property` | `02-architecture/TEST_SPEC.md` | multi-line text mixed with the four secret patterns |

### NFR-05: 文件覆蓋

**Active Patterns**: none

| # | Test Function | Inputs | Expected | Type | Derivation |
|---|---|---|---|---|---|
| 1 | `test_nfr05_openapi_every_endpoint_has_summary_and_description` | route="/openapi.json"; missing="0" | no operation lacks either | nfr_pattern | Q1; AC-N5.2 |

**Sub-assertions**

| rule_id | predicate | applies_to |
|---|---|---|
| NFR-05-S01 | `len(result_missing) == int(missing)` | 1 |
| NFR-05-S02 | `result_operation_count >= 9` | 1 |

## Property Review Dispositions

Each invariant calls a production function, so the self-consistency engine marks it `needs_review`. The dispositions below were recorded by the Architect who declared them; they have not been independently reviewed and Agent B must confirm or change each. `hypothesis` is needed to execute these tests and is to be declared in `requirements-dev.txt`.

- PROP-FR01-cursor-roundtrip: accepted — the SAD 3.2 cursor is an opaque encoding of (created_at, id); any loss skips or repeats rows
- PROP-FR05-bucket-bounds: accepted — AC-5.1 fixes capacity as the ceiling and a bucket cannot hold a negative count
- PROP-FR07-v3-roundtrip: accepted — AC-7.6 requires every column to survive downgrade and upgrade
- PROP-NFR04-redaction-idempotent: accepted — the same text passes redaction on more than one output path

## Deferred to Downstream Phases

Unit and static NFR tests (TEST_INVENTORY `layer`), implemented in P3.

| # | NFR | Test Function | Layer | Inputs | Title |
|---|---|---|---|---|---|
| 1 | NFR-01 | `test_nfr01_latency_tests_measure_with_pytest_benchmark` | static | latency_tests="2"; unbenchmarked="0" | AC-N1.4 latency tests use pytest-benchmark |
| 2 | NFR-02 | `test_nfr02_no_shell_eval_exec` | static | violations="0" | AC-N2.1 no shell=True, no builtin eval/exec calls |
| 3 | NFR-02 | `test_nfr02_no_sql_built_by_fstring_percent_or_plus` | static | violations="0" | AC-N2.2 no SQL built by f-string, % or + (T-08) |
| 4 | NFR-02 | `test_nfr02_api_key_hashed_and_compared_in_constant_time` | unit | hash_length="64" | AC-N2.3 SHA-256 and compare_digest |
| 5 | NFR-02 | `test_nfr02_bandit_reports_no_high_or_medium` | static | high="0"; medium="0" | AC-N2.7 bandit clean |
| 6 | NFR-03 | `test_nfr03_no_bare_except_or_except_exception_pass` | static | violations="0" | AC-N3.2 no swallowing handlers |
| 7 | NFR-03 | `test_nfr03_cancelled_error_is_always_reraised` | unit | swallowed="0" | AC-N3.3 CancelledError re-raised |
| 8 | NFR-04 | `test_nfr04_redacts_whole_line_for_each_secret_pattern` | unit | patterns="4"; surviving_secret_lines="0" | AC-N4.1 sk-, token=, Bearer, postgres URL |
| 9 | NFR-05 | `test_nfr05_public_symbols_have_docstrings_with_requirement_refs` | static | coverage_pct="100"; missing="0" | AC-N5.1 docstrings with FR/NFR reference |
| 10 | NFR-06 | `test_nfr06_importlinter_declares_layers_and_independence_contracts` | static | layers="4"; independence_modules="2" | AC-N6.1 api > service > repository > models |
| 11 | NFR-06 | `test_nfr06_importlinter_forbids_sqlalchemy_outside_repository` | static | forbidden_contracts="1" | AC-N6.2 forbidden contract |
| 12 | NFR-06 | `test_nfr06_lint_imports_exits_zero` | static | exit_code="0" | AC-N6.3 lint-imports passes |
| 13 | NFR-06 | `test_nfr06_lint_imports_rejects_sqlalchemy_import_in_service_or_api` | static | planted_imports="2"; min_exit_code="1" | AC-N6.3 planted import is rejected |
| 14 | NFR-06 | `test_nfr06_importlinter_has_no_wildcard_ignore_or_downgraded_contract` | static | wildcard_ignores="0" | AC-N6.4 no suppression |
| 15 | NFR-06 | `test_nfr06_crg_cohesion_healthy_left_at_default` | static | overrides="0" | AC-N6.5 threshold untouched |
| 16 | NFR-07 | `test_nfr07_requirements_pinned_and_lock_covers_transitive` | static | unpinned="0"; missing_from_lock="0" | AC-N7.1 == pins and full lock |
| 17 | NFR-07 | `test_nfr07_every_dependency_license_is_in_allowlist` | static | disallowed="0" | AC-N7.2 allow-list |
| 18 | NFR-07 | `test_nfr07_runtime_dependency_licenses` | static | disallowed="0" | AC-N7.3 runtime tree, pip-licenses (SRS NFR-99 b) |
| 19 | NFR-07 | `test_nfr07_sbom_lists_name_version_license_and_relation` | static | required_fields="4"; incomplete_entries="0" | AC-N7.4 08-config/SBOM.json |
| 20 | NFR-07 | `test_nfr07_requirements_dev_declares_required_tools` | static | required_tools="5"; missing="0" | AC-N7.5 dev requirements |
| 21 | NFR-08 | `test_nfr08_harness_config_enables_mutation_testing` | static | enabled_flags="1" | AC-N8.1 features.mutation_testing true |
| 22 | NFR-08 | `test_nfr08_mutation_scope_limited_to_service_and_repository_with_reason` | static | scoped_layers="2" | AC-N8.3 scope and reason recorded |
| 23 | NFR-09 | `test_nfr09_no_skip_skipif_xfail_in_test_sources` | static | skip_markers="0" | AC-N9.1 no skip/skipif/xfail |
| 24 | NFR-09 | `test_nfr09_every_test_function_has_an_assert` | static | zero_assert="0" | AC-N9.3 every test asserts |
| 25 | NFR-09 | `test_nfr09_no_test_exclusion_via_ignore_deselect_or_testpaths` | static | exclusions="0" | AC-N9.4 no exclusion |
| 26 | NFR-09 | `test_nfr09_migration_tests_use_sqlite_file_not_in_memory` | static | in_memory_uses="0" | AC-N9.5 real SQLite file |
| 27 | NFR-09 | `test_nfr09_high_risk_modules_each_have_dedicated_tests` | static | high_risk_modules="4"; untested="0" | AC-N9.7 per-module tests |
| 28 | NFR-10 | `test_nfr10_integration_tests_drive_app_via_asgitransport` | static | direct_handler_calls="0" | AC-N10.2 httpx ASGITransport |
| 29 | NFR-10 | `test_nfr10_integration_suite_covers_required_scenarios` | static | error_codes="7"; missing_scenarios="0" | AC-N10.3 required scenarios |
| 30 | NFR-11 | `test_nfr11_project_maintainability_index_at_least_80` | static | mi_floor="80" | AC-N11.1 project MI, LLOC-weighted |
| 31 | NFR-11 | `test_nfr11_function_cyclomatic_complexity_at_most_10` | static | cc_max="10" | AC-N11.2 CC per function |
| 32 | NFR-11 | `test_nfr11_file_line_and_directory_file_limits` | static | max_file_lines="400"; max_dir_files="15" | AC-N11.3 size limits |
| 33 | NFR-11 | `test_nfr11_api_handlers_at_most_40_lines` | static | max_handler_lines="40" | AC-N11.4 handler length |
| 34 | NFR-12 | `test_nfr12_makefile_verify_system_chains_required_steps` | static | required_steps="4"; ignored_failures="0" | AC-N12.1 verify-system chain |
| 35 | NFR-12 | `test_nfr12_env_example_declares_twelve_commented_taskq_variables` | static | taskq_variables="12"; uncommented="0" | AC-N12.3 .env.example |

Criteria that are runs of the whole suite or of the verification target:

Deferred: AC-N8.2 — harness mutation_testing dimension (`mutmut run`, score >= 70), not a TEST_SPEC case.
Deferred: AC-N9.2 — harness suite run zero-skip check (phase_truth_verifier), not a TEST_SPEC case.
Deferred: AC-N9.6 — harness-rendered TRACEABILITY_MATRIX.md from live test results, not a TEST_SPEC case.
Deferred: AC-N10.1 — harness integration_coverage dimension (pytest-cov on the integration suite, >= 80%), not a TEST_SPEC case.
Deferred: AC-N10.4 — harness test_coverage dimension (pytest-cov over the whole suite, 100%), not a TEST_SPEC case.
Deferred: AC-N12.2 — harness execute_verification_target dimension (`make verify-system`), not a TEST_SPEC case.

## Deployment Smoke and Wiring

| # | Test Function | Inputs | Type | Derivation |
|---|---|---|---|---|
| 1 | `test_app_starts_and_health_endpoint_returns_200` | route="/healthz"; expected_status="200" | smoke | Q1 deployment |
| 2 | `test_e2e_api_to_database_and_runner_wired` | command="echo wired"; subprocess_mode="in_process"; state_mode="isolate_per_test" | integration | Q7 POST, run, list runs through the app entrypoint to the database and runner |

## Summary

| Metric | Count |
|---|---|
| FRs covered | 10 |
| Case rows (FR sections) | 177 |
| Case rows (NFR integration sections) | 19 |
| Rows in the downstream table (unit/static NFR) | 35 |
| Smoke and wiring rows | 2 |
| Distinct test function names (excluding property tests) | 163 |
| Property tests | 4 |
| By type: happy_path (FR, NFR integration and smoke rows) | 20 |
| By type: validation (FR, NFR integration and smoke rows) | 46 |
| By type: boundary (FR, NFR integration and smoke rows) | 36 |
| By type: state_transition (FR, NFR integration and smoke rows) | 15 |
| By type: fault_injection (FR, NFR integration and smoke rows) | 5 |
| By type: nfr_pattern (FR, NFR integration and smoke rows) | 45 |
| By type: integration (FR, NFR integration and smoke rows) | 11 |
| By type: negative_constraint (FR, NFR integration and smoke rows) | 13 |
| By type: interface_contract (FR, NFR integration and smoke rows) | 6 |
| By type: smoke (FR, NFR integration and smoke rows) | 1 |
| Active NFR patterns applied | NP-01, NP-02, NP-03, NP-04, NP-06, NP-07, NP-08, NP-09, NP-10, NP-11, NP-12, NP-13, NP-14, NP-15 |
