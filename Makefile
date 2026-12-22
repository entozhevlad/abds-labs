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
.PHONY: run rund services stop clean gen schema kafka-schema load setup teardown streamer-start streamer-stop test check lint format mypy

# Runs all services in detached mode.
run: | .env
	$(COMPOSE) up -d --build --wait

# Runs all services without detached mode (for debugging).
rund: | .env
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
test:
	$(PYTHON) -m pytest -q tests/unit
check: test
	$(CLUSTER_RUN) env CHECK_APP_HOST=app /service/.venv/bin/python \
		-m pytest -q tests/integration
lint:
	$(PYTHON) -m ruff check app tests
	$(PYTHON) -m ruff format --check app tests
format:
	$(PYTHON) -m ruff format app tests
	$(PYTHON) -m ruff check --fix app tests
	$(PYTHON) -m ruff format app tests
mypy:
	$(PYTHON) -m mypy
