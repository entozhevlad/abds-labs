export AIRFLOW_UID ?= $(shell id -u)

COMPOSE = docker compose --env-file .env.local
CLUSTER_RUN = $(COMPOSE) run --rm --no-deps -v "$(CURDIR):/workspace" -w /workspace app
CLUSTER_PYTHON = $(CLUSTER_RUN) /service/.venv/bin/python
UV ?= uv
ifneq ($(shell command -v $(UV) 2>/dev/null),)
PYTHON = $(UV) run --locked python
else
PYTHON = $(COMPOSE) run --rm --no-deps --build -v "$(CURDIR):/workspace" -w /workspace -e UV_PROJECT_ENVIRONMENT=/service/.venv app uv run --locked --no-sync python
endif
.DEFAULT_GOAL := run
.PHONY: run rund services stop clean gen schema kafka-schema load setup teardown streamer-start streamer-stop test check lint format mypy airflow-wait airflow-logs demo-orphan demo-fix

# Runs all services in detached mode.
run: | .env airflow-logs
	$(COMPOSE) up -d --build --wait

# Runs all services without detached mode (for debugging).
rund: | .env airflow-logs
	$(COMPOSE) up --build

# The course workflow also invokes Docker Compose without --env-file.
.env:
	@test -L .env || ln -s .env.local .env

# Shows all service statuses.
services:
	$(COMPOSE) ps

# Stops all running services.
stop:
	$(COMPOSE) --profile stream down

# Removes containers, networks and any Docker-managed volumes.
clean:
	$(COMPOSE) --profile stream down -v

gen:
	$(PYTHON) -m app.manage gen
schema:
	$(PYTHON) -m app.manage schema
kafka-schema:
	$(CLUSTER_PYTHON) -m app.manage kafka-schema
load:
	$(PYTHON) -m app.manage load
setup:
	$(CLUSTER_PYTHON) -m app.manage setup
teardown:
	$(COMPOSE) --profile stream stop streamer
	$(CLUSTER_PYTHON) -m app.manage teardown
	$(COMPOSE) exec -T energosbyt_keeper1 sh -s < scripts/clean-keeper.sh
streamer-start:
	$(COMPOSE) up -d --no-deps --no-build streamer
streamer-stop:
	$(COMPOSE) --profile stream stop streamer
	$(CLUSTER_PYTHON) -m app.manage drain
airflow-logs:
	test -n "$$VOLUME_DIR" || . ./.env.local; mkdir -p "$$VOLUME_DIR/airflow-logs"
airflow-wait: | airflow-logs
	$(COMPOSE) up -d --wait --no-recreate energosbyt_airflow
demo-orphan:
	$(PYTHON) -m app.manage demo-orphan
demo-fix:
	$(PYTHON) -m app.manage demo-fix
test:
	$(PYTHON) -m pytest -q tests/unit
check: test
	$(CLUSTER_RUN) env CHECK_APP_HOST=app /service/.venv/bin/python \
		-m pytest -q tests/integration
lint:
	$(PYTHON) -m ruff check app tests dags
	$(PYTHON) -m ruff format --check app tests dags
format:
	$(PYTHON) -m ruff format app tests dags
	$(PYTHON) -m ruff check --fix app tests dags
	$(PYTHON) -m ruff format app tests dags
mypy:
	$(PYTHON) -m mypy
