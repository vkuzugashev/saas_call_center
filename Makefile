# SaaS РјРёРЅРё-РђРўРЎ вЂ” СѓРїСЂР°РІР»РµРЅРёРµ СЃС‚РµРєРѕРј.
#
# Р—Р°РјРµРЅСЏРµС‚ scripts/service_control.py (СѓРґР°Р»С‘РЅ). РўРёРїРёС‡РЅР°СЏ РѕС€РёР±РєР°, РёР·-Р·Р° РєРѕС‚РѕСЂРѕР№
# СѓС‚РёР»РёС‚Р° Рё РїРѕСЏРІРёР»Р°СЃСЊ: `docker restart` РќР• РїРµСЂРµС‡РёС‚С‹РІР°РµС‚ env_file Рё РЅРµ РІС‹РїРѕР»РЅСЏРµС‚
# depends_on вЂ” СЃРµСЂРІРёСЃ РїРѕРґРЅРёРјР°РµС‚СЃСЏ СЃРѕ СЃС‚Р°СЂС‹Рј РѕРєСЂСѓР¶РµРЅРёРµРј Рё Р±РµР· РѕР¶РёРґР°РЅРёСЏ Р‘Р”.
# Р—РґРµСЃСЊ РІСЃРµ РїСѓС‚Рё РёРґСѓС‚ С‡РµСЂРµР· docker compose.

COMPOSE      ?= docker compose
COMPOSE_FILE ?= services/compose.yaml
PROJECT      ?= scc

.PHONY: help up down restart ps logs health test-ami pull build clean \
        env db-shell ami-console reload-check acceptance \
        check-schema test check-templates check-sql test-signup-db

help: ## РїРѕРєР°Р·Р°С‚СЊ СЌС‚РѕС‚ СЃРїРёСЃРѕРє
	@grep -E '^[a-zA-Z_-]+:.*?## .*$$' $(MAKEFILE_LIST) | \
	awk 'BEGIN {FS = ":.*?## "}; {printf "  \033[36m%-16s\033[0m %s\n", $$1, $$2}'

env: ## СЃРѕР·РґР°С‚СЊ services/.env Рё etc/odbc.ini РёР· РїСЂРёРјРµСЂРѕРІ + РїРѕРґСЃС‚Р°РІРёС‚СЊ РїР°СЂРѕР»СЊ
	@test -f services/.env || (cp services/.env.example services/.env && \
		echo 'СЃРѕР·РґР°РЅ services/.env вЂ” Р·Р°РїРѕР»РЅРёС‚Рµ РїР°СЂРѕР»Рё РїРµСЂРµРґ up')
	@test -f services/asterisk/etc/odbc.ini || (cp services/asterisk/etc/odbc.ini.example \
		services/asterisk/etc/odbc.ini && \
		echo 'СЃРѕР·РґР°РЅ services/asterisk/etc/odbc.ini вЂ” РїРѕРґСЃС‚Р°РІСЊС‚Рµ РїР°СЂРѕР»СЊ РёР· services/.env')
	@echo 'РїСЂРѕРІРµСЂРєР°: РѕР±Р° С„Р°Р№Р»Р° СЃСѓС‰РµСЃС‚РІСѓСЋС‚'

up: env ## РїРѕРґРЅСЏС‚СЊ СЃС‚РµРє (build РїСЂРё РїРµСЂРІРѕРј Р·Р°РїСѓСЃРєРµ)
	$(COMPOSE) -f $(COMPOSE_FILE) -p $(PROJECT) up -d --build


down: ## РѕСЃС‚Р°РЅРѕРІРёС‚СЊ Рё СѓРґР°Р»РёС‚СЊ РєРѕРЅС‚РµР№РЅРµСЂС‹ (С‚РѕРјР° РѕСЃС‚Р°СЋС‚СЃСЏ)
	$(COMPOSE) -f $(COMPOSE_FILE) -p $(PROJECT) down

restart: ## РїРµСЂРµР·Р°РїСѓСЃРє СЃРµСЂРІРёСЃРѕРІ РЎ РџР•Р Р•Р§РРўРљРћР™ env_file Рё СЃ depends_on
	$(COMPOSE) -f $(COMPOSE_FILE) -p $(PROJECT) up -d --force-recreate $(SERVICE)

ps: ## СЃРѕСЃС‚РѕСЏРЅРёРµ РєРѕРЅС‚РµР№РЅРµСЂРѕРІ Рё results of healthchecks
	$(COMPOSE) -f $(COMPOSE_FILE) -p $(PROJECT) ps

logs: ## Р»РѕРіРё СЃРµСЂРІРёСЃР°: make logs SERVICE=app_ami
	$(COMPOSE) -f $(COMPOSE_FILE) -p $(PROJECT) logs -f --tail=200 $(SERVICE)

health: ## СЃРѕСЃС‚РѕСЏРЅРёРµ СЃРµСЂРІРёСЃРѕРІ РёР· /health (РЅРµ РёР· docker ps)
	@curl -s http://localhost:5000/health || \
	 echo 'app_client РЅРµ РѕС‚РІРµС‡Р°РµС‚ РЅР° :5000'

test-ami: ## Р¶РёРІ Р»Рё AMI-РєР°РЅР°Р» (РіР»Р°РІРЅС‹Р№ РїСЂРёР·РЅР°Рє, С‡С‚Рѕ app_ami Р±РµСЃРїРѕР»РµР·РµРЅ)
	docker exec scc-asterisk asterisk -rx "manager show users"

db-shell: ## РєРѕРЅСЃРѕР»СЊ MariaDB
	docker exec -it scc-mariadb mariadb -uroot -p$$MARIADB_ROOT_PASSWORD call_center

# В«core show reloadsВ» РІ CLI Asterisk 22 РќР• РЎРЈР©Р•РЎРўР’РЈР•Рў (В«No such commandВ»,
# РїСЂРѕРІРµСЂРµРЅРѕ Р¶РёРІС‹Рј CLI). РџСЂРµР¶РЅСЏСЏ С†РµР»СЊ РїРѕСЌС‚РѕРјСѓ РІСЃРµРіРґР° РїРµС‡Р°С‚Р°Р»Р° РѕС€РёР±РєСѓ Рё РЅРёС‡РµРіРѕ РЅРµ
# РїРѕРєР°Р·С‹РІР°Р»Р°. Р”РѕСЃС‚РѕРІРµСЂРЅС‹Р№ РёСЃС‚РѕС‡РЅРёРє вЂ” AMI-СЃРѕР±С‹С‚РёРµ Reload: РµРіРѕ Р»РѕРІРёС‚ app_ami,
# СЃС‡РёС‚Р°РµС‚ Рё РїСѓР±Р»РёРєСѓРµС‚ РІ heartbeat. Grep РїРѕ Р»РѕРіСѓ РЅРµ РіРѕРґРёС‚СЃСЏ: logger.conf РїРёС€РµС‚
# С‚РѕР»СЊРєРѕ notice,warning,error, Р° СЃС‚СЂРѕРєРё В«Reloading ... succeededВ» РёРґСѓС‚ РІ verbose.
# РўРѕС‚ Р¶Рµ СЃС‡С‘С‚С‡РёРє С‡РёС‚Р°РµС‚ scripts/acceptance.sh, РїСѓРЅРєС‚ 12.
reload-check: ## РїСЂРёС‘РјРєР° РўР— Рї.12: СЃРєРѕР»СЊРєРѕ reload СЃР»СѓС‡РёР»РѕСЃСЊ Р·Р° РІСЂРµРјСЏ СЂР°Р±РѕС‚С‹
	@echo "scc:health:app_ami (РїРѕР»Рµ reloads вЂ” С‡РёСЃР»Рѕ reload СЃ РјРѕРјРµРЅС‚Р° СЃС‚Р°СЂС‚Р°):"
	@docker exec scc-redis redis-cli get scc:health:app_ami || \
	 echo 'heartbeat app_ami РЅРµ РЅР°Р№РґРµРЅ вЂ” СЃРµСЂРІРёСЃ РЅРµ РїРёС€РµС‚ СЃС‚Р°С‚СѓСЃ'

check-schema: ## РјРѕРґРµР»Рё app_client РїСЂРѕС‚РёРІ СЃС…РµРјС‹ initdb (Р±РµР· Docker, Р»РѕРєР°Р»СЊРЅРѕ)
	python tests/helpers/check_schema.py

test: ## СЃС‚Р°С‚РёРєР°: Р»РѕРіРёРєР° app_signup/app_ami + РіРµР№С‚С‹ РїРѕ СЌРєСЂР°РЅР°Рј РєРѕРЅСЃРѕР»Рё (Р±РµР· Docker)
	python tests/helpers/test_logic.py

check-templates: ## СЃРёРЅС‚Р°РєСЃРёСЃ Jinja2-С€Р°Р±Р»РѕРЅРѕРІ РєРѕРЅСЃРѕР»Рё Рё signup (Р±РµР· Flask)
	python tests/helpers/check_templates.py

check-sql: ## initdb + РјРёРіСЂР°С†РёСЏ РЅР° Р Р•РђР›Р¬РќРћР™ MariaDB (РѕР±СЂР°Р· Р±РµСЂС‘С‚СЃСЏ Р»РѕРєР°Р»СЊРЅРѕ)
	bash scripts/check_sql.sh

test-signup-db: ## app_signup.provision() РїСЂРѕС‚РёРІ Р¶РёРІРѕР№ СЃС…РµРјС‹ (РЅСѓР¶РµРЅ check-sql СЃ -p 3307)
	python tests/helpers/test_signup_db.py

certs: ## СЃР°РјРѕРїРѕРґРїРёСЃР°РЅРЅС‹Р№ СЃРµСЂС‚РёС„РёРєР°С‚ РґР»СЏ Р»РѕРєР°Р»СЊРЅРѕРіРѕ WebRTC (РЅРµ РґР»СЏ РїСЂРѕРґР°)
	bash scripts/gen_dev_cert.sh

acceptance: ## РїСЂРѕРіРЅР°С‚СЊ С‡РµРє-Р»РёСЃС‚ РїСЂРёС‘РјРєРё
	bash scripts/acceptance.sh

test-unit: ## pytest unit-тесты консоли (нужна MariaDB)
	py -3 -m pytest tests/unit -v

test-asterisk: ## интеграционные тесты звонков Asterisk (нужен стек make up)
	py -3 -m pytest tests/asterisk -v -m asterisk

bench-calls: ## нагрузочный тест одновременных звонков (нужен стек make up)
	py -3 tests/bench/bench_concurrent_calls.py



clean: ## СѓРґР°Р»РёС‚СЊ СЃС‚РµРє Р’РњР•РЎРўР• РЎ РўРћРњРђРњР (РґР°РЅРЅС‹Рµ Р·РІРѕРЅРєРѕРІ Рё Р·Р°РїРёСЃРё)
	$(COMPOSE) -f $(COMPOSE_FILE) -p $(PROJECT) down -v

