# Common tasks. `make demo` takes a fresh clone to a running app.
PY ?= python

.PHONY: install install-dev web corpus ingest eval eval-extended test lint serve demo docker data clean

install:
	$(PY) -m pip install -r requirements.txt

install-dev:
	$(PY) -m pip install -r requirements-dev.txt

web:
	cd web && npm ci && npm run build

corpus:
	$(PY) -m assetlens.cli generate
	$(PY) -m assetlens.cli generate --profile extended

ingest:
	$(PY) -m assetlens.cli ingest corpus/extended

eval:
	$(PY) -m assetlens.cli eval

eval-extended:
	$(PY) -m assetlens.cli eval --suite extended

test:
	$(PY) -m pytest -q

lint:
	ruff check assetlens scripts tests

serve:
	$(PY) -m assetlens.cli serve

demo: install web corpus ingest eval eval-extended serve

docker:
	docker compose up --build

data:
	$(PY) scripts/build_data.py
	$(PY) scripts/make_sample_events.py

clean:
	rm -rf var web/dist .pytest_cache
