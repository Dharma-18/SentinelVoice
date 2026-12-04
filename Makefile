.PHONY: install test bench run docker-build docker-run

install:
	python3 -m venv .venv
	.venv/bin/pip install -r requirements.txt
	cd frontend && npm install && npm run build

test:
	.venv/bin/pytest tests/ -v

bench:
	.venv/bin/python -m src.benchmarks --mode all --calls 500 --turns 6 --concurrency 8

run:
	.venv/bin/uvicorn src.api.app:app --host 127.0.0.1 --port 8000

docker-build:
	docker build -t sentinelvoice .

docker-run:
	docker run -p 8000:8000 sentinelvoice
