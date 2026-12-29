"""[FR-04] Failing tests for scope authorization (TEST_SPEC.md, FR-04 cases 1-20).

HTTP cases run in-process with the lifespan entered (helpers shared with test_fr01 and
test_fr03). Nothing is mocked: the keys are real rows, one per scope, in a function-scoped
SQLite file. Only case 20 replaces the guard, to show that no other code authorizes.

Names the SAD leaves open, fixed here for the GREEN step:
# GREEN TODO: taskq_api.service.auth must have scope_allows(held: Scope, required: Scope)
#   -> bool, the hierarchy read < write < admin; the guard must use it.
# GREEN TODO: a key without the scope gives 403 with problem type /errors/forbidden, raised
#   by taskq_api.api.deps.guard before any statement on tasks or task_results.
# GREEN TODO: every /v1 route depends on guard exactly once (SAD 3.3:
#   Security(guard, scopes=[...])), so not on the router and again on the route.
# GREEN TODO: GET /v1/metrics must exist behind the guard and return 200 to an admin key.
#   Its content belongs to FR-09 (SAD modules api.metrics and service.metrics).
"""

import re

import pytest
from fastapi.routing import iter_route_contexts
from fastapi.security import APIKeyHeader
from test_fr01 import EPOCH, PROBLEM_JSON
from test_fr01 import db as db  # noqa: PLC0414 - fixture: one key per scope, "key-<scope>"
from test_fr01 import recorded_sql as recorded_sql  # noqa: PLC0414 - fixture
from test_fr03 import KeyApi

from taskq_api.api.deps import guard
from taskq_api.app import create_app
from taskq_api.models.records import ApiKey, Scope
from taskq_api.service.auth import scope_allows

UNKNOWN_TASK_ID = "00000000-0000-4000-8000-000000000000"
TASK_TABLES = re.compile(r"\b(tasks|task_results)\b", re.IGNORECASE)


@pytest.fixture
def api(db):
    client = KeyApi(create_app())
    client.start()
    yield client
    client.stop()


def _call(api, route, task_id, scope=None):
    """Send a TEST_SPEC route such as "GET /v1/tasks/{id}", without a key for no scope."""
    method, path = route.split()
    content = {"json": {"command": "echo hello"}} if route == "POST /v1/tasks" else {}
    api_key = f"key-{scope}" if scope else None
    return api.send(method, path.replace("{id}", task_id), api_key, **content)


def _task_table_statements(recorded_sql):
    return [statement for statement, _ in recorded_sql if TASK_TABLES.search(statement)]


# --- hierarchy --------------------------------------------------------------

@pytest.mark.parametrize("held,required,held_rank,required_rank", [
    ("read", "read", "1", "1"),
    ("read", "write", "1", "2"),
    ("read", "admin", "1", "3"),
    ("write", "read", "2", "1"),
    ("write", "write", "2", "2"),
    ("write", "admin", "2", "3"),
    ("admin", "read", "3", "1"),
    ("admin", "write", "3", "2"),
    ("admin", "admin", "3", "3"),
])
def test_fr04_scope_hierarchy_read_write_admin_inclusion(
        held, required, held_rank, required_rank):
    result_allowed = scope_allows(Scope(held), Scope(required))
    assert result_allowed == bool(int(held_rank) >= int(required_rank))


# --- required scope of each endpoint ----------------------------------------

@pytest.mark.parametrize("route,required,lower_scope,expected_status", [
    ("POST /v1/tasks", "write", "read", "201"),
    ("GET /v1/tasks/{id}", "read", "", "200"),
    ("GET /v1/tasks", "read", "", "200"),
    ("DELETE /v1/tasks/{id}", "admin", "write", "204"),
    ("POST /v1/tasks/{id}/run", "write", "read", "202"),
    ("GET /v1/tasks/{id}/runs", "read", "", "200"),
    ("GET /v1/metrics", "admin", "write", "200"),
])
def test_fr04_each_endpoint_enforces_its_required_scope(
        api, db, route, required, lower_scope, expected_status):
    task_id = db.add_task()
    result_status_without_key = _call(api, route, task_id).status_code
    assert result_status_without_key == 401
    if lower_scope in ("read", "write"):
        result_status_with_lower_scope = _call(api, route, task_id, lower_scope).status_code
        assert result_status_with_lower_scope == 403
    # The refused calls neither removed, started nor created a task.
    assert db.count("tasks", "status", "pending") == 1

    result_status_with_required_scope = _call(api, route, task_id, required).status_code
    assert result_status_with_required_scope == int(expected_status)
    # The hierarchy holds at the endpoint too: admin may do everything.
    assert _call(api, route, db.add_task(), "admin").status_code == int(expected_status)


# --- insufficient scope -----------------------------------------------------

@pytest.mark.parametrize("held,route,expected_status",
                         [("write", "DELETE /v1/tasks/{id}", "403")])
def test_fr04_insufficient_scope_returns_403_problem_json(
        api, db, held, route, expected_status):
    task_id = db.add_task()
    response = _call(api, route, task_id, held)
    result_status = response.status_code
    assert result_status == int(expected_status)
    assert response.headers["content-type"] == PROBLEM_JSON
    body = response.json()
    result_problem_type = body["type"]
    assert result_problem_type == "/errors/forbidden"
    assert body["status"] == int(expected_status)
    assert body["title"]
    assert body["detail"]
    assert db.count("tasks", "id", task_id) == 1


@pytest.mark.parametrize("held,route,expected_status",
                         [("write", "DELETE /v1/tasks/{id}", "403")])
def test_fr04_forbidden_body_identical_for_existing_and_unknown_resource(
        api, db, held, route, expected_status):
    def forbidden_body(task_id):
        """The body without the two members that differ between any two requests."""
        response = _call(api, route, task_id, held)
        result_status = response.status_code
        assert result_status == int(expected_status)
        return {member: value for member, value in response.json().items()
                if member not in ("correlation_id", "instance")}

    result_body_existing_without_correlation = forbidden_body(db.add_task())
    result_body_unknown_without_correlation = forbidden_body(UNKNOWN_TASK_ID)
    assert result_body_existing_without_correlation == result_body_unknown_without_correlation
    # With enough scope a running task is a 409; here its state must not show either.
    assert forbidden_body(db.add_task(status="running")) == result_body_unknown_without_correlation
    # Control: an admin key does see the difference.
    assert _call(api, route, UNKNOWN_TASK_ID, "admin").status_code == 404


@pytest.mark.parametrize("held,route,expected_status",
                         [("read", "DELETE /v1/tasks/{id}", "403")])
def test_fr04_authorization_decided_before_resource_query(
        api, db, recorded_sql, held, route, expected_status):
    task_id = db.add_task()
    recorded_sql.clear()
    result_status = _call(api, route, task_id, held).status_code
    result_task_table_statements = len(_task_table_statements(recorded_sql))
    assert result_status == int(expected_status)
    assert result_task_table_statements == 0
    # Control: an authorized call does show up in recorded_sql.
    recorded_sql.clear()
    assert _call(api, route, task_id, "admin").status_code == 204
    assert len(_task_table_statements(recorded_sql)) >= 1


# --- one guard for all routes -----------------------------------------------

def _key_readers(dependant):
    """Every dependency below this one that itself reads the API key header."""
    found = []
    for dependency in dependant.dependencies:
        if any(isinstance(child.call, APIKeyHeader) for child in dependency.dependencies):
            found.append(dependency.call)
        found.extend(_key_readers(dependency))
    return found


@pytest.mark.parametrize("route_prefix,v1_route_count", [("/v1", "7")])
def test_fr04_every_v1_route_uses_the_same_auth_dependency(
        api, db, route_prefix, v1_route_count):
    v1_routes = [route for route in iter_route_contexts(api.app.routes)
                 if route.path.startswith(route_prefix)]
    assert len(v1_routes) == int(v1_route_count)
    guards_by_route = [_key_readers(route.dependant) for route in v1_routes]
    result_guarded_count = sum(len(guards) == 1 for guards in guards_by_route)
    result_guard_callables = [call for guards in guards_by_route for call in guards]
    assert result_guarded_count == int(v1_route_count)
    assert len(set(result_guard_callables)) == 1
    assert result_guard_callables[0] is guard

    # Nothing but the guard authorizes: once it is replaced by one that lets everybody in
    # as a read key, no handler asks for a key or a scope.
    read_key = ApiKey(id="any", key_hash="", scope=Scope.READ, created_at=EPOCH, revoked_at=None)
    api.app.dependency_overrides[guard] = lambda: read_key
    for route in v1_routes:
        (method,) = route.methods
        path = route.path.replace("{task_id}", "{id}")
        status = _call(api, f"{method} {path}", db.add_task()).status_code
        assert 200 <= status < 300, f"{method} {path}"
