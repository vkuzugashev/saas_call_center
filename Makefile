# SaaS мини-АТС — управление стеком.
#
# Заменяет scripts/service_control.py (удалён). Типичная ошибка, из-за которой
# утилита и появилась: `docker restart` НЕ перечитывает env_file и не выполняет
# depends_on — сервис поднимается со старым окружением и без ожидания БД.
# Здесь все пути идут через docker compose.

COMPOSE      ?= docker compose
COMPOSE_FILE ?= services/compose.yaml
PROJECT      ?= scc

.PHONY: help up down restart ps logs health test-ami pull build clean \
        env db-shell ami-console reload-check acceptance \
        check-schema test check-templates check-sql test-signup-db

help: ## показать этот список
	@grep -E '^[a-zA-Z_-]+:.*?## .*$$' $(MAKEFILE_LIST) | \
	awk 'BEGIN {FS = ":.*?## "}; {printf "  \033[36m%-16s\033[0m %s\n", $$1, $$2}'

env: ## создать services/.env и etc/odbc.ini из примеров + подставить пароль
	@test -f services/.env || (cp services/.env.example services/.env && \
		echo 'создан services/.env — заполните пароли перед up')
	@test -f services/asterisk/etc/odbc.ini || (cp services/asterisk/etc/odbc.ini.example \
		services/asterisk/etc/odbc.ini && \
		echo 'создан services/asterisk/etc/odbc.ini — подставьте пароль из services/.env')
	@echo 'проверка: оба файла существуют'

up: env ## поднять стек (build при первом запуске)
	$(COMPOSE) -f $(COMPOSE_FILE) -p $(PROJECT) up -d --build


down: ## остановить и удалить контейнеры (тома остаются)
	$(COMPOSE) -f $(COMPOSE_FILE) -p $(PROJECT) down

restart: ## перезапуск сервисов С ПЕРЕЧИТКОЙ env_file и с depends_on
	$(COMPOSE) -f $(COMPOSE_FILE) -p $(PROJECT) up -d --force-recreate $(SERVICE)

ps: ## состояние контейнеров и results of healthchecks
	$(COMPOSE) -f $(COMPOSE_FILE) -p $(PROJECT) ps

logs: ## логи сервиса: make logs SERVICE=app_ami
	$(COMPOSE) -f $(COMPOSE_FILE) -p $(PROJECT) logs -f --tail=200 $(SERVICE)

health: ## состояние сервисов из /health (не из docker ps)
	@curl -s http://localhost:5000/health || \
	 echo 'app_client не отвечает на :5000'

test-ami: ## жив ли AMI-канал (главный признак, что app_ami бесполезен)
	docker exec scc-asterisk asterisk -rx "manager show users"

db-shell: ## консоль MariaDB
	docker exec -it scc-mariadb mariadb -uroot -p$$MARIADB_ROOT_PASSWORD call_center

# «core show reloads» в CLI Asterisk 22 НЕ СУЩЕСТВУЕТ («No such command»,
# проверено живым CLI). Прежняя цель поэтому всегда печатала ошибку и ничего не
# показывала. Достоверный источник — AMI-событие Reload: его ловит app_ami,
# считает и публикует в heartbeat. Grep по логу не годится: logger.conf пишет
# только notice,warning,error, а строки «Reloading ... succeeded» идут в verbose.
# Тот же счётчик читает scripts/acceptance.sh, пункт 12.
reload-check: ## приёмка ТЗ п.12: сколько reload случилось за время работы
	@echo "scc:health:app_ami (поле reloads — число reload с момента старта):"
	@docker exec scc-redis redis-cli get scc:health:app_ami || \
	 echo 'heartbeat app_ami не найден — сервис не пишет статус'

check-schema: ## модели app_client против схемы initdb (без Docker, локально)
	python scripts/check_schema.py

test: ## статика: логика app_signup/app_ami + гейты по экранам консоли (без Docker)
	python scripts/test_logic.py

check-templates: ## синтаксис Jinja2-шаблонов консоли и signup (без Flask)
	python scripts/check_templates.py

check-sql: ## initdb + миграция на РЕАЛЬНОЙ MariaDB (образ берётся локально)
	bash scripts/check_sql.sh

test-signup-db: ## app_signup.provision() против живой схемы (нужен check-sql с -p 3307)
	python scripts/test_signup_db.py

certs: ## самоподписанный сертификат для локального WebRTC (не для прода)
	bash scripts/gen_dev_cert.sh

acceptance: ## прогнать чек-лист приёмки
	bash scripts/acceptance.sh


clean: ## удалить стек ВМЕСТЕ С ТОМАМИ (данные звонков и записи)
	$(COMPOSE) -f $(COMPOSE_FILE) -p $(PROJECT) down -v
