# Задача 3: панель администратора площадки (все tenants — видеть и управлять)

Статус: ПЛАН -> реализация (act одобрен). Файл создан по явной просьбе
«сформируй план и сохрани его в tasks».

Ответ пользователя на вопрос объёма: **Полный v1** — список tenants
(план/статус/лимиты/счётчики/регистрации) + статус suspend/activate, план
free/pro/premium, лимиты, сброс пароля пользователя, impersonate (войти как
админ компании без пароля), аудит-лог. Без hard-delete и без правки
webhook/DID (это в консоли компании через impersonate).

---

## 0. Открытый хвост задачи 2 (идёт первым, движок снова отвечает)

Код гэпов 1-4 закоммичен (fcf7678, дерево чистое), миграции extensions +
call_categories.slug применены на живом томе и в репо, acceptance.sh расширен
до 20 пунктов (13-18 inline), var-скрипты готовы, git-bash полный путь
C:\Program Files\Git\bin\bash.exe (в PATH нет).

Ранбук закрытия (движок отвечает: 14/14 healthy на момент проверки):
1. docker compose -f services/compose.yaml -p scc build app app_snd_trns
   app_summary app_new_call (app_signup уже пересобран и проверен живым
   signup — строка extensions пишется; app_ami — только compose healthcheck
   TCP 5038, recreate подхватит).
2. up -d app app_snd_trns app_summary app_new_call; docker restart
   scc-asterisk (extconfig-строка extensions=>odbc — deploy-time); после
   массового recreate: docker restart scc-app_db (fanout-окно теряет строки
   журнала — правило сессии); ps 14 healthy; calls_dlq=0.
3. П.15: python var/seed_100_transcriptions.py -> docker exec scc-app_summary
   sh -c 'SUMMARY_STUB=1 python /app/app.py --once' -> COUNT=100.
4. П.16: python var/seed_150k_calls.py -> python var/check_calls_150k.py
   (<200 мс).
5. П.17: python var/auto_lead_test.py -> unknown_lead_row (lead,auto),
   known_rows 1.
6. П.18: python var/webhook_sink.py & -> python var/webhook_4post_test.py ->
   sink >=4 + 4x'-> 200' в логе app_new_call.
7. "C:\Program Files\Git\bin\bash.exe" scripts/acceptance.sh -> acc8: 0 FAIL,
   WARN только MANUAL/среда.
8. git add -A && git commit.
MANUAL (по решению, вне сессии): п.3 браузер REGISTER+60с Wake Lock, п.16 PWA,
п.17 цикл без десктопа, п.18 3 промаха на телефоне, п.6.2 LE/STUN/публичный IP.

---

## 1. Цель и границы v1

Отдельная панель администратора площадки: видеть ВСЕ tenants (50 компаний на
одном Asterisk) и управлять ими. Граница v1 (ответ пользователя):
- Видеть: список tenants (план/статус/лимиты/счётчики/регистрации устройств),
  детальная страница tenant-а (пользователи, номера, контакты с типами, DID,
  транки без паролей, очередь+члены, reg_state ps_contacts, realtime-строки
  extensions, журнал последних 50 звонков, webhook маска+флаги).
- Управлять (полный доступ platform_admin, по явному запросу — НЕ «только через
  impersonate»): создание tenant-а (имя/план/лимиты), статус suspended/activate,
  план free/pro/premium, лимиты (max_extensions/max_trunks/monthly_call_limit),
  сброс пароля пользователя, правка webhook-URL/DID/ps_endpoints из панели
  (экраны 2/3/номера — напрямую, не только impersonate), impersonate (войти как
  админ компании без пароля), hard-delete tenant (DELETE tenant_*/ps_*/calls-
  строк + rm recordings/<tenant>), аудит-лог всех действий.
- ВНЕ v1 (осознанно): мониторинг «кто сейчас на линии» (очереди analytics — за
  scope ТЗ §7). API /api/v1/admin (второй заход; панель — web UI, приёмка
  bash/SQL).

Принцип ТЗ §4 сохраняется: ни одно действие панели не вызывает pjsip reload /
dialplan reload / queue reload. Все изменения — строки БД (tenants/users/
admin_audit), которые консоль/воркеры читают на каждый запрос/цикл (realtime
— при звонке).

## 2. Размещение: blueprint в существующем app (выбрано, не новый сервис)

admin_bp в services/app (тот же контейнер, порт 5000, /health не трогаем,
auth-модели-шаблоны уже там). Маршрут /admin, nav-ссылка «Площадка» в
base.html рендерится только при g.platform_admin (сама страница защищена на
бэкенде — не «скрытие ссылки»: не-админ получает 302/пусто, а не пустой
список).

Отклонено: отдельный сервис/порт (как app_pm, удалённый ТЗ §4.1) — дублирование
auth/models/templates + compose/healthcheck/порт наружу; прецедент ТЗ §2:
экраны консоли в app_client, «не новый сервис» (новые сервисы — только
воркеры с собственным циклом).

## 3. Доступ: env-whitelist PLATFORM_ADMIN_EMAILS (выбран) vs seed-пользователь

- PLATFORM_ADMIN_EMAILS в compose env (список через ';'). Логин (auth.py,
  рядом с существующим PLATFORM_ALL) при совпадении email ставит
  session['platform_admin']=True. is_platform_admin() = session flag ИЛИ
  (tenant_id IS NULL AND is_admin=1 AND PLATFORM_ALL). tenant_filter():
  platform_admin -> query без фильтра; обычный -> фильтр tenant_id (поведение
  не меняется); NULL без флага -> false() (защита «нет компании = нет данных»
  остаётся).
- Почему не seed: нет штатного пути создания (signup всегда привязывает
  tenant, старый безкомпанийный /register закрыт), отзыв = SQL, пароль в
  репо. Whitelist: отзыв без SQL (убрать email из .env + recreate app),
  .env уже держит секреты (MARIADB_ROOT_PASSWORD).
- Ограничение: пароль/impersonate по http как вся консоль dev-стенда
  (TLS/LE — MANUAL п.6.2); whitelist в .env виден compose ps env — prod-второй
  заход: таблица platform_admins + хэш (как api_token_hash).
## 4. Модель данных (всё существует — только чтение SQL; одна новая таблица)

Чтение: tenants (id,name,plan,status,created_at,max_extensions,max_trunks,
monthly_call_limit,api_token_hash,api_token_created_at), users
(username/fio/phone/is_admin), tenant_extensions, tenant_contacts (contact_type
тег-строка + source), tenant_did_map, tenant_trunks (пароль маска),
tenant_inbound_config, tenant_webhook (url/token маска + ev_* флаги),
queue_table/queuemember_table, extensions realtime-строки (контекст
<tenant>-inbound), ps_contacts (reg_state/updated_at по id LIKE '<tenant>%'),
calls (idx_calls_tenant_start: счётчик месяца call_start>=YYYY-MM-01,
last_call MAX).

НОВАЯ таблица (миграция 2026-12-22-admin-audit.sql, idempotent CREATE TABLE IF
NOT EXISTS + KEYs; применить на живом томе + файл в services/mariadb/migrations
для свежих томов; initdb не трогаем):
admin_audit (id BIGINT UNSIGNED AUTO_INCREMENT, admin_email VARCHAR(120),
action VARCHAR(40), tenant_id VARCHAR(32), detail TEXT, created_at DATETIME
DEFAULT CURRENT_TIMESTAMP, KEY idx_admin_audit_email (admin_email),
KEY idx_admin_audit_created (created_at)).

Счётчики панели (SQL, все по tenant_id — индексы есть; ps_contacts LIKE
'<tenant>-%' по PK-префиксу — 50 компаний x 2-4 контакта, ок для панели):
users COUNT, extensions COUNT, contacts COUNT (+ по contact_type), did COUNT,
trunks COUNT, queue + members COUNT, calls месяц, last_call MAX,
reg_ok/total (ps_contacts reg_state='Registered' или updated_at>now-60s).

## 5. Маршруты admin_bp (все под platform_admin_required)

- GET  /admin                      - список tenants (поиск name/slug, LIMIT 50
                                      OFFSET, счётчики п.4)
- GET  /admin/tenant/<tid>         - детальная (пользователи/номера/контакты/
                                      DID/транки-маска/очередь/reg_state/
                                      realtime-строки/журнал 50/webhook-маска)
- POST /admin/tenant               - СОЗДАТЬ tenant {name,plan,status,
                                      max_extensions|max_trunks|
                                      monthly_call_limit}        + audit
                                      (platform_admin, полный доступ)
- POST /admin/tenant/<tid>/status  {status: suspended|active}  + audit
                                      (suspend блокирует работу tenant-а:
                                      транскрибация/сводка/аналитика фильтруют
                                      status<>'suspended'; звонки Asterisk -
                                      вне v1, см. §8)
- POST /admin/tenant/<tid>/plan    {plan: free|pro|premium}    + audit
- POST /admin/tenant/<tid>/limits  {max_extensions|max_trunks|
                                      monthly_call_limit}       + audit
- POST /admin/tenant/<tid>/webhook {url|token|ev_*} - правка webhook-URL/токена/
                                      флагов из панели (не только impersonate)
                                      + audit
- POST /admin/tenant/<tid>/did     {did|trunk_endpoint} - правка DID из панели
                                      + audit
- POST /admin/tenant/<tid>/users/<uid>/password {password} - werkzeug
                                      generate_password_hash (из app_signup),
                                      старый хэш не хранится (один валидный)
                                      + audit
- POST /admin/tenant/<tid>/impersonate - сессия: user_id=первый is_admin=1
                                      users tenant-а, tenant_id=tid,
                                      platform_admin снимается (выход из
                                      панели); audit('impersonate', tid,
                                      'as <email>'); redirect / (консоль
                                      компании). Только POST (CSRF как у
                                      остальных POST-экранов консоли).
- POST /admin/tenant/<tid>/delete  - hard-delete tenant (DELETE tenant_*/
                                      ps_*/calls-строк + rm recordings/<tid>)
                                      + audit; platform_admin, confirm-модалка
- GET  /admin/audit                - последние 200 строк (фильтр tenant опц.)

## 6. Приёмка (acceptance.sh п.21-27, bash/SQL/HTTP, до down/up restore п.9)

- 21. Доступ: оператор (не whitelist) GET /admin -> 302/пусто (tenant_filter
      false()); whitelist email -> список COUNT(tenants) всех компаний (76+),
      не 0; nav-ссылка «Площадка» есть/нет по роли.
- 22. suspend: POST status=suspended для pro-tenant со 100 seeded-строками
      транскрибации -> app_snd_trns --once выбирает 0 (фильтр
      status<>'suspended' вживую); activate -> снова N.
- 23. plan premium: tenant с call-строкой category_id=problem -> --once
      выбирает её; строка без problem -> 0 (фильтр premium->problem вживую).
- 24. лимиты: max_extensions=1 у tenant-а с 2 номерами -> POST экрана «+номер»
      отклоняет 3-й (существующая проверка лимита, curl формы -> flash/403);
      monthly_call_limit=0 -> журнал пишется (лимит не режет вставку в v1 —
      ограничение, не FAIL).
- 25. сброс пароля: POST .../password -> login новым паролем 200, старым 401.
- 26. impersonate: POST -> cookie сессии -> GET / показывает имя tenant-а (не
      площадку), audit-строка impersonate есть; /logout -> обратно в панель
      (повторный логин whitelist-ом пересоздаёт сессию панели).
- 27. аудит: SELECT COUNT(*) FROM admin_audit WHERE admin_email='...' = число
      POST-действий из 22-26 (>=5).
- 28. создание tenant: POST /admin/tenant {name,plan,status,max_extensions,
      max_trunks,monthly_call_limit} -> строка tenants (id=slug) создана,
      admin_audit строка tenant:create есть; GET /admin/tenant/<slug> отдаёт
      детальную (пользователей 0, номера 0 ...).
- 29. правка webhook из панели: POST /admin/tenant/<tid>/webhook {url,token,ev_*}
      -> tenant_webhook обновлён (не только через impersonate), audit есть.
- 30. правка DID из панели: POST /admin/tenant/<tid>/did {did,trunk_endpoint}
      -> tenant_did_map обновлён, audit есть.
- 31. hard-delete: POST /admin/tenant/<tid>/delete -> tenants status не меняется
      (строка удалена), tenant_*/ps_*/calls-строк нет, recordings/<tid>
      удалён, admin_audit строка tenant:delete есть; 0 reload.
0 reload: счётчик п.12 (core show reloads пусто после действий 22-31) —
панель пишет только tenants/users/admin_audit (+tenant_webhook/tenant_did_map
для 29-30); realtime читает при звонке.

## 7. Деплой (после ранбука §0, в общий прогон перед acc8)

1. Миграция на живой том: docker exec -i scc-mariadb mariadb ... <
   services/mariadb/migrations/2026-12-22-admin-audit.sql (idempotent).
2. compose: services/app environment += PLATFORM_ADMIN_EMAILS=[EMAIL_1111771E]
   (для приёмки; реальное значение — вне репо, как root-пароль).
3. admin_bp + auth.py is_platform_admin/tenant_filter + admin.html + nav в
   base.html; пересборка образа app; up -d app.
4. Прогон пунктов 21-31 (в acceptance.sh перед финальным ИТОГО, после п.18):
   21-27 (доступ/suspend/plan/лимиты/пароль/impersonate/аудит) + 28 создание
   tenant, 29 webhook из панели, 30 DID из панели, 31 hard-delete.
5. git add -A && git commit (панель + acceptance 21-31 + миграция + compose).

## 8. Риски и ограничения (зафиксировать)

- Движок Docker: на момент плана com.docker.service Stopped, но docker compose
  ps отвечает (14/14 healthy) — рестарт-шторм был переходным; одиночные
  рестарты контейнеров безопасны, массовые — по одному.
- suspend — app-уровень: транскрибация/сводка/аналитика фильтруют
  status<>'suspended'; входящие звонки Asterisk маршрутизирует всё равно
  (tenants.status диалпланом не читается). Блокировка звонков — вне v1.
- Пароль сброса/impersonate по http — dev-стенд (LE — MANUAL п.6.2).
- Whitelist в .env — prod-второй заход (таблица platform_admins + хэш).
- 0 reload гарантировано: панель пишет только tenants/users/admin_audit.
- Не трогаем: Asterisk (вообще), app_ami/app_call/app_db (изоляция уже
  tenant_id), app_new_call (WS-фильтр уже по tenant_id), app_call_out (права
  на номер — экран 3 через impersonate).

## 9. ВНЕ v1 (второй заход, по явному запросу)

/api/v1/admin JSON; platform_admins + хэш вместо whitelist; блокировка звонков
для suspended; «кто на линии» дашборд; аудит в файл.
(В v1 теперь: hard-delete tenant — POST /admin/tenant/<tid>/delete; правка
webhook-URL/DID из панели — POST /admin/tenant/<tid>/webhook и /did; создание
tenant — POST /admin/tenant. Раньше были «вне v1», внесены по явному запросу
«полный доступ platform_admin».)