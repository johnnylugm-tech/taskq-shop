"""[NFR-02] CORS tests (TEST_SPEC.md, NFR-02 cases 3-5)."""

import pytest
from test_fr01 import PROBLEM_JSON, Api, db  # noqa: F401  (db is a fixture)

from taskq_api.app import create_app


@pytest.fixture
def start_api(db, monkeypatch):  # noqa: F811
    clients = []

    def start(cors_origins):
        monkeypatch.setenv("TASKQ_CORS_ORIGINS", cors_origins)
        client = Api(create_app())
        client.start()
        clients.append(client)
        return client

    yield start
    for client in clients:
        client.stop()


def _preflight(api, origin, method="POST"):
    return api.request("OPTIONS", "/v1/tasks", headers_extra={
        "Origin": origin,
        "Access-Control-Request-Method": method,
        "Access-Control-Request-Headers": "x-api-key, content-type",
    })


@pytest.mark.parametrize("cors_origins,origin", [("", "https://evil.example")])
def test_nfr02_cors_rejects_all_origins_by_default(start_api, cors_origins, origin):
    api = start_api(cors_origins)

    simple = api.request("GET", "/v1/tasks", headers_extra={"Origin": origin})
    assert simple.status_code == 200
    assert "access-control-allow-origin" not in simple.headers

    preflight = _preflight(api, origin)
    assert preflight.status_code == 403
    assert preflight.headers["content-type"] == PROBLEM_JSON
    body = preflight.json()
    assert body["type"] == "/errors/forbidden"
    assert body["correlation_id"] == preflight.headers["x-correlation-id"]
    assert "access-control-allow-origin" not in preflight.headers


@pytest.mark.parametrize("cors_origins,origin,expected_allow", [
    ("https://ok.example", "https://ok.example", "https://ok.example"),
    ("https://ok.example", "https://evil.example", ""),
])
def test_nfr02_cors_allows_only_listed_origins(start_api, cors_origins, origin, expected_allow):
    api = start_api(cors_origins)

    simple = api.request("GET", "/v1/tasks", headers_extra={"Origin": origin})
    preflight = _preflight(api, origin)

    assert simple.headers.get("access-control-allow-origin", "") == expected_allow
    assert preflight.headers.get("access-control-allow-origin", "") == expected_allow
    assert preflight.status_code == (200 if expected_allow else 403)
