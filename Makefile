PYTHON ?= python

.DEFAULT_GOAL := help

.PHONY: help install lint test run-api run-worker run-dashboard migrate verify-migrations load-test

help: ## Show this help message
	@grep -E '^[a-zA-Z_-]+:.*##' $(MAKEFILE_LIST) | awk 'BEGIN {FS = ":.*## "}; {printf "  \033[36m%-20s\033[0m %s\n", $$1, $$2}'

install: ## Install project in editable mode with dev dependencies
	$(PYTHON) -m pip install --upgrade pip
	$(PYTHON) -m pip install -e .[dev]

lint: ## Run Ruff linting and mypy type checking
	ruff check .
	mypy src

test: ## Run tests with coverage report
	pytest --cov=decisionops --cov-report=term-missing

run-api: ## Start the API server with hot-reload
	uvicorn decisionops.main:app --reload --host 0.0.0.0 --port 8000

run-worker: ## Start the Celery optimization worker
	celery -A decisionops.worker.celery_app:celery_app worker --loglevel=INFO --queues=optimization

run-dashboard: ## Start the Streamlit operator dashboard
	streamlit run dashboard/app.py

migrate: ## Apply database migrations
	alembic upgrade head

verify-migrations: ## Verify migrations against a live database
	$(PYTHON) scripts/verify_migrations.py

load-test: ## Run load test against a running stack
	$(PYTHON) scripts/load_test.py
