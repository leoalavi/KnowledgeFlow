.DEFAULT_GOAL := help
.PHONY: help setup up up-deps down reset logs metrics dead-letters replay api-key demo lint types test test-integration check audit contracts samples load-test crash-test

help: ## List the commands
	@grep -E '^[a-z-]+:.*##' $(MAKEFILE_LIST) | awk -F ':.*## ' '{printf "%-18s %s\n", $$1, $$2}'

setup: ## Install dependencies, create .env and install the Git hooks
	uv sync --locked
	@test -f .env || cp .env.example .env
	uv run pre-commit install

up: ## Build and start everything in OrbStack
	docker compose up --build --detach --wait api worker

up-deps: ## Start only the database, storage and queue, with the event bridge
	docker compose up --build --detach --wait dynamodb s3 sqs events

down: ## Stop this project's containers and keep the data
	docker compose down

reset: ## Stop the containers and DELETE all local data of this project
	docker compose down --volumes

logs: ## Follow the API and worker logs
	docker compose logs --follow api worker

metrics: ## Summarise the metrics in the logs and show the queue depths
	docker compose logs --no-color --no-log-prefix api worker | uv run --env-file .env python -m knowledgeflow.local.report

dead-letters: ## List the messages in the dead-letter queue
	uv run --env-file .env python -m knowledgeflow.ops.dead_letters list

replay: ## Retry the jobs in the dead-letter queue
	uv run --env-file .env python -m knowledgeflow.ops.dead_letters replay

api-key: ## Create an API key: make api-key CLIENT=my-client
	@uv run python -m knowledgeflow.ops.api_keys $(CLIENT)

demo: ## Run the end-to-end example against the running stack
	uv run python examples/sylla_ingestion.py

lint: ## Check style and common security mistakes
	uv run ruff check .
	uv run ruff format --check .

types: ## Type-check the package
	uv run mypy

test: ## Run the unit tests (no containers needed)
	uv run pytest -m "not integration"

test-integration: up-deps ## Run the integration tests against the local containers
	uv run --env-file .env pytest -m integration

check: lint types test test-integration ## Run every check

# Accepted for development tools only, see SECURITY.md.
DEV_AUDIT_EXCEPTIONS := --ignore-vuln GHSA-rr9w-vmjp-9cg9
AUDIT_EXPORT := uv export --quiet --locked --no-emit-project --format requirements-txt
AUDIT := uv run pip-audit --strict --require-hashes --disable-pip -r /dev/stdin

audit: ## Scan the locked dependencies for known vulnerabilities
	$(AUDIT_EXPORT) --no-dev | $(AUDIT)
	$(AUDIT_EXPORT) | $(AUDIT) $(DEV_AUDIT_EXCEPTIONS)

load-test: ## Measure throughput and latency in a separate, temporary stack
	uv run python -m scripts.load_test

crash-test: ## Kill workers during processing in a separate, temporary stack
	uv run python -m scripts.crash_test

contracts: ## Regenerate the published JSON Schema and OpenAPI documents
	uv run python scripts/export_contracts.py

samples: ## Regenerate the synthetic sample documents
	uv run python scripts/generate_samples.py
