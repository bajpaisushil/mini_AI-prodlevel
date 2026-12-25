.PHONY: help install run demo dev test check gate

help:            ## Show this list
	@grep -E '^[a-z]+: *##' $(MAKEFILE_LIST) | sed 's/: *## */|/' | column -t -s '|'

install:         ## Install everything, build the web interface, download the models and load the sample documents
	uv sync
	cd web && npm ci && npm run build
	uv run lab setup

run:             ## Start the API and the web interface on http://127.0.0.1:8000
	uv run lab serve

demo:            ## Show the web interface with recorded answers on http://127.0.0.1:4173. Needs only Node.js
	cd web && npm ci && npm run build:demo && npm run preview:demo

dev:             ## Like run, with automatic reload; the interface is then on http://localhost:5173
	uv run lab serve --reload & cd web && npm run dev

test:            ## Run all tests. They use a scripted model, so Ollama is not needed
	uv run pytest -n auto
	cd web && npm test

check:           ## Formatting, lint rules, types and the dependency rules between modules
	uv run ruff format --check .
	uv run ruff check .
	uv run mypy
	uv run lint-imports
	cd web && npm run typecheck

gate:            ## Compare the default pipeline with the saved baseline, and fail if it got worse
	uv run lab eval gate
