.PHONY: up down logs db-init test lint backup restore deploy-prod verify-prod monitor-prod seed-dev

up:
	docker compose up -d --build

seed-dev:
	sh scripts/seed-dev.sh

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

backup:
	sh scripts/backup-db.sh

restore:
	@test -n "$(BACKUP)" || (echo "Set BACKUP=/path/to/file.dump" >&2; exit 2)
	SATORI_CONFIRM_RESTORE="$${SATORI_CONFIRM_RESTORE:-}" sh scripts/restore-db.sh "$(BACKUP)"

deploy-prod:
	sh scripts/deploy-production.sh

verify-prod:
	sh scripts/verify-production-compose.sh

monitor-prod:
	sh scripts/monitor-production.sh
