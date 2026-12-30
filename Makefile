.PHONY: traces rehearse demo evaluate speed types test-screens setup up down test-db test test-db-stop lint

setup: ## Create .env with random secrets (never overwrites)
	python3 scripts/create_env.py

up: setup ## Start OnduAI
	chmod -R a+rX plugins infrastructure/postgres # the containers read these as another user
	docker compose up -d --build --wait frontend worker sample-events

demo: ## Run the sample campaign and print the opportunities
	python3 scripts/demo.py

evaluate: test-db ## Measure the labelled sample cases. Writes backend/evaluation/result.json
	cd backend && PYTHONPATH=. uv run python evaluation/run.py

speed: ## Measure how fast the started app answers
	python3 scripts/measure_speed.py

rehearse: ## Walk through the demo in a real browser and save a picture of each step. Run `make up` first
	cd frontend && npm ci && npx playwright install chromium && DEMO=1 npx playwright test

traces: setup ## Start OnduAI with traces, shown at http://localhost:16686. `make up` turns them off again
	TRACES_ENDPOINT=http://jaeger:4318 docker compose --profile traces up -d --build --wait frontend worker sample-events jaeger

down: ## Stop OnduAI and keep its data
	docker compose --profile traces down

test-db: ## Start the throwaway test databases
	docker compose -f compose.test.yaml up -d --wait

test: test-db ## Run every test
	cd backend && uv run pytest -q

test-db-stop: ## Stop the throwaway test databases
	docker compose -f compose.test.yaml down

types: ## Rebuild the dashboard's types after an API change
	cd backend && PYTHONPATH=. uv run python scripts/export_openapi.py
	cd frontend && npm run types

test-screens: ## Test the screens in a real browser. Run `make up` first; it adds sample records to that database
	cd frontend && npm ci && npm test && npx playwright install chromium && npm run e2e

lint: ## Check style and types
	cd frontend && npm ci && npm run lint
	cd backend && uv run ruff format --check . && uv run ruff check . && uv run mypy app
