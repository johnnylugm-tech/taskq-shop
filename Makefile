# The uvicorn command line does not read the TASKQ_* variables, so they are passed here (SAD D-9).
# The defaults equal those of taskq_api.config.
.PHONY: run
run:
	uvicorn taskq_api.app:app --host "$${TASKQ_HOST:-127.0.0.1}" --port "$${TASKQ_PORT:-8000}"
