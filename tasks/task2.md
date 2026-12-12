Техническое задание: SaaS мини-АТС "50 компаний на одном Asterisk"

Версия 3.0 (финальная). Все правки учтены: app_pm удалён, service_control.py удалён, PJSIP / extensions / queues / voicemail — Realtime в БД, звонки в браузере (WebRTC, Android-only PWA), транскрибация и суммаризация — отдельные воркеры, ведение контактов (лид/контакт/контрагент) с авто-лидом и CSV + API с JWT, исходящий webhook о звонках, мобильный доступ — 3 экрана + PWA + Wake Lock, без нативного приложения и push.

1. Цель

Один инстанс Asterisk обслуживает 50 компаний-клиентов. Каждая компания через web-консоль (и Android-PWA): ведёт внутренние номера, приветствие/очередь для входящих, подключает свои транки (из списка провайдеров), ведёт контакты (лид / контакт / контрагент — новый номер сам становится лидом), видит все звонки по контакту, пропущенные регистрируются и видны, выгружает контакты и звонки в CSV и через API (JWT), получает исходящий webhook о звонках (начало / конец / пропущенный / новый лид), слушает записи, отчёты по менеджерам, транскрибация и сводка. Звонки — прямо в браузере (WebRTC), Android; без программ на компьютере и телефоне.

Принцип (единственное условие, при котором app_pm и service_control.py удалены, а не "не вызываются"): ни одна операция клиента (номер, транк, приветствие, очередь, DID, загрузка контактов) не вызывает pjsip reload / dialplan reload / queue reload. Один reload в приёмке п.12 = не сдали.

Граница продукта (одна строка, не "потом"): АТС с контактами-типами и webhook-ом. Не CRM: contact_type — тег в строке контакта, не лид-сущность; воронки, стадии, сделки, конверсия, задачи "Перезвонить" (как сущность) — за scope, строка в п.13, не "неделя 7".

2. Что уже есть и не переделывается

Ядро saas_call_center (README) остаётся; расширение — только по списку ниже.

Компонент	Что делает	Что добавляем (и только это)
app_ami	AMI → RabbitMQ, фильтр начало/конец/запись	tenant_id из Context события по tenant_context_map; не из Channel
app_call	события → Redis → очередь calls	ничего
app_db	очередь calls → calls	tenant_id (без него — отклонить, не молча в system)
app_new_call	очередь → WebSocket	фильтр по tenant_id из сессии (бэкенд, не JS); + 2 webhook-ручки (Правка Г, п.9.4)
app_snd_trns	запись → Yandex Speech → transcription_id	фильтр "транскрибировать ли" — 3 строки по плану tenant
app_rcv_trns	опрос статуса → transcription+dialog	кладёт в call_transcriptions, не в calls
app_client	web-консоль	4 экрана (п.7) + 3 API-ручки (п.10) + /health (п.4.4)
app_signup	—	новый (неделя 3, п.6.1)
app_call_out	—	новый (неделя 5, click-to-call, разрыв 5)
app_pm / service_control.py	порт 8888, build/start/stop/reload	удалены целиком (п.4)

Ни один существующий сервис не получает новой ответственности. Новое — новые сервисы (app_signup, app_call_out), таблицы, миграции, compose-файл, 3 ручки в app_client (не новый сервис).

3. Изоляция (неделя 1 — до первой регистрации, иначе утечка записей)
ALTER TABLE calls ADD COLUMN tenant_id VARCHAR(32) NOT NULL DEFAULT 'system'. Партиционирование calls по tenant_id (или месяцу) при создании таблицы, не после: 5000 строк/день → 1.8 млн/год, ALTER задним числом = час простоя.
tenants (id, name, plan, status, created_at, max_extensions, max_trunks, monthly_call_limit, api_token_hash, api_token_created_at — Правка Е).
tenant_context_map (context → tenant_id), две колонки, при регистрации.
app_ami: tenant_id из поля Context события Newchannel, не из Channel. Пустой Context в первых 5 событиях = endpoint без context= → изоляция сломана молча. Проверка до регистрации первой компании.
app_db: нет tenant_id в теле → отклонить.
app_new_call: WebSocket-фильтр по tenant_id сессии, бэкенд.
Записи — не общая папка: /var/spool/asterisk/recordings/<tenant_id>/<call_id>.wav. Отдача — проверка tenant_id сессии против строки в calls (152-ФЗ, не "фильтр на фронте").
п.1: две компании, звонок у одной — вторая не видит ни события, ни строки calls, ни файла. SQL-запросом.
4. Удаление app_pm и service_control.py
4.1. Удаляется целиком
app_pm.py (код, сервис, под, порт 8888).
service_control.py — файла нет в репозитории: git ls-files | grep service_control — пусто (п.11). Не "не вызывается".
Команды start app_ami / stop app_db — не переходят никуда. "Починить один сервис" = docker compose restart app_ami.
4.2. Замена — 3 строки Makefile, не утилита
Копировать
build:  docker compose build
up:     docker compose up -d
down:   docker compose down

build all — единственное, что осталось от утилиты (compose build).

4.3. docker-compose.yml — 11 сервисов, у каждого три блока

restart: unless-stopped + healthcheck (проверяет работу, не процесс) + depends_on condition: service_healthy (у всех 11, не у половины; start_period: 40s).

Сервис	healthcheck — что	не что
app_ami	TCP к AMI-порту Asterisk (5038)	curl localhost / "процесс жив"
app_db	SELECT 1	—
app_snd_trns	реальный запрос к Yandex Speech	"процесс жив"
app_rcv_trns / app_summary	чтение очереди calls	—
app_client	GET /health	—
rabbitmq / mariadb / redis / asterisk / app_call / app_new_call / app_signup / app_call_out	свой рабочий путь	—

Главный риск замены: restart поднимает упавший контейнер, не живой-но-неработающий (app_ami висит, AMI отвалился; app_snd_trns жив, Speech отвечает 503). app_pm это ловил. Compose без healthcheck — не ловит; с healthcheck-ом — ловит, но только если healthcheck проверяет работу (TCP 5038 / запрос Speech / чтение очереди), не ps. app_ami healthcheck = curl localhost:8088 = "процесс жив" = ровно та же дыра, что без app_pm, только с YAML. Две строки в compose — единственная причина, по которой замена не делает хуже.

Порядок старта — потерянные звонки, не "порядок": depends_on: mariadb: service_healthy у всех 11. Без него app_ami стартует до RabbitMQ → 30 сек событий в никуда; app_db позже → не читает очередь. Healthcheck MariaDB — mysqladmin ping, не SELECT 1. Проверка до кода: compose down && compose up -d — в логах app_ami ни одной попытки AMI-подключения до mariadb healthy. Есть — первый звонок после каждого деплоя теряется.

4.4. /health — в app_client, не новый сервис

app_pm делал подъём (compose) и "проверяет статус" (compose этого не умеет — перезапускает, но не говорит). Одна ручка GET /health → {"app_ami":"ok",...} — каждый сервис пишет статус в Redis (уже есть). Compose ручку не опрашивает — она для внешнего cron curl / Grafana (не сервис). Без неё о вставших транскрибациях узнаёте от клиента в пятницу вечером.

4.5. Приёмка (п.9, п.10)
п.9: docker compose down && up -d — все 11 healthy за < 90 сек (docker compose ps — healthy у 11).
п.10: docker compose kill app_ami → compose поднял за < 60 сек и /health = app_ami: "degraded", не "ok". ok — healthcheck врёт (процесс, не AMI) — не принимаем.
5. Realtime: что в БД, что файлом — и почему утилита умирает
5.1. В БД (динамический realtime — reload не нужен → утилита не нужна)

extconfig.conf — 10 строк: ps_endpoints/auths/aors/domainaliases/endpointid_ips/contacts => odbc,asterisk (6) + extensions => odbc,asterisk + queues => odbc,asterisk + queue_members => odbc,asterisk + voicemail => odbc,asterisk. + sorcery.conf для PJSIP (6 строк, DSN менять).

Очереди — динамический realtime: "определения и список агентов перезагружаются из БД при каждом звонке в очередь; изменения вступают в силу сразу, без перезагрузки".

Ловушка: очередь в файле и в БД → используется файл. Значит queues.conf — только [general], ноль клиентских очередей (все 50 — в queue_table). п.5: queue show acme-queue берёт из БД, не из файла. Хоть одна очередь в файле → queue reload вернётся → утилита вернётся. Не принимаем.

5.2. Файлом (граница, не компромисс)

Транспорт transport-udp-nat / transport-wss (не редактирует никто; в БД = reload при INSERT в ps_transports — а reload это то, что убираем); identify по домену провайдера (150 строк, не редактируются; добавление провайдера — ваша операция раз в квартал, руками pjsip reload, не из утилиты); queues.conf [general]; http.conf / ari.conf / logger.conf / modules.conf.

Граница одной фразой: в БД — то, что меняется после регистрации (клиентом или signup-ом). Файлом — то, что не меняется никогда. Перепутать = reload вернётся = вернётся утилита.

5.3. Индексы — до первой регистрации

ps_endpoints/auths/aors/endpointid_ips, extensions, queue_table, queuemember_table, tenant_context_map, tenant_contacts, call_transcriptions — INDEX(tenant_id); calls — INDEX(tenant_id, contact_id) (Правка Б: фильтр "по контакту", не tenant_id один). pjsip show endpoints при ~500 endpoint-ах без индекса — полное сканирование; queue_members без индекса — полное сканирование при каждом входящем в очередь.

5.4. Валидатор до INSERT — не в Asterisk

exten 3–5 цифр; callerid без <>; пароль 16 символов; context — только из контекстов tenant-а. Asterisk кривые данные не отклоняет — просто не поднимет endpoint, искать будете в AMI, не в форме.

5.5. Приёмка Realtime
п.2: регистрация → 30 сек → pjsip show endpoint acme-2000 Context: acme-inbound (не пусто), pjsip show aors max_contacts ≥ 1, pjsip show registrations Registered. Ни одного reload в core show reloads.
п.12: 5 операций (регистрация, +номер, +приветствие, +транк, +номер в очередь) → asterisk -rx "core show reloads" за 60 сек — пусто. Один reload = не сдали.
6. app_signup + WebRTC (неделя 3, Android-only)
6.1. app_signup (новый, не внутри app_client)

Форма (имя, email, компания, пароль) → tenants (trial/free: 5 номеров, 1 транк, 100 звонков/мес, контакты вестись можно, авто-лид включён) → контекст acme-inbound в realtime extensions (1 INSERT-строка, не файл) → endpoint-ы по шаблону tenant-base (webrtc=yes, dtls_auto_generate_cert=yes, context=acme-inbound) → DID-строка в extensions realtime (дописать, dialplan reload не нужен — realtime читает при звонке) → письмо со ссылкой.

Ни одного reload — ни в логах signup-а, ни в core show reloads (п.5.5). Токен API — здесь же (Правка Е): выпускает JWT (1 токен на tenant), кладёт хэш в tenants.api_token_hash, показывает один раз в консоли "Настройки → API-токен" (не в письме). Кнопка "Сгенерировать новый" — перезапись хэша, старый → 401, один валидный токен в момент.

6.2. WebRTC — транспорт уже есть, не создаётся

transport-wss в pjsip.conf уже есть. webrtc=yes в шаблоне = use_avpf / media_encryption=dtls / ice_support / rtcp_mux. Клиент — одна страница app_client со встроенным SIP-клиентом (jsSIP/sipML5 — JS в браузере). Ни .exe/.dmg/.apk.

Три условия (проверить до первого теста, не "потом"):

Сертификат 8089 — Let's Encrypt, не самоподписанный. Иначе браузер не подключится, чинить будете jsSIP при сломанном TLS. http.conf: enabled=yes, bindaddr=0.0.0.0, bindport=8088, tlsenable=yes, tlsbindaddr=0.0.0.0:8089, cert/key — те же, что у transport-wss.
external_media_address=asterisk / external_signaling_address=asterisk резолвятся в публичный IP из браузера клиента (проверка nslookup asterisk с домашнего Wi-Fi, не с сервера). Не резолвится — WebRTC не поднимет медиа.
STUN обязателен: icesupport=yes + публичный STUN (stun.l.google.com:19302). Без него звонок из-за NAT обрывается через 30 сек.
6.3. Приёмка WebRTC (п.3)

Chrome (без расширений/VPN) → "Добавить на главный экран" → standalone без адресной строки → REGISTER → pjsip show registrations Registered → звонок на внутренний + городской; входящий не обрывается 60 сек при погашенном экране (Wake Lock, п.16 — если оборвался при погашенном экране, чинить Wake Lock, не вёрстку). QR на экране "Мой номер" (п.6.4) → телефон зарегистрирован.

7. Экраны консоли — 4 десктоп + 3 мобильных (неделя 4 + 6)

Все фильтры — WHERE tenant_id = :session на бэкенде (не JS). API-фильтр — WHERE tenant_id = :sub из JWT (п.10).

Десктоп (4)
"Мои номера" — tenant_extensions (список/добавить/удалить; INSERT в ps_endpoints/auths/aors по шаблону). Ни одного поля конфига.
"Входящий звонок" — одна форма: приветствие (wav/mp3 → /sounds/tenant/<tenant_id>/, имя файла в БД), "куда" (выпадающий — его номера, WHERE tenant_id=:session), таймаут 30/60/120 → голосовая почта. app_signup из формы — одна строка в realtime extensions (s,1 Playback, s,2 Queue). Клиент слова "экстеншен" не видит. Очередь — шаблон при регистрации (acme-queue), клиент наполняет, не создаёт (создание — ваша операция).
"Транки" — 4 поля: провайдер (ваш справочник), логин, пароль, городской номер. INSERT в ps_endpoints/auths/aors + DID-строка. Провайдера нет в списке → заявка вам, не "добавить свой". Клиент не пишет pjsip.conf руками. После INSERT — не reload, а pjsip show endpoint mango-acme (Context: acme-inbound) + pjsip show registrations (Registered).
"История и аналитика" — 4 запроса по tenant_id + фильтр "По контакту" (тап по имени → calls.contact_id, Правка Б) + фильтр "Пропущенные" (call_status='missed', регистрация у нас, не "задача") + кнопка "Выгрузить звонки (CSV)" (call_start, caller, callee, contact_name, contact_type, duration, status, category, summary). "Выгрузить контакты (CSV)" — экран "Контакты". Очереди analytics нет.
Мобильные (неделя 6, 3, не "адаптив")
"Звонок" (главный) — имя звонящего + тип (из tenant_contacts, Правка А) + "Принять"/"Отклонить" + таймер. Не ужатая форма экрана 2 — отдельный компонент MobileCall.vue.
"История" — список (не таблица), свайпы (перезвонить/удалить), тап по строке → click-to-call (разрыв 5).
"Контакты" — ведение (список/поиск/добавить/тип лид·контакт·контрагент/"Выгрузить CSV"/тап → click-to-call). Не "Последние" — ведение у нас (Правка А).

Нижняя навигация (3 иконки) + FAB "Звонок" (правый нижний, действие, не раздел) + аватар-меню внизу (настройки — туда, не в шапку). Шапка — название компании + статус регистрации.

Touch (п.18, "можно ли попасть пальцем", не "UX")

"Принять" ≥ 48×48 px (линейка DevTools device mode, не "на глаз"), "Отклонить" — свайп влево (не кнопка рядом — промах = сброс звонка), набор номера — inputmode="tel" (не qwerty), история — свайп-действия (не "три точки"). 3 промаха по "Принять" на реальном телефоне = не сдали.

8. Транскрибация и суммаризация — воркеры, не функции (неделя 5)

Не внутрь консоли / app_db / app_rcv_trns. Три воркера, свой retry у каждого.

Воркер	Что	Добавка
app_snd_trns (есть)	запись → Yandex Speech → transcription_id	фильтр "транскрибировать ли" — 3 строки по плану tenant (free — нет, pro — все, premium — только category='problem')
app_rcv_trns (есть)	опрос статуса → transcription+dialog в call_transcriptions (не в calls)	calls — только transcription_id+transcription_status
app_summary (новый)	из очереди calls строки transcription_status='done' + summary IS NULL → LLM/локальная модель → summary в call_transcriptions	один под на 50 компаний, не по поду на компанию; свой retry, не трогает app_rcv_trns; не HTTP-вызов из консоли (иначе 50 клиентов жмут — консоль висит); "сделать summary" = UPDATE calls SET summary_requested=1, воркер забирает

call_transcriptions (call_id, tenant_id, text, summary, created_at) — отдельная таблица, не calls. 10–50 КБ на звонок в calls → через полгода история 3 сек. Миграция сейчас, не при 2 млн строк.

п.7: app_summary обработал 100 готовых транскрибаций → 100 summary, app_rcv_trns не перезапускался, app_db не трогал очередь.

9. Контакты, звонки по контакту, авто-лид, CSV, webhook, API (недели 4–5, Правки А–Г)
9.1. tenant_contacts — источник клиент, не кэш (Правка А, заменяет "кэш" из v2)

Колонки: tenant_id, phone, name, email, tags, contact_type (lead/contact/counterparty), owner_user_id (разрыв 2), source (csv/manual/webhook_out), created_at, updated_at.

При входящем (app_new_call): SELECT … WHERE phone=:caller ORDER BY updated_at DESC LIMIT 1 → имя+тип+последний звонок в WebSocket → карточка на экране "Звонок" (неделя 6). Не нашёл → INSERT tenant_contacts (contact_type='lead', source='auto') — автоматически, не "жми добавить" (+ POST в исходящий webhook, если подключён — 9.4).
Разметка типа — клиент меняет contact_type в консоли (лид → контакт → контрагент). Не воронка/стадия/источник-как-сущность (п.13).
Звукозапись и "все звонки по контакту" — фильтр экрана 4 (calls.contact_id → tenant_contacts.id), не отдельный экран.
9.2. Пропущенные — регистрируются у нас (Правка В, не "задача")

calls.call_status='missed' (пишет app_db) + видны фильтром "Пропущенные" (экран 4) + в CSV-выгрузке звонков (колонка status). tenant_tasks нет (задача как сущность — CRM-слой, п.13). "Задача Перезвонить в их CRM" — исходящий webhook (9.4): шлём event: missed, CRM клиента создаёт задачу у себя, не вы.

9.3. CSV — две кнопки (Правка Б), не "импорт"

"Выгрузить контакты (CSV)" (экран "Контакты"), "Выгрузить звонки (CSV)" (экран 4) — 2 ручки в app_client, одна функция экспорта, два вызова (кнопка человеку, API системе). Импорт — POST /api/v1/contacts (9.5), не "форма загрузки"; форма в консоли — та же ручка (загрузка файла → JSON-массив → та же ручка), не "два пути".

9.4. Исходящий webhook (Правка Г, в продукте; входящий webhook — ушёл)

Не "2 webhook-а". Один исходящий (вы → их CRM), 2 ручки в app_new_call (не новый сервис):

POST /webhooks/:tenant_id/call_start — call_id, caller, callee, contact_name, contact_type, direction;
POST /webhooks/:tenant_id/call_end — call_id, duration, status (вкл. missed), record_url, transcription_status, summary.

Настройка — консоль: "Webhook URL" (1 поле) + 4 галочки (начало / конец / пропущенный / новый лид). Не коннектор к Bitrix24/amoCRM/1С — 3 страницы документации (как у Bitrix24 "Входящий вебхук" с правами, у вас — URL + галочки). URL пустой → ни одного POST (не шлём в пустоту, не "404 в логах"). "Как в других АТС" — URL + событие, не "интеграция под ключ".

п.19: tenant с заданным URL (тестовый endpoint). 4 звонка (входящий известный / входящий новый → contact_type='lead' в call_start / пропущенный → call_end status='missed' / исходящий) → 4 POST-а, 2xx в логе. URL пустой → 0 POST-ов. Не "карточка из CRM пришла" (входящего webhook-а нет — карточка из tenant_contacts).

9.5. API "загрузка/выгрузка" с JWT (Правки Д–Ж, п.10 — в продукте; не "новый сервис")

3 ручки в app_client (тот же процесс, не app_api), одна функция экспорта (9.3), два вызова:

POST /api/v1/contacts — тело: JSON-массив (не CSV-файл на сервере), Authorization: Bearer <jwt>. Дедуп по phone (UPSERT, не 2 строки на дубль). Ответ: {"inserted": N} — не per-row error list (п.14: "массив", не "отчёт по строкам"; "отчёт" = +1 день, не в этом ТЗ).
GET /api/v1/contacts — Accept: text/csv → CSV (contact_type в строках); Accept: application/json → JSON.
GET /api/v1/calls — CSV со status/summary (те же колонки, что кнопка 9.3).

JWT (1 middleware, не "auth-сервис"): Authorization: Bearer <jwt>, sub = tenant_id → все 3 ручки WHERE tenant_id = :sub. Выпускает app_signup (п.6.1), хэш в tenants.api_token_hash, показывается один раз, ротация — 1 кнопка (хэш перезаписывается, старый → 401, один валидный токен в момент, не "два"). 1 роль (весь tenant: загрузка+выгрузка контактов и звонков), не "read-only / per-resource / per-user" (п.13).

Без заголовка → 401 до SQL (не WHERE tenant_id IS NULL, не "пустой tenant"). Токен "Беты" → выгрузка "Акме" = 0 строк (изоляция недели 1 через JWT, не сессию). INDEX(tenant_id) на tenant_contacts — выгрузка 50 компаний × 10 000 контактов без индекса = полное сканение на каждый GET.

п.20 (заменил "входящий webhook"):

POST /api/v1/contacts (Bearer) → 10 000 (JSON-массив) < 30 сек, ровно 10 000, дедуп (UPSERT), без заголовка → 401 (до SQL).
GET /api/v1/contacts (Bearer) → CSV с contact_type; GET /api/v1/calls (Bearer) → CSV со status/summary.
Чужой tenant → 0 строк (не ошибка).
"Сгенерировать новый токен" → старый → 401 (хэш перезаписан, один валидный токен).
10. Мобильный доступ (неделя 6, Android-only — не "адаптив")

Из дополнения v3-"только Android", финально:

PWA, не приложение: manifest.json (standalone, theme_color) + service-worker.js (cache-first статика, network-first /health и WS — не кэшировать никогда) + viewport meta. Ставится "Добавить на главный экран" (Chrome/Android), открывается без адресной строки.
Wake Lock (navigator.wakeLock.request('screen')) на время звонка — единственное, что держит звонок при погашенном экране (браузерное ограничение, не баг). п.16: звонок 60 сек при погашенном экране не обрывается; оборвался — чинить Wake Lock, не вёрстку.
3 мобильных экрана (п.7) + FAB "Звонок" + аватар-меню внизу — день 3 (не "4-й экран": "Контакты" — ведение, "История" — фильтр экрана 4, не два новых).
QR-provisioning (день 4, вместе с touch-таргетами, не день 5): экран "Мой номер" → QR с готовой строкой регистрации (логин/пароль/wss://…) → скан → телефон endpoint. Пароль — из signup-а (п.6.1), показывается один раз в QR, не в письме/десктопе.
Touch-таргеты (п.18) — день 4.
Push не входит (не "потом", "не делаем"): Web Push на Android-PWA = FCM + VAPID + не-спящий воркер = отдельный под, вычеркнут ("только Android" не удешевляет — цена та же, желание платить нет). В "Ограничение" (не "За scope"): "Входящий звонок доходит при открытой PWA (экран можно гасить). При закрытом браузере/убитой PWA — не доходит. Это отсутствие нативного приложения и push, не баг. Bitrix24 доходит — у него нативное приложение. У нас — нет и не будет в этом ТЗ."
PiP / "плавающее окошко" / планшетный режим — вычеркнуты навсегда (не "за scope", "не делаем"): нативный режим, PWA не умеет.

Неделя 6 = 4 дня + 1 запас (не 5 дней "из-за контактов"): день 1–2 PWA+SW+Wake Lock (без iOS-веток, без VAPID/FCM); день 3 — 3 мобильных экрана + "Контакты" (внутри дня) + FAB; день 4 — touch + inputmode="tel" + свайпы + QR (QR на Android — тот же QR, не отдельная платформа → снесён в день 4); день 5 — запас на Wake Lock на реальном телефоне (на железе ведёт себя иначе, чем в DevTools — видно только на телефоне, не в эмуляторе).

Приёмка мобильная:

п.16: PWA ставится (Chrome/Android, standalone) + Wake Lock держит 60 сек при погашенном экране.
п.17: полный цикл без десктопа: QR → REGISTER (pjsip show registrations — Registered) → входящий → экран "Звонок" (имя+тип, не форма) → принять → 30 сек → положить → "История" → тап по контакту → click-to-call (app_call_out, не набор). Ни одного шага на компе. Один шаг требует десктоп = "телефон — второй класс", не сдали.
п.18: "Принять" ≥ 48×48, "Отклонить" — свайп, inputmode="tel", свайп-действия в истории; 3 промаха по "Принять" на реальном телефоне = не сдали.
11. Привязка звонка к контакту (неделя 5, без CRM-слоя)
tenant_contacts — ведение у нас (п.9.1), не кэш. К Asterisk отношения не имеет.
Момент привязки — app_new_call (событие с caller): SELECT … WHERE phone=:caller → contact_name+contact_type в WebSocket (карточка) + contact_id в calls (звонки по контакту, п.9.1). Не нашёл → авто-лид (п.9.1) + POST в webhook (п.9.4, если подключён).
CSV-импорт — POST /api/v1/contacts (п.9.5), пачка 500, дедуп по phone (UPSERT). Не "по строке на запрос".
Экран "Контакты" (неделя 6, день 3) — ведение + "Выгрузить CSV" + тап → click-to-call. Не "мини-CRM": нет воронки/стадии/конверсии (п.13).
12. Полный список приёмки (20 пунктов — без любого не сдаём)
Две компании, звонок у одной — вторая не видит событие/строку/файл. SQL-запросом.
Регистрация → 30 сек → endpoint acme-2000 Context: acme-inbound, aor max_contacts ≥ 1, registrations Registered. Ни одного reload.
Chrome/Android (без расширений/VPN) → REGISTER → звонок внутренний + городской; входящий 60 сек при погашенном экране (Wake Lock, не "перезвони").
Приветствие 800 КБ → через 10 сек звонок на DID играет его файл; файл в /sounds/tenant/<tenant_id>/.
Транк (провайдер из списка) → pjsip show endpoint mango-acme Context: acme-inbound; входящий с городского → его очередь, не общий from-pstn. queues.conf — пустой [general], ноль очередей (одна в файле → файл побеждает БД → queue reload вернётся).
CSV 10 000 контактов через POST /api/v1/contacts (Bearer) → < 30 сек, ровно 10 000, дедуп (UPSERT), без заголовка → 401 до SQL. + GET /api/v1/contacts → CSV с contact_type; чужой tenant → 0 строк.
app_summary — 100 транскрибаций → 100 summary в call_transcriptions; app_rcv_trns не перезапускался; app_db не трогал очередь.
calls за месяц (150 000) — SELECT … WHERE tenant_id=:t ORDER BY call_start DESC LIMIT 50 < 200 мс; GET /api/v1/calls (Bearer) — те же колонки (индекс (tenant_id, contact_id), не tenant_id один).
docker compose down && up -d — все 11 healthy за < 90 сек.
docker compose kill app_ami → compose поднял за < 60 сек и /health = degraded, не ok (иначе healthcheck врёт — процесс, не AMI).
service_control.py отсутствует в репозитории.
5 операций → core show reloads за 60 сек — пусто. Один reload = не сдали.
п.9 → п.13 (воронка НЕ продукт): "contact_type='lead' — тег в контакте, не лид-сущность; воронка/стадии/источник/"преобразование лида"/конверсия — не в этом ТЗ". (строка, не "потом")
Авто-лид: звонок с неизвестного номера → INSERT tenant_contacts (contact_type='lead', source='auto') (автоматически, не "жми добавить") + (webhook подключён) POST call_start contact_type='lead'. Звонок с известного → имя+тип из tenant_contacts в WebSocket (карточка). 2 звонка: новый + известный.
Click-to-call: тап по контакту (экран "Контакты", неделя 6) / по имени в истории → app_call_out + AMI Originate → у менеджера в браузере зазвонил (не "открылась консоль") → после поднятия — вызов клиенту через его транк. from_exten — только из tenant_extensions этого tenant-а (бэкенд, не JS; иначе менеджер "Акме" звонит через транк "Беты" — дыра в биллинге, не "изоляция недели 1"). 1 тап, 0 набора.
PWA + Wake Lock (п.16, выше).
Полный цикл без десктопа (п.17, выше).
Touch-таргеты (п.18, выше).
Исходящий webhook (п.19): 4 звонка → 4 POST-а (2xx в логе app_new_call), URL пустой → 0 POST-ов. Пропущенный → call_end status='missed'. Новый номер → call_start contact_type='lead'.
API (п.20, заменил "входящий webhook"): п.9.5 — 10 000 < 30 сек + дедуп + 401 без заголовка; GET /contacts CSV с contact_type; GET /calls CSV со status/summary; чужой tenant → 0 строк; ротация → старый токен → 401 (один валидный).
13. За scope (жёсткие строки, не "потом сделаем")
Воронка / стадии / сделка / конверсия звонков в сделки / "лид как сущность с преобразованием" — contact_type — тег (п.9.1), не CRM-слой. Не "неделя 7".
Мессенджеры / единая история коммуникаций (WhatsApp/Telegram/письмо в одной карточке) — не мини-АТС, отдельный продукт.
Входящий webhook (CRM → АТС, "карточку шлёт клиент") — у клиента нет CRM на старте (история), карточка из tenant_contacts. Остаётся исходящий webhook (п.9.4) + API (п.9.5).
OAuth2 / SSO / вход через провайдера (Bitrix24/Google/1С) — токен выпускается в консоли (1 кнопка, 1 хэш), не через провайдера.
API-ключи с правами (read-only / per-resource / per-user) — 1 токен = весь tenant (загрузка+выгрузка контактов и звонков).
PATCH/DELETE /contacts, POST /calls (чужая система пишет звонки в АТС) — правка/удаление контактов — консоль; загрузка — POST-массив с дедупом; звонки — события AMI, не API.
Push-уведомления / нативное Android-приложение / PiP / планшетный режим — PWA+Wake Lock, входящий доходит при открытой PWA; при закрытом браузере — не доходит (Ограничение, не "починим"). Bitrix24 доходит — нативное приложение; у нас нет и не будет в этом ТЗ.
Click-to-call из карточки их CRM — настраивает клиент в своей CRM (у Bitrix24 — платный SIP-коннектор 990 ₽/мес, платит клиент, не вы). Мы даём click-to-call из нашей консоли (мобильной+десктопной), не из карточки Bitrix24.
"Задача Перезвонить" как сущность / tenant_tasks — пропущенный регистрируется у нас (строка calls + фильтр + CSV + webhook event: missed в их CRM, не задача у нас). Задачи — CRM-слой.
Маршрутизация по времени суток / региону / нагрузке / "интеллектуальная" — "на ответственного" (owner_user_id контакта + 1 Goto в realtime extensions) и VIP (priority 0/1 + 1 GotoIf) — входят (неделя 4, 3 строки, не "экран на 6 полей"); время суток/регион/нагрузка — за scope.
Per-row error report в POST /contacts (ошибки по строкам + id обратно) — ответ {"inserted": N}, не "по строкам". "Отчёт" = +1 день, не в этом ТЗ (п.14: "массив", подтверждено).
14. Ограничение (не "За scope", не "починим" — честная граница)

"Входящий звонок доходит, когда PWA открыта (экран можно гасить — Wake Lock). При полностью закрытом браузере / убитой PWA — не доходит: нет нативного приложения и push (Web Push = отдельный под, не в этом ТЗ). Bitrix24 доходит при закрытом приложении — у него нативное. Это не баг, это граница продукта."

"Webhook и API доставляют событие до внешней системы. Что CRM клиента сделала с событием (создала контакт/задачу/карточку) — на стороне клиента, не наше. Мы гарантируем: webhook ушёл (2xx в логе app_new_call), API отдал 0 строк чужому tenant-у. Не гарантируем: CRM применила событие."

"contact_type='lead' — тег в контакте, не воронка. "Лид" как сущность (стадия/источник/преобразование/конверсия) — не в этом продукте."

15. Риски — проверить до кода (не "важно отметить")
Realtime читает БД при звонке, не при старте. MariaDB недоступна 10 сек (рестарт/failover) — Asterisk не найдёт endpoint/очередь/экстеншен, звонок упадёт. app_pm не закрывал (сам бы упал). Закрывается не утилитой, а healthcheck-ом MariaDB (mysqladmin ping, не SELECT 1) + depends_on у всех 11. Проверка: compose down && up -d — в логах app_ami ноль попыток AMI до mariadb healthy.
external_media_address=asterisk резолвится в публичный IP из браузера клиента (проверка nslookup с домашнего Wi-Fi, не с сервера). Не резолвится — WebRTC не поднимет медиа, чинить будете jsSIP.
Самоподписанный сертификат на 8089 — браузер не подключится. Let's Encrypt до первого теста.
5000 строк/день в calls — партиционирование при создании таблицы, не после жалобы. ALTER на 2 млн = час простоя, а у вас звонки.
app_ami берёт tenant_id из Context, не из Channel. Первые 5 событий Newchannel — Context не пустой. Пустой = endpoint без context= → изоляция недели 1 сломана молча. До регистрации первой компании.
Один Asterisk — один диск. Записи 50 компаний — единственный ресурс, не масштабируемый "добавить под". /var/spool/asterisk/recordings на NFS/S3 до первой регистрации. app_snd_trns уже умеет в Yandex Object Storage — не писать второй загрузчик. 2 ТБ задним числом — не задача на пятницу.
queues.conf — пустой [general], ноль очередей. Одна очередь в файле → файл побеждает БД → queue reload → утилита возвращается. Это возврат reload-а, не мелочь.
Wake Lock на реальном телефоне (день 5 недели 6) — на железе ведёт себя иначе, чем в DevTools: гаснет экран у тестера → если Wake Lock не держит, видно только на телефоне, не в эмуляторе. Запасной день — на это, не "ещё фичи".
app_ami healthcheck = TCP к 5038, не curl localhost:8088 (процесс жив ≠ AMI жив). Две строки в compose — единственная причина, по которой замена app_pm не делает систему хуже. Без них — делает, видно только в пятницу вечером.
16. Стек (финальный состав, 11 сервисов — не 12)

app_ami · app_call · app_db · app_new_call (2 webhook-ручки п.9.4) · app_snd_trns · app_rcv_trns · app_summary · app_client (4 экрана + 3 API-ручки п.9.5 + /health) · app_signup (+JWT выпуск) · app_call_out (click-to-call) · asterisk / rabbitmq / mariadb / redis (4 инфраструктурных).

Не появилось: app_pm (удалён), service_control.py (удалён), app_crm_bridge (не "второй источник" — входящий webhook ушёл; 2 ручки в app_new_call, не сервис), "API-сервис" (3 ручки в app_client, не новый под), tenant_tasks (нет — пропущенный регистрируется строкой calls, не задачей).

17. Строка на сайт (финальная, не "потом")

"Мини-АТС: звонки из браузера (Android, без программ), контакты с типом (лид / контакт / контрагент) — новый номер сам становится лидом, все звонки по контакту в одной строке, пропущенные регистрируются и видны, выгрузка контактов и звонков в Excel и через API (JWT) — загрузить и выгрузить из любой внешней системы, о звонках наружу — webhook (начало / конец / пропущенный / новый лид), отчёты по менеджерам, транскрибация и краткая сводка — входят в тариф. Карточка звонящего — из ваших контактов, не из CRM. Входящий доходит, пока вкладка открыта (экран можно гасить). Свою CRM подключаете позже — webhook-ом и 3 API-ручками, не "интеграцией под ключ". Воронка, сделки, конверсия, OAuth-вход, права API-ключей, push при закрытом браузере — не в этом продукте."

Не "у нас CRM", не "REST API продукта" (3 ручки, не CRUD), не "лиды как в Bitrix24" (тип, не воронка), не "бесплатная телефония" (free-план с лимитом 100 звонков/мес, не "безлимит бесплатно"; у Bitrix24 на free-тарифе телефонии нет вообще — это факт на сайт, не "мы дешевле").

18. Что НЕ меняется от всех правок (не откатить)
Недели 1–6 состав и дни — не растут. Правки А–Ж — внутри дней (неделя 4 день 4 = 3 ручки, не "день 5"; неделя 1 = +2 колонки api_token_hash/created_at, не "auth-сервис"; неделя 5 = без app_crm_bridge, без "API-сервиса"; неделя 6 день 3 = 3 экрана + "Контакты" внутри дня, не "4-й экран"; день 5 — запас на Wake Lock, не "фичи"). Неделя 6 = 4 дня + 1 запас, не 5.
Разрыв 6 (воронка/конверсия) — за scope, формулировка п.13.1 (тег, не сущность) — жёстче после "лид/контакт/контрагент".
Click-to-call (разрыв 5) — app_call_out + AMI Originate, триггер тап (неделя 6), права на from_exten (бэкенд).
PWA/Wake Lock (п.16), touch (п.18), полный цикл без десктопа (п.17) — без изменений.
Bitrix24-цена (прошлый ответ) — без изменений; теперь точнее: free-план у вас = звонки + контакты с типом + авто-лид + 2 CSV + 3 API-ручки + webhook наружу + отчёты + транскрибация + сводка; у Bitrix24 на free телефонии нет, REST-приложение = звонок не из браузера, SIP-коннектор = 990 ₽/мес за исходящие через свою АТС.

Открытых вопросов не осталось. Последнее слово ("массив"/"отчёт" по п.14) зафиксировано "массив" (ответ API {"inserted": N}, не per-row; "отчёт" = +1 день, не в ТЗ). Если клиент попросит "ошибки по строкам при загрузке" — это +1 день к неделе 4 (день 5), п.20 меняется на "по строкам: ok/duplicate/invalid + id", стек не меняется. Не "потом", а "+1 день, если попросят — строка в п.13.11, не в неделе 4".