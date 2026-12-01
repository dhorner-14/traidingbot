# Atajos (WP-23). En Windows sin make: start-demo.bat (demo) o start-bot.bat (bot real).
.PHONY: demo start test build lint

demo:            ## demo sin claves, sin MEXC y sin Ollama → http://127.0.0.1:8000
	DEMO_MODE=1 ./scripts/start.sh

start:           ## bot Paper real (necesita .env y Ollama)
	./scripts/start.sh

test:            ## pruebas del backend y del frontend
	cd backend && ../.venv/bin/python -m pytest -q
	cd frontend && npm test

build:
	cd frontend && npm run build

lint:
	.venv/bin/python -m ruff check backend/app backend/tests scripts
	cd backend && ../.venv/bin/python -m mypy app --ignore-missing-imports
