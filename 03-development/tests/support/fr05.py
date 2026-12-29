"""Helpers of test_fr05.py."""


import pytest
from sqlalchemy import event
from sqlalchemy.dialects import postgresql
from sqlalchemy.orm import Session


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
