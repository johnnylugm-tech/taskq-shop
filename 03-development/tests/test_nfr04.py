"""[NFR-04] Secret redaction tests (TEST_SPEC.md, NFR-04 cases 1-3, 6, 7 and the property)."""

import io
import logging
import shlex

import pytest
from hypothesis import given
from hypothesis import strategies as st
from test_fr01 import db  # noqa: F401  (fixture)
from test_fr02 import RunApi, RunDatabase

from taskq_api.app import create_app
from taskq_api.config import load_settings
from taskq_api.errors import ConflictError
from taskq_api.logging_setup import configure_logging
from taskq_api.models.redaction import redact

SECRET = "sk-abcdefgh12345678"


@pytest.fixture
def api(db):  # noqa: F811
    database = RunDatabase(str(db.engine.url))
    client = RunApi(create_app(), database)
    client.start()
    yield client
    client.stop()
    database.engine.dispose()


@pytest.mark.parametrize("secret", [
    SECRET, "token=abc", "Bearer abc.def", "postgres://u:p@h/d", "postgresql://u:p@h/d",
])
def test_nfr04_redacts_whole_line_for_each_secret_pattern(secret):
    assert redact(f"keep\nbefore {secret} after\nkeep") == "keep\n[REDACTED]\nkeep"


@pytest.mark.parametrize("secret,command,stream", [
    (SECRET, f"echo {SECRET}", "stdout"),
    (SECRET, f"ls {SECRET}", "stderr"),
])
def test_nfr04_secrets_redacted_in_stored_tails_logs_and_error_bodies(
        api, caplog, secret, command, stream):
    _, _, stored = api.run_to_end(shlex.join(shlex.split(command)))

    assert secret not in stored[f"{stream}_tail"]
    assert "[REDACTED]" in stored[f"{stream}_tail"]
    assert secret not in caplog.text


@pytest.mark.parametrize("secret", [SECRET])
def test_nfr04_configured_logger_emits_redacted_for_secret(secret, monkeypatch):
    for log_format in ("json", "text"):
        monkeypatch.setenv("TASKQ_LOG_FORMAT", log_format)
        configure_logging(load_settings())
        package_logger = logging.getLogger("taskq_api")
        output = io.StringIO()
        package_logger.handlers[0].setStream(output)
        try:
            raise ValueError(f"failed with {secret}")
        except ValueError:
            logging.getLogger("taskq_api.test").exception("key %s", secret, stack_info=True)

        assert secret not in output.getvalue()
        assert "[REDACTED]" in output.getvalue()
        assert "Traceback" in output.getvalue()


@pytest.mark.parametrize("secret", [SECRET])
def test_nfr04_error_body_replaces_secret_detail_with_redacted(api, secret):
    def leak():
        raise ConflictError(f"the key {secret} is in use")

    api.app.add_api_route("/test-only/leak", leak)

    response = api.request("GET", "/test-only/leak")

    assert response.status_code == 409
    assert secret not in response.text
    assert response.json()["detail"] == "[REDACTED]"


@given(raw_text=st.lists(st.sampled_from(
    [SECRET, "token=abc", "Bearer x", "postgres://u:p@h", "[REDACTED]", "sk-", "Bearer", "\n", " "])
    | st.text(max_size=10), max_size=12).map("".join))
def test_nfr04_redaction_idempotent_property(raw_text):
    assert redact(redact(raw_text)) == redact(raw_text)
