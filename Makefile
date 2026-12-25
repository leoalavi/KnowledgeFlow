.DEFAULT_GOAL := help
.PHONY: help setup up up-deps down logs demo lint types test test-integration check audit contracts samples

help: ## List the commands
	@grep -E '^[a-z-]+:.*##' $(MAKEFILE_LIST) | awk -F ':.*## ' '{printf "%-18s %s\n", $$1, $$2}'

setup: ## Install dependencies, create .env and install the Git hooks
	uv sync --locked
	@test -f .env || cp .env.example .env
	uv run pre-commit install

up: ## Build and start everything in OrbStack
	docker compose up --build --detach --wait api worker

up-deps: ## Start only DynamoDB Local and the S3/SQS emulator
	docker compose up --detach --wait dynamodb aws

down: ## Stop this project's containers and discard local data
	docker compose down

logs: ## Follow the API and worker logs
	docker compose logs --follow api worker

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

contracts: ## Regenerate the published JSON Schema and OpenAPI documents
	uv run python scripts/export_contracts.py

samples: ## Regenerate the synthetic sample documents
	uv run python scripts/generate_samples.py
