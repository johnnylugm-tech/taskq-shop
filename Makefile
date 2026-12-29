# The uvicorn command line does not read the TASKQ_* variables, so they are passed here (SAD D-9).
# The defaults equal those of taskq_api.config.
.PHONY: run
run:
	uvicorn taskq_api.app:app --host "$${TASKQ_HOST:-127.0.0.1}" --port "$${TASKQ_PORT:-8000}"

# NFR-12: migrate, test, smoke the served application, then migrate down and up again, all on a
# new SQLite file in the system temporary directory and a free port. The first failing step stops
# the target.
.PHONY: verify-system
verify-system: export PATH := $(CURDIR)/.venv/bin:$(PATH)
verify-system:
	@set -eu; \
	workdir=$$(mktemp -d); server=; \
	trap 'if [ -n "$$server" ]; then kill $$server; fi' EXIT; \
	db_url="sqlite:///$$workdir/verify.db"; \
	TASKQ_DB_URL="$$db_url" alembic upgrade head; \
	python -m pytest 03-development/tests -q; \
	port=$$(python -c 'import socket; s = socket.socket(); s.bind(("127.0.0.1", 0)); print(s.getsockname()[1])'); \
	TASKQ_DB_URL="$$db_url" TASKQ_HOST=127.0.0.1 TASKQ_PORT=$$port $(MAKE) -s run & server=$$!; \
	curl -fsS --retry 50 --retry-delay 1 --retry-connrefused --retry-max-time 30 "http://127.0.0.1:$$port/healthz"; echo; \
	kill -0 $$server; \
	curl -fsS "http://127.0.0.1:$$port/readyz"; echo; \
	kill $$server; wait $$server || test $$? -ge 128; server=; \
	TASKQ_DB_URL="$$db_url" alembic downgrade base; \
	TASKQ_DB_URL="$$db_url" alembic upgrade head; \
	echo "verify-system: PASS"
