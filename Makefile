.PHONY: up down logs db-init test lint

up:
	docker compose up -d --build

down:
	docker compose down

logs:
	docker compose logs -f --tail=100

db-init:
	sh scripts/bootstrap-db.sh

test:
	python -m pytest

lint:
	ruff check src tests
