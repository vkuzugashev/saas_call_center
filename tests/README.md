# tests/ — все тесты и вспомогательные скрипты тестирования
#
# unit/       — pytest-тесты консоли (журнал звонков, пользователи).
#               Запуск: py -3 -m pytest tests/unit -v
#               Нужна поднятая MariaDB (scc-mariadb); данные пишутся в
#               тестовый tenant 'zzz-test-t' и убираются после прогона.
# asterisk/   — интеграционные тесты звонков Asterisk (маркер asterisk).
#               Запуск: py -3 -m pytest tests/asterisk -v -m asterisk
#               Нужен поднятый стек (make up): AMI, originate, строка в calls.
# bench/      — нагрузочные прогоны.
#               bench_concurrent_calls.py — одновременные звонки через конвейер
#               (RabbitMQ events -> app_call -> app_db -> calls): RPS, p95,
#               потери, calls_dlq. Запуск: py -3 tests/bench/bench_concurrent_calls.py
# helpers/    — служебные check/smoke/seed/accept-скрипты (перенесены из var/
#               и scripts/), пути в scripts/acceptance.sh и Makefile обновлены.
#   helpers/ami/      — AMI/webhook-утилиты (ami_probe, raw_ami, webhook_sink, ...)
#   helpers/webphone/ — живые webphone-проверки (verify_live, dbg_wp)
#   helpers/data/     — сиды и данные (seed_150k_calls, backfill_call_end.sql, ...)
#
# Одноразовые патчи/миграции (fix_*.py, apply_*.py, _patch_*.py) остались в var/
# — это не тесты. Логи прогонов (*.txt) тоже остаются в var/.
