FROM rabbitmq:4.0.7-alpine

# Management-плагин включён НЕ «для удобства»: services/compose.yaml маппит
# 15672 с комментарием «management — нужен для /health», а
# app/pages/health.py::_probe_rabbitmq опрашивает /api/overview. В официальном
# образе плагин поставляется, но выключен, поэтому порт nobody listen ->
# «Connection refused» -> /health помечает здоровый брокер как degraded.
# Ложная тревога в мониторинге хуже отсутствия мониторинга: пункты 10 и 12
# приёмки читают именно /health и перестают ему верить.
# --offline: не тянет зависимости с публичных реестров при сборке.
RUN rabbitmq-plugins enable --offline rabbitmq_management

# x-consistent-hash exchange: события одного звонка (routing key = uniqueid)
# всегда попадают в одну очередь app_call — реплики app_call получают порядок
# событий звонка, какой был в Asterisk. Без этого Hangup обогнывал DialBegin
# и в calls улетали «пустые» звонки (caller/tenant null -> calls_dlq).
RUN rabbitmq-plugins enable --offline rabbitmq_consistent_hash_exchange

# Открытие портов
EXPOSE 5672
EXPOSE 15672

# Запуск RabbitMQ
CMD ["rabbitmq-server"]
