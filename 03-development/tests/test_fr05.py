"""[FR-05] Failing tests for the rate limit (TEST_SPEC.md, FR-05 cases 1-14).

HTTP cases run in-process with the lifespan entered (helpers shared with test_fr01 and
test_fr03). Nothing is mocked: buckets are real rows in a function-scoped SQLite file and
time is the real clock. Statements and transactions are only observed.

Names the SAD leaves open, fixed here for the GREEN step:
# GREEN TODO: taskq_api.config.Settings must have rate_burst: int and rate_per_sec: float,
#   read by load_settings() from TASKQ_RATE_BURST and TASKQ_RATE_PER_SEC.
# GREEN TODO: taskq_api.service.rate_limit must have the pure function
#   refill(tokens_now: float, elapsed_s: float, rate_per_sec: float, capacity: int) -> float.
# GREEN TODO: taskq_api.service.rate_limit must have
#   consume(uow: UnitOfWork, key_id: str, burst: int, rate_per_sec: float) -> None, taking one
#   token in one write-locked transaction. Without a whole token it commits
#   rejected_total + 1, then raises an AppError with status 429 and type
#   /errors/rate-limited, rendered with a Retry-After header in whole seconds.
# GREEN TODO: guard consumes after authentication and before the scope check (SAD 3.4).
# GREEN TODO: service.admin.create_key must add a full bucket together with the key (SAD 3.4).
"""

import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from threading import Barrier

import pytest
from hypothesis import given
from hypothesis import strategies as st
from sqlalchemy import event
from sqlalchemy.dialects import postgresql
from sqlalchemy.orm import Session
from test_fr01 import EPOCH, PROBLEM_JSON
from test_fr03 import KeyApi, KeyDatabase, _sha256

from taskq_api.app import create_app
from taskq_api.config import load_settings
from taskq_api.errors import AppError
from taskq_api.models.records import Scope
from taskq_api.repository.session import open_engine, open_unit_of_work
from taskq_api.service.admin import create_key
from taskq_api.service.rate_limit import consume, refill

KEY_A = "limited-key-a"
KEY_B = "limited-key-b"
DRAIN_ATTEMPTS = 20


class BucketDatabase(KeyDatabase):
    """Adds direct access to the rate_buckets table."""

    def add_limited_key(self, plaintext, tokens, scope="read", updated_at=None):
        """Insert a key whose bucket held the given tokens at updated_at (default: now)."""
        key_id = str(uuid.uuid4())
        self.insert("api_keys", id=key_id, key_hash=_sha256(plaintext), scope=scope,
                    created_at=EPOCH, revoked_at=None)
        self.insert("rate_buckets", key_id=key_id, tokens=float(tokens),
                    updated_at=updated_at or datetime.now(timezone.utc), rejected_total=0)
        return key_id

    def bucket(self, key_id):
        (row,) = [row for row in self.rows("rate_buckets") if str(row["key_id"]) == key_id]
        return row


@pytest.fixture
def db(tmp_path, monkeypatch):
    """An empty database: each test creates the keys it needs."""
    url = f"sqlite:///{tmp_path / 'taskq.db'}"
    monkeypatch.setenv("TASKQ_DB_URL", url)
    database = BucketDatabase(url)
    yield database
    database.engine.dispose()


@pytest.fixture
def start_api(db, monkeypatch):
    """Start an app with the given limit; each call is one more worker on the same database."""
    clients = []

    def start(burst, rate):
        monkeypatch.setenv("TASKQ_RATE_BURST", burst)
        monkeypatch.setenv("TASKQ_RATE_PER_SEC", rate)
        client = KeyApi(create_app())
        client.start()
        clients.append(client)
        return client

    yield start
    for client in clients:
        client.stop()


@pytest.fixture
def engine(db):
    """The product's own engine on the test database."""
    with open_engine(load_settings()) as product_engine:
        yield product_engine


def _list_status(api, key):
    return api.send("GET", "/v1/tasks", key).status_code


def _status_once_drained(api, key):
    """Request back to back until the key is refused; return the last status.

    A single second request could be late enough to find a new token on a slow machine.
    """
    for _ in range(DRAIN_ATTEMPTS):
        status = _list_status(api, key)
        if status != 200:
            break
    return status


def _is_allowed(engine, key_id, burst, rate):
    """Consume one token in a unit of work of its own; False when it is refused."""
    with open_unit_of_work(engine) as uow:
        try:
            consume(uow, key_id, burst=int(burst), rate_per_sec=float(rate))
        except AppError as error:
            assert error.status == 429
            return False
    return True


# --- configuration and arithmetic -------------------------------------------

@pytest.mark.parametrize("env_burst,env_rate", [("", "")])
def test_fr05_rate_limit_config_defaults_burst_20_rate_5(monkeypatch, env_burst, env_rate):
    # The empty Inputs stand for variables that are not set.
    for name, value in (("TASKQ_RATE_BURST", env_burst), ("TASKQ_RATE_PER_SEC", env_rate)):
        if value:
            monkeypatch.setenv(name, value)
        else:
            monkeypatch.delenv(name, raising=False)
    settings = load_settings()
    result_burst = settings.rate_burst
    result_rate = settings.rate_per_sec
    assert result_burst == 20
    assert result_rate == 5.0

    monkeypatch.setenv("TASKQ_RATE_BURST", "7")
    monkeypatch.setenv("TASKQ_RATE_PER_SEC", "2.5")
    changed = load_settings()
    assert (changed.rate_burst, changed.rate_per_sec) == (7, 2.5)


@pytest.mark.parametrize("tokens,elapsed_s,rate,burst,expected_tokens", [
    ("0", "1.0", "5.0", "20", "5.0"),
    ("0", "100.0", "5.0", "20", "20.0"),
    ("19", "0.0", "5.0", "20", "19.0"),
])
def test_fr05_token_bucket_refills_at_rate_and_caps_at_burst(
        tokens, elapsed_s, rate, burst, expected_tokens):
    result_tokens = refill(tokens_now=float(tokens), elapsed_s=float(elapsed_s),
                           rate_per_sec=float(rate), capacity=int(burst))
    assert result_tokens == float(expected_tokens)


def test_fr05_configured_burst_is_the_enforced_capacity(db, start_api):
    burst = 3  # not the default, so a constant capacity in the service is seen
    api = start_api(str(burst), "1.0")
    create_key(load_settings(), Scope.READ)
    (created,) = db.rows("rate_buckets")
    assert created["tokens"] == burst

    # Idle since EPOCH: the request refills to the configured capacity, then takes one token.
    idle_id = db.add_limited_key(KEY_A, 0, updated_at=EPOCH)
    assert _list_status(api, KEY_A) == 200
    assert db.bucket(idle_id)["tokens"] == burst - 1


def test_fr05_configured_rate_is_the_enforced_refill_rate(db, start_api):
    rate = 0.001  # not the default, so a constant rate in the service is seen
    idle_since = datetime.now(timezone.utc) - timedelta(seconds=3000)
    key_id = db.add_limited_key(KEY_A, 0, updated_at=idle_since)
    api = start_api("20", str(rate))
    assert _list_status(api, KEY_A) == 200
    # 3000 s regain 3 tokens and the request takes one; the slack covers 500 s of run time.
    assert 2 <= db.bucket(key_id)["tokens"] < 2.5


# --- refusal and recovery ---------------------------------------------------

@pytest.mark.parametrize("burst,rate,requests,expected_status", [("2", "0.1", "3", "429")])
def test_fr05_over_limit_returns_429_problem_json_with_retry_after(
        db, start_api, burst, rate, requests, expected_status):
    key_id = db.add_limited_key(KEY_A, burst)
    api = start_api(burst, rate)
    *within_limit, response = [api.send("GET", "/v1/tasks", KEY_A) for _ in range(int(requests))]
    assert [allowed.status_code for allowed in within_limit] == [200] * int(burst)

    result_status = response.status_code
    assert result_status == int(expected_status)
    assert response.headers["content-type"] == PROBLEM_JSON
    body = response.json()
    result_problem_type = body["type"]
    assert result_problem_type == "/errors/rate-limited"
    assert body["status"] == int(expected_status)
    assert body["title"]
    assert body["detail"]
    # Whole seconds until the next token: 10 s at this rate, less the time already passed.
    result_retry_after_s = int(response.headers["retry-after"])
    assert result_retry_after_s >= 1
    assert 8 <= result_retry_after_s <= 10

    # The refusal is counted although the request failed, and takes no token.
    bucket = db.bucket(key_id)
    assert bucket["rejected_total"] == 1
    assert 0 <= bucket["tokens"] < 1
    # The limit is decided before the scope: a read key may not delete, but gets 429.
    refused = api.send("DELETE", f"/v1/tasks/{db.add_task()}", KEY_A)
    assert refused.status_code == int(expected_status)


@pytest.mark.parametrize("burst,rate,wait_s,expected_status", [("1", "10.0", "0.2", "200")])
def test_fr05_rate_limit_recovers_after_refill(
        db, start_api, burst, rate, wait_s, expected_status):
    db.add_limited_key(KEY_A, burst)
    api = start_api(burst, rate)
    assert _list_status(api, KEY_A) == 200
    result_status_before_wait = _status_once_drained(api, KEY_A)
    assert result_status_before_wait == 429
    time.sleep(float(wait_s))
    result_status = _list_status(api, KEY_A)
    assert result_status == int(expected_status)
    # The same elapsed time is not credited twice.
    assert _status_once_drained(api, KEY_A) == 429


# --- shared state and locking -----------------------------------------------

@pytest.mark.parametrize("burst,rate,workers,requests,shared_state",
                         [("3", "0.001", "2", "4", "sqlite_file")])
def test_fr05_bucket_state_shared_across_workers_via_database(
        db, start_api, burst, rate, workers, requests, shared_state):
    # In-process: each worker is an app with its own lifespan and engine on one SQLite file.
    key_id = db.add_limited_key(KEY_A, burst)
    apis = [start_api(burst, rate) for _ in range(int(workers))]
    statuses = [_list_status(apis[number % len(apis)], KEY_A) for number in range(int(requests))]
    result_allowed_count = statuses.count(200)
    result_rejected_count = statuses.count(429)
    assert result_allowed_count == int(burst)
    assert result_rejected_count == 1
    # The workers share this test process, so check that the state is in the database.
    bucket = db.bucket(key_id)
    assert 0 <= bucket["tokens"] < 1
    assert bucket["rejected_total"] == 1


@pytest.mark.parametrize("burst,rate,callers,shared_state", [("5", "0.001", "20", "sqlite_file")])
def test_fr05_consume_state_transition_under_concurrent_load(
        db, engine, burst, rate, callers, shared_state):
    key_id = db.add_limited_key(KEY_A, burst)
    ready = Barrier(int(callers), timeout=30)

    def call(_):
        ready.wait()
        return _is_allowed(engine, key_id, burst, rate)

    with ThreadPoolExecutor(int(callers)) as pool:
        outcomes = list(pool.map(call, range(int(callers))))
    result_allowed_count = outcomes.count(True)
    result_rejected_count = outcomes.count(False)
    assert result_allowed_count == int(burst)
    assert result_rejected_count == int(callers) - int(burst)
    # No update was lost.
    bucket = db.bucket(key_id)
    assert 0 <= bucket["tokens"] < 1
    assert bucket["rejected_total"] == int(callers) - int(burst)


@pytest.fixture
def bucket_selects():
    """Every SELECT on rate_buckets passed to a Session, compiled for PostgreSQL."""
    compiled = []

    def record(state):
        if state.is_select:
            sql = str(state.statement.compile(dialect=postgresql.dialect()))
            if "rate_buckets" in sql:
                compiled.append(sql)

    event.listen(Session, "do_orm_execute", record)
    yield compiled
    event.remove(Session, "do_orm_execute", record)


@pytest.fixture
def transactions():
    """One entry for every transaction a Session begins."""
    begun = []

    def record(session, transaction, connection):
        begun.append(transaction)

    event.listen(Session, "after_begin", record)
    yield begun
    event.remove(Session, "after_begin", record)


@pytest.fixture
def sqlite_trace(engine):
    """Every statement SQLite itself receives from the product's engine, BEGIN included."""
    statements = []

    def trace(dbapi_connection, connection_record, connection_proxy):
        dbapi_connection.set_trace_callback(statements.append)

    event.listen(engine, "checkout", trace)
    yield statements
    event.remove(engine, "checkout", trace)


# TEST_SPEC case 9 has no PostgreSQL server (ADR-015): consume runs on SQLite, and the
# statement it passes to the session is compiled with the PostgreSQL dialect.
@pytest.mark.parametrize("dialect,lock_clause",
                         [("postgresql", "FOR UPDATE"), ("sqlite", "BEGIN IMMEDIATE")])
def test_fr05_bucket_update_single_transaction_with_row_lock(
        db, engine, bucket_selects, transactions, sqlite_trace, dialect, lock_clause):
    key_id = db.add_limited_key(KEY_A, 1)
    assert _is_allowed(engine, key_id, burst=1, rate=0.001)
    result_transaction_count = len(transactions)
    assert result_transaction_count == 1
    if dialect == "postgresql":
        (result_select_sql,) = bucket_selects
        assert lock_clause in result_select_sql
    if dialect == "sqlite":
        words = [statement.split()[0].upper() for statement in sqlite_trace]
        # Exactly one transaction, and the lock is taken before the bucket is read.
        (begin,) = [i for i, word in enumerate(words) if word == "BEGIN"]
        (commit,) = [i for i, word in enumerate(words) if word == "COMMIT"]
        result_begin_sql = sqlite_trace[begin].upper()
        assert lock_clause in result_begin_sql
        read, write = words.index("SELECT"), words.index("UPDATE")
        assert begin < read < write < commit

    # A refusal is one locked transaction as well.
    transactions.clear()
    assert not _is_allowed(engine, key_id, burst=1, rate=0.001)
    assert len(transactions) == 1
    assert db.bucket(key_id)["rejected_total"] == 1


# --- which requests are limited ---------------------------------------------

# MIRROR reads every parametrize signature against all cases that declare those names, so the
# Inputs shared by cases 11 and 12 are locals here and only `route` is parametrized.
@pytest.mark.parametrize("route", ["/healthz", "/readyz"])
def test_fr05_health_endpoints_are_not_rate_limited(db, start_api, route):
    burst, requests, expected_status = "1", "5", "200"
    key_id = db.add_limited_key(KEY_A, burst)
    api = start_api(burst, "0.001")
    # Control: the key is limited on a guarded route, and is exhausted from here on.
    assert [_list_status(api, KEY_A) for _ in range(2)] == [200, 429]
    for key in (None, KEY_A):
        statuses = [api.send("GET", route, key).status_code for _ in range(int(requests))]
        result_429_count = statuses.count(429)
        assert result_429_count == 0
        (result_status,) = set(statuses)
        assert result_status == int(expected_status)
    assert db.bucket(key_id)["rejected_total"] == 1


@pytest.mark.parametrize("route", ["GET /v1/tasks"])
@pytest.mark.parametrize("burst,rate,requests,expected_status", [("20", "5.0", "1", "200")])
def test_fr05_request_within_limit_returns_200(
        db, start_api, route, burst, rate, requests, expected_status):
    api = start_api(burst, rate)
    # A key made by the product, so its bucket is the one the product creates with it.
    key = create_key(load_settings(), Scope.READ)
    method, url = route.split()
    statuses = [api.send(method, url, key).status_code for _ in range(int(requests))]
    (result_status,) = statuses
    assert result_status == int(expected_status)
    (bucket,) = db.rows("rate_buckets")
    assert bucket["tokens"] == int(burst) - int(requests)
    assert bucket["rejected_total"] == 0


@pytest.mark.parametrize("burst,rate,keys,requests_key_a,requests_key_b,expected_status",
                         [("1", "0.001", "2", "2", "1", "200")])
def test_fr05_token_buckets_are_independent_per_key(
        db, start_api, burst, rate, keys, requests_key_a, requests_key_b, expected_status):
    _, key_b_id = [db.add_limited_key(key, burst) for key in (KEY_A, KEY_B)]
    assert len(db.rows("rate_buckets")) == int(keys)
    api = start_api(burst, rate)
    first_status, result_status_key_a = [
        _list_status(api, KEY_A) for _ in range(int(requests_key_a))]
    assert first_status == 200
    assert result_status_key_a == 429
    assert db.bucket(key_b_id)["tokens"] == int(burst)
    (result_status,) = [_list_status(api, KEY_B) for _ in range(int(requests_key_b))]
    assert result_status == int(expected_status)


@given(data=st.data(), capacity=st.integers(min_value=1, max_value=10**9),
       elapsed_s=st.floats(min_value=0, allow_nan=False, allow_infinity=False),
       rate_per_sec=st.floats(min_value=0, exclude_min=True, allow_nan=False,
                              allow_infinity=False))
def test_fr05_refill_stays_within_bounds_property(data, capacity, elapsed_s, rate_per_sec):
    tokens_now = data.draw(st.floats(min_value=0, max_value=capacity))
    assert 0 <= refill(tokens_now, elapsed_s, rate_per_sec, capacity) <= capacity
