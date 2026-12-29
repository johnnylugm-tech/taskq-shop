"""[FR-10] Failing tests for the RFC 7807 error contract (TEST_SPEC.md, FR-10 cases 1-22).

HTTP cases run in-process with the lifespan entered (helpers shared with test_fr01, test_fr03
and test_fr09). Nothing in the product is mocked: every error has a real cause, and the 500 comes
from a trigger in the function-scoped SQLite file. Only case 20 adds routes to the app, because
no product route can be made to raise CancelledError or to wait on request.

Names the specification leaves open, fixed here for the GREEN step:
# GREEN TODO: every response, also a 2xx, has the header X-Correlation-Id with an id that is new
#   for each request; every problem document repeats it as `correlation_id`.
# GREEN TODO: every non-2xx answer writes at least one log record of the logger `taskq_api` or a
#   child of it, and the formatted line contains the correlation id, for json and for text.
# GREEN TODO: an unexpected exception becomes a 500 /errors/internal with a fixed detail. The
#   exception itself goes to the log, in a record that carries the correlation id.
# GREEN TODO: the 404 and 405 of the framework are problem documents too; the 405 keeps `Allow`.
"""

import asyncio
import json

import httpx
import pytest
from fastapi.responses import StreamingResponse
from test_fr01 import AMPLE_TOKENS, FAULTS, PROBLEM_JSON
from test_fr03 import KeyDatabase, _sha256
from test_fr09 import _logging_restored, _running_app

from taskq_api.api.middleware import CorrelationMiddleware
from taskq_api.models.correlation import correlation_id

PROBLEM_FIELDS = {"type", "title", "status", "detail", "instance", "correlation_id"}
EMPTY_BUCKET_KEY = "empty-bucket-key"
UNKNOWN_TASK = "/v1/tasks/00000000-0000-4000-8000-000000000000"
IN_FLIGHT_TIMEOUT_S = 10


# --- helpers ----------------------------------------------------------------

@pytest.fixture
def db(tmp_path, monkeypatch):
    """A database with one API key per scope and one key that has no token left."""
    url = f"sqlite:///{tmp_path / 'taskq.db'}"
    monkeypatch.setenv("TASKQ_DB_URL", url)
    monkeypatch.setenv("TASKQ_RATE_BURST", str(AMPLE_TOKENS))
    monkeypatch.setenv("TASKQ_RATE_PER_SEC", "0.001")  # an empty bucket stays empty
    monkeypatch.delenv("TASKQ_LOG_LEVEL", raising=False)
    monkeypatch.delenv("TASKQ_LOG_FORMAT", raising=False)
    database = KeyDatabase(url)
    for scope in ("read", "write", "admin"):
        database.add_key(scope)
    database.add_api_key(EMPTY_BUCKET_KEY)
    database.execute("UPDATE rate_buckets SET tokens = 0 WHERE key_id IN (SELECT id FROM api_keys "
                     f"WHERE key_hash = '{_sha256(EMPTY_BUCKET_KEY)}')")
    yield database
    database.engine.dispose()


@pytest.fixture
def api(db):
    with _logging_restored(), _running_app() as client:
        yield client


def _requests_for(trigger, db):
    """The requests, as (method, url, key, json body), that must all end in the given error."""
    if trigger == "422":
        return [("POST", "/v1/tasks", "key-write", {}),
                ("POST", "/v1/tasks", "key-write", {"command": "echo hi; ls"}),
                ("GET", "/v1/tasks?limit=0", "key-read", None),
                ("GET", "/v1/tasks?cursor=broken", "key-read", None)]
    if trigger == "401":
        return [("GET", "/v1/tasks", None, None),
                ("GET", "/v1/tasks", "unknown-key", None)]
    if trigger == "403":
        return [("DELETE", UNKNOWN_TASK, "key-write", None),
                ("GET", "/v1/metrics", "key-read", None)]
    if trigger == "404":
        return [("GET", UNKNOWN_TASK, "key-read", None),
                ("GET", f"{UNKNOWN_TASK}/runs", "key-read", None),
                ("POST", f"{UNKNOWN_TASK}/run", "key-write", None),
                ("DELETE", UNKNOWN_TASK, "key-admin", None)]
    if trigger == "409":
        running = f"/v1/tasks/{db.add_task(name='job-a', status='running')}"
        return [("POST", "/v1/tasks", "key-write", {"command": "echo hi", "name": "job-a"}),
                ("POST", f"{running}/run", "key-write", None),
                ("DELETE", running, "key-admin", None)]
    if trigger == "429":
        return [("GET", "/v1/tasks", EMPTY_BUCKET_KEY, None)]
    if trigger == "503":
        # A schema that records no revision is not at head.
        db.execute("DELETE FROM alembic_version")
        return [("GET", "/readyz", None, None)]
    if trigger == "500":
        db.execute(FAULTS["error_after_result_delete"])
        return [("DELETE", f"/v1/tasks/{db.add_task()}", "key-admin", None)]
    # Neither request has a key: the router answers before any guard runs.
    return {"unknown_route": [("GET", "/v1/does-not-exist", None, None)],
            "405": [("PUT", "/v1/tasks", None, None)]}[trigger]


def _provoke(trigger, api, db):
    """Send the requests of a trigger; return (path, response) of each."""
    answers = []
    for method, url, key, body in _requests_for(trigger, db):
        content = {} if body is None else {"json": body}
        answers.append((url.partition("?")[0], api.send(method, url, key, **content)))
    return answers


def _problem(response, path):
    """The problem document of a response, after the checks that hold for every one."""
    assert response.headers["content-type"] == PROBLEM_JSON
    body = response.json()
    assert PROBLEM_FIELDS <= body.keys()
    assert body["status"] == response.status_code
    assert body["instance"] == path
    for field in ("type", "title", "detail", "correlation_id"):
        assert isinstance(body[field], str) and body[field], field
    assert response.headers["x-correlation-id"] == body["correlation_id"]
    return body


# --- content type and mapping -----------------------------------------------

@pytest.mark.parametrize("trigger,expected_status", [
    ("422", "422"), ("401", "401"), ("403", "403"), ("404", "404"), ("409", "409"),
    ("429", "429"), ("503", "503"), ("500", "500"),
    ("unknown_route", "404"), ("405", "405"),
])
def test_fr10_all_non_2xx_responses_are_problem_json(api, db, trigger, expected_status):
    answers = _provoke(trigger, api, db)
    for path, response in answers:
        result_status = response.status_code
        assert result_status == int(expected_status)
        result_content_type = response.headers["content-type"]
        assert result_content_type == "application/problem+json"
        _problem(response, path)
    if trigger == "unknown_route":
        ((_, response),) = answers
        result_problem_type = response.json()["type"]
        assert result_problem_type == "/errors/not-found"
    # SPEC_AMBIGUITY: SPEC.md 7 has no 405 row, so the type of a 405 is not asserted.
    if trigger == "405":
        ((_, response),) = answers
        assert response.headers["allow"]


@pytest.mark.parametrize("expected_type_uri,expected_status", [
    ("/errors/validation", "422"),
    ("/errors/unauthenticated", "401"),
    ("/errors/forbidden", "403"),
    ("/errors/not-found", "404"),
    ("/errors/conflict", "409"),
    ("/errors/rate-limited", "429"),
    ("/errors/not-ready", "503"),
    ("/errors/internal", "500"),
])
def test_fr10_status_to_type_uri_mapping_matches_table(
        api, db, expected_type_uri, expected_status):
    answers = _provoke(expected_status, api, db)
    for path, response in answers:
        result_status = response.status_code
        assert result_status == int(expected_status)
        result_problem_type = _problem(response, path)["type"]
        assert result_problem_type == expected_type_uri
    if expected_status == "429":
        ((_, response),) = answers
        result_retry_after = response.headers.get("retry-after")
        assert result_retry_after != None  # noqa: E711 - TEST_SPEC predicate FR-10-S11
        assert int(result_retry_after) >= 1


# --- body -------------------------------------------------------------------

@pytest.mark.parametrize("fields,expected_status",
                         [("correlation_id,detail,instance,status,title,type", "404")])
def test_fr10_problem_body_has_all_required_fields(api, fields, expected_status):
    response = api.send("GET", UNKNOWN_TASK, "key-read")
    result_status = response.status_code
    assert result_status == int(expected_status)
    result_body_keys = response.json().keys()
    assert all(f in result_body_keys for f in fields.split(","))
    _problem(response, UNKNOWN_TASK)


@pytest.mark.parametrize("injected_message,expected_status",
                         [("SELECT * FROM tasks /srv/app/x.py Traceback", "500")])
def test_fr10_internal_error_detail_leaks_no_sql_trace_path_or_schema(
        db, capfd, injected_message, expected_status):
    # The database driver raises the message; SQLAlchemy adds the statement that failed.
    db.execute("CREATE TRIGGER injected_fault AFTER DELETE ON tasks "
               f"BEGIN SELECT RAISE(ABORT, '{injected_message}'); END")
    path = f"/v1/tasks/{db.add_task()}"
    with _logging_restored(), _running_app() as api:
        capfd.readouterr()
        response = api.send("DELETE", path, "key-admin")
        log_lines = capfd.readouterr().err.splitlines()
    result_status = response.status_code
    assert result_status == int(expected_status)
    result_body_text = response.text
    assert "SELECT" not in result_body_text
    assert "Traceback" not in result_body_text
    assert ".py" not in result_body_text
    assert "DELETE" not in result_body_text
    assert "sqlite" not in result_body_text.lower()
    body = _problem(response, path)
    result_detail = body["detail"]
    assert "tasks" not in result_detail
    # What the client is not told, the operator finds in the log under the same id. The log is
    # JSON by default, so one line is one whole record with its traceback.
    assert any(injected_message in line and body["correlation_id"] in line for line in log_lines)


# --- correlation id ---------------------------------------------------------

@pytest.mark.parametrize("log_format,expected_status", [("json", "404")])
def test_fr10_correlation_id_matches_header_body_and_log(
        db, monkeypatch, capfd, log_format, expected_status):
    seen_ids = set()
    # The other format must carry the id as well.
    for configured_format in (log_format, "text"):
        monkeypatch.setenv("TASKQ_LOG_FORMAT", configured_format)
        with _logging_restored(), _running_app() as api:
            for _ in range(2):
                capfd.readouterr()
                response = api.send("GET", UNKNOWN_TASK, "key-read")
                result_log_text = capfd.readouterr().err
                result_status = response.status_code
                assert result_status == int(expected_status)
                result_header_correlation_id = response.headers.get("x-correlation-id")
                result_body_correlation_id = response.json().get("correlation_id")
                assert result_header_correlation_id  # two missing ids would be equal too
                assert result_header_correlation_id == result_body_correlation_id
                assert result_header_correlation_id in result_log_text
                if configured_format == "json":
                    records = [json.loads(line) for line in result_log_text.splitlines()]
                    assert any(result_header_correlation_id in record.values()
                               or result_header_correlation_id in record["message"]
                               for record in records)
                seen_ids.add(result_header_correlation_id)
            # A successful answer can be traced too.
            seen_ids.add(api.send("GET", "/healthz").headers["x-correlation-id"])
    assert len(seen_ids) == 6  # no id is used twice


# --- cancellation -----------------------------------------------------------

def _add_probe_routes(app):
    """Add routes that fail, raise CancelledError, or wait; return the event of the last."""
    entered = asyncio.Event()

    async def fail():
        raise RuntimeError("probe failure")

    async def raise_cancelled():
        raise asyncio.CancelledError

    async def wait_forever():
        entered.set()
        await asyncio.Event().wait()

    for route, handler in (("/probe/fail", fail), ("/probe/cancelled", raise_cancelled),
                           ("/probe/wait", wait_forever)):
        app.add_api_route(route, handler)
    return entered


async def _observe(app, url, entered=None):
    """Request the url; return (name of the raised exception, response, statuses sent).

    With `entered`, the request is cancelled from outside once its handler is running.
    """
    statuses = []

    async def recording_app(scope, receive, send):
        async def recording_send(message):
            if message["type"] == "http.response.start":
                statuses.append(message["status"])
            await send(message)

        await app(scope, receive, recording_send)

    transport = httpx.ASGITransport(app=recording_app, raise_app_exceptions=False)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        request = asyncio.create_task(client.get(url))
        if entered is not None:
            await asyncio.wait_for(entered.wait(), IN_FLIGHT_TIMEOUT_S)
            request.cancel()
        # wait() does not raise what the request raised.
        await asyncio.wait({request}, timeout=IN_FLIGHT_TIMEOUT_S)
        assert request.done()
        if request.cancelled():
            return "CancelledError", None, statuses
        error = request.exception()
        if error is not None:
            return type(error).__name__, None, statuses
        return None, request.result(), statuses


@pytest.mark.parametrize("raised", ["CancelledError"])
def test_fr10_cancelled_error_is_not_converted_to_500(api, raised):
    entered = _add_probe_routes(api.app)

    # Control: the last-resort handler is in place and does convert any other exception.
    result_raised, response, statuses = api.runner.run(_observe(api.app, "/probe/fail"))
    assert (result_raised, statuses) == (None, [500])
    assert _problem(response, "/probe/fail")["type"] == "/errors/internal"
    assert "probe failure" not in response.text

    for url, in_flight in (("/probe/cancelled", None), ("/probe/wait", entered)):
        result_raised, _, statuses = api.runner.run(_observe(api.app, url, in_flight))
        assert result_raised == raised
        result_500_count = statuses.count(500)
        assert result_500_count == 0
        assert statuses == []


# --- middleware edge cases --------------------------------------------------

def test_fr10_failure_after_response_start_is_raised_and_not_answered_twice(api):
    async def stream_then_fail():
        async def chunks():
            yield b"first"
            raise RuntimeError("stream failure")

        return StreamingResponse(chunks())

    api.app.add_api_route("/probe/stream", stream_then_fail)
    sent = []

    async def app(scope, receive, send):
        async def recording_send(message):
            sent.append(message)
            await send(message)

        await api.app(scope, receive, recording_send)

    async def request():
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            await client.get("/probe/stream")

    with pytest.raises(RuntimeError, match="stream failure"):
        api.runner.run(request())
    # The answer that had started stays the only one, and it is never marked as complete.
    assert [m["status"] for m in sent if m["type"] == "http.response.start"] == [200]
    bodies = [m for m in sent if m["type"] == "http.response.body"]
    assert [m["body"] for m in bodies] == [b"first"]
    assert all(m["more_body"] for m in bodies)


def test_fr10_non_http_scope_is_forwarded_unchanged_without_correlation_id():
    calls = []
    id_before = correlation_id.get()

    async def inner(*args):
        calls.append((args, correlation_id.get()))

    async def receive():
        return {"type": "lifespan.startup"}

    async def send(message):
        pytest.fail(f"unexpected message {message}")

    scope = {"type": "lifespan"}
    asyncio.run(CorrelationMiddleware(inner)(scope, receive, send))
    # The very same send: the middleware did not wrap it.
    assert calls == [((scope, receive, send), id_before)]
