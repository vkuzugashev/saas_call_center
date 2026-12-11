Техническое задание: SaaS мини-АТС "50 компаний на одном Asterisk"

Версия 2.0 (финальная). Все правки учтены: app_pm удалён, service_control.py удалён, PJSIP / extensions / queues / voicemail — Realtime в БД, звонки в браузере (WebRTC), транскрибация и суммаризация — отдельные воркеры, не функции консоли.

1. Цель

Один инстанс Asterisk обслуживает 50 компаний-клиентов. Каждая компания самостоятельно через web-консоль:

создаёт внутренние номера;
настраивает приветствие / очередь / группу для входящих;
подключает свои транки (из списка поддерживаемых провайдеров);
видит историю звонков, слушает записи, получает распечатки и суммаризацию;
ведёт свой справочник клиентов.

Звонки идут прямо в браузере (WebRTC, WSS-транспорт) — без программ на компьютере, без софтфона, без .exe / .dmg / .apk.

Принцип, на котором стоит всё ТЗ: ни одна операция клиента (номер, транк, приветствие, очередь, DID) не вызывает pjsip reload / dialplan reload / queue reload. Это единственное условие, при котором app_pm и service_control.py удаляются, а не "не вызываются". Если хоть одна операция требует reload — утилита возвращается, и ТЗ не выполнено.

2. Что уже есть и не переделывается

Ядро из saas_call_center (README) остаётся; расширяется только по явно указанному списку.

Компонент	Что делает	Что добавляем (и только это)
app_ami	AMI → RabbitMQ, фильтрует начало/конец/запись	проставление tenant_id из Context события по tenant_context_map
app_call	события → состояние в Redis → очередь calls	ничего
app_db	очередь calls → таблица calls	tenant_id в INSERT; без него — отклонить, не молча в system
app_new_call	очередь → WebSocket подписчикам	фильтр по tenant_id из сессии, на бэкенде
app_snd_trns	запись → Yandex Speech → transcription_id	фильтр "транскрибировать ли" — 3 строки по плану tenant
app_rcv_trns	опрос статуса → transcription + dialog	не кладёт текст в calls — только в call_transcriptions
app_client	web-консоль: журнал	4 экрана (п.5) + ручка /health (п.4.4)
app_signup	—	новый, по образцу app_new_call, не внутри app_client
app_summary	—	новый воркер, отдельный от app_rcv_trns
app_pm	порт 8888, подъём упавших подов	удалён целиком (п.4)
service_control.py	build / start / stop + reload	удалён из репозитория (п.4)

Ни один существующий сервис не получает новой ответственности. Новое — новые сервисы, таблицы, миграции, compose-файл.

3. Изоляция (неделя 1 — до первой регистрации, иначе утечка записей)
Миграция: ALTER TABLE calls ADD COLUMN tenant_id VARCHAR(32) NOT NULL DEFAULT 'system'. Партиционирование calls по tenant_id (или месяцу) при создании таблицы, не после: 50 компаний × 100 звонков/день = 5000 строк/день, через год 1.8 млн; ALTER задним числом = час простоя.
Таблица tenants (id, name, plan, status, created_at, max_extensions, max_trunks, monthly_call_limit).
Таблица tenant_context_map (context → tenant_id), две колонки, заполняется при регистрации.
app_ami: tenant_id берётся из поля Context события Newchannel, не из Channel (для PJSIP там после -). Пустой Context в первых 5 событиях = endpoint создан без context= → изоляция сломана молча, без ошибки. Проверка до регистрации первой компании.
app_db: store_to_db вставляет tenant_id из тела; без него — отклонить.
app_new_call: WebSocket-подписка принимает tenant_id из сессии, фильтрует на бэкенде. Фильтр в JS = декорация, не изоляция.
Записи — не общая папка: /var/spool/asterisk/recordings/<tenant_id>/<call_id>.wav. Web-консоль отдаёт файл, проверяя tenant_id сессии против tenant_id строки в calls. Это 152-ФЗ, не баг.
Приёмка: две тестовые компании, звонок у одной — вторая не видит ни события, ни строки в calls, ни файла. Проверяется SQL-запросом, не взглядом на экран.
4. Удаление app_pm и service_control.py
4.1. Удаляется целиком
app_pm.py — код, сервис, под, порт 8888. Никто не слушает.
service_control.py — файла нет в репозитории. git ls-files | grep service_control — пусто. Не "не вызывается" — удалён.
Команды start app_ami / stop app_db / start app_pm — не переходят никуда. Compose не поднимает один под из стека; "починить один сервис" = docker compose restart app_ami, это команда compose.
4.2. Чем заменяется (3 строки, не утилита)

Makefile:

make
Копировать
build:  docker compose build
up:     docker compose up -d
down:   docker compose down

Это алиасы, не файл на 200 строк. build all — единственное, что осталось от утилиты: compose не собирает образы сам по умолчанию.

4.3. docker-compose.yml — 12 сервисов, у каждого три блока

restart: unless-stopped + healthcheck (проверяет работу, не процесс) + depends_on с condition: service_healthy.

Сервис	healthcheck — что проверяет	не что
app_ami	TCP-соединение к AMI-порту Asterisk (5038)	curl localhost / "процесс жив"
app_db	SELECT 1 в MariaDB	—
app_snd_trns	реальный запрос к Yandex Speech	"процесс жив"
app_rcv_trns	чтение очереди calls	—
app_summary	чтение очереди calls	—
app_client	GET /health (см. 4.4)	—
остальные (rabbitmq, mariadb, redis, asterisk, app_call, app_new_call, app_signup)	свой рабочий путь (см. 4.5)	—

start_period: 40s у всех, не 0 — иначе compose 3 раза убьёт живой app_ami, healthcheck не успел. Без start_period стек "поднялся" = 3 контейнера в Restarting.

Главный риск замены. restart поднимает упавший контейнер, но не живой, но не работающий (app_ami висит, процесс есть, AMI отвалился; app_snd_trns жив, Yandex Speech отвечает 503). app_pm это ловил — проверял статус, не процесс. Compose без healthcheck — не ловит. С healthcheck-ом — ловит, но только если healthcheck проверяет работу (TCP к 5038, запрос к Speech, чтение очереди), не ps. Если app_ami healthcheck = curl localhost:8088 — это "процесс жив", и вы ровно в той же дыре, что без app_pm, только с YAML. Это две строки в compose — единственная причина, по которой замена не делает систему хуже.

4.4. Ручка /health — в app_client, не новый сервис

app_pm делал две вещи: подъём упавших (compose) и "проверяет статус" / алерты (compose этого не делает вообще — он перезапускает, но не говорит, что перезапустил). Одна ручка в app_client (порт 80/443, уже есть):

Копировать
GET /health → {"app_ami":"ok", "app_db":"ok", ...}

Каждый сервис пишет свой статус в Redis (уже есть — app_call туда пишет состояние звонка). app_client читает Redis, не опрашивает 12 портов. Compose эту ручку не опрашивает — она для внешнего мониторинга (cron curl / Grafana, не сервис). Без неё "50 компаний" = "о вставших транскрибациях узнаёте от клиента в пятницу вечером". app_pm это делал сам — теперь ручка + внешний cron, не compose.

4.5. Порядок старта — потерянные звонки, не "порядок"

depends_on: mariadb: service_healthy — у всех 12, не у половины. Без него app_ami стартует до RabbitMQ → 30 сек шлёт события в никуда; app_db стартует позже → не читает очередь. Это не "при старте криво", это потерянные звонки при каждом деплое, и их не видно, пока не позвонишь. Healthcheck MariaDB — mysqladmin ping, не SELECT 1 (SELECT 1 тоже упадёт, если БД в рестарте).

Приёмка (п.10): docker compose down && docker compose up -d — все 12 healthy за < 90 сек (docker compose ps — healthy у 12, не у 10).

Приёмка (п.11): docker compose kill app_ami → compose поднял за < 60 сек и /health показывает app_ami: "degraded", не "ok". Показывает ok — healthcheck врёт (проверяет процесс), и это ровно тот случай, ради которого существовал app_pm. Не принимаем.

5. Realtime: что в БД, что файлом — и почему утилита умирает именно от этого
5.1. В БД (динамический realtime — reload не нужен, это и убивает утилиту)

extconfig.conf — 10 строк (PJSIP-блок 6 + 4 сверх):

Копировать
ps_endpoints        => odbc,asterisk
ps_auths            => odbc,asterisk
ps_aors             => odbc,asterisk
psdomainaliases     => odbc,asterisk
psendpointid_ips    => odbc,asterisk
ps_contacts         => odbc,asterisk
extensions          => odbc,asterisk
queues              => odbc,asterisk
queue_members       => odbc,asterisk
voicemail           => odbc,asterisk
sorcery.conf для PJSIP (endpoint / auth / aor / identify / contact → realtime) — блок из 6 строк, копировать, менять только DSN.

Очереди — динамический realtime: "определения очередей и список агентов перезагружаются из БД каждый раз, когда поступает вызов, который нужно поместить в очередь; изменения вступают в силу сразу, без перезагрузки приложения". Это ровно ваш кейс "клиент наполняет очередь номерами" — reload не нужен.

Ловушка. Если очередь определена и в файле, и в БД — используется файл. Значит:

queues.conf — только [general], ноль клиентских очередей. Все 50 — в queue_table.
Приёмка: queue show acme-queue берёт из БД, не из файла. Хоть одна очередь в файле → клиент не может её изменить через консоль → возвращается queue reload → возвращается утилита. Не принимаем.
5.2. Остаётся файлом (граница, не компромисс)
Что	Почему файлом
Транспорт transport-udp-nat, transport-wss	не редактирует никто, никогда; в БД = reload при каждом INSERT в ps_transports — а reload это то, что убираем
identify по домену провайдера	150 строк (50 компаний × 3 провайдера), не редактируются клиентами; добавление провайдера — ваша операция раз в квартал, можно руками pjsip reload
queues.conf [general]	пустой шаблон, ни одной очереди (см. 5.1)
http.conf, ari.conf, logger.conf, modules.conf	не редактирует ни клиент, ни signup

Граница одной фразой: в БД — то, что меняется после регистрации (клиентом или signup-ом). Файлом — то, что не меняется никогда (транспорт, identify, общие модули). Перепутать = reload вернётся = вернётся утилита.

5.3. Индексы — до первой регистрации, не после первой жалобы

ps_endpoints, ps_auths, ps_aors, psendpointid_ips, extensions, queue_table, queuemember_table, tenant_context_map, tenant_contacts, call_transcriptions — INDEX(tenant_id) на каждой. pjsip show endpoints при ~500 endpoint-ах без индекса — полное сканирование; queue_members без индекса — полное сканирование при каждом входящем в очередь (а это каждый входящий).

5.4. Валидатор до INSERT — не в Asterisk

exten — 3–5 цифр; callerid без <>; пароль 16 символов; context — только из списка контекстов tenant-а. Asterisk кривые данные не отклоняет — он просто не поднимет endpoint, и вы будете искать это в AMI, а не в форме.

5.5. Приёмка Realtime
п.2: регистрация → 30 сек → pjsip show endpoint acme-2000 показывает Context: acme-inbound (не пусто), pjsip show aors — max_contacts ≥ 1, pjsip show registrations — Registered. Ни одного reload в core show reloads.
п.12: 5 операций (регистрация, +номер, +приветствие, +транк, +номер в очередь) → asterisk -rx "core show reloads" за 60 сек — пусто. Один reload = не сдали. Это прямое доказательство, что ни один конфиг не файл и утилите нечего делать.
6. app_signup + WebRTC — звонки в браузере (неделя 3)
6.1. app_signup (новый сервис, не внутри app_client)

Форма: имя, email, компания, пароль (минимум полей, не тормозить конверсию). Делает:

tenants (status='trial', plan='free', лимиты: 5 номеров, 1 транк, 100 звонков/мес).
Контекст acme-inbound в realtime extensions (одна INSERT-строка, не файл).
Endpoint-ы по шаблону tenant-base (из pjsip.conf: webrtc=yes, dtls_auto_generate_cert=yes, context=acme-inbound) — INSERT в ps_endpoints / ps_auths / ps_aors.
DID-строка в extensions realtime — дописать в контекст from-pstn (одна строка, dialplan reload не нужен — realtime читает при звонке).
Письмо со ссылкой на консоль.

Ни одного pjsip reload / dialplan reload / queue reload — ни в логах signup-а, ни в core show reloads. Проверка — п.5.5.

6.2. WebRTC — транспорт уже есть, не создаётся заново

transport-wss в pjsip.conf уже есть. webrtc=yes в шаблоне endpoint-а = use_avpf=yes, media_encryption=dtls, ice_support=yes, rtcp_mux=yes. Клиент — одна страница в app_client со встроенным SIP-клиентом (jsSIP / sipML5 — JS в браузере, не софтфон). Логин/пароль — из app_signup, не из users.conf. Ни .exe, ни .dmg, ни .apk.

Три условия, без которых браузер не зазвонит — проверить до первого теста, не "потом":

Сертификат на 8089 — Let's Encrypt, не самоподписанный. Самоподписанный — браузер не подключится, и вы будете чинить jsSIP, хотя сломан TLS. http.conf: enabled=yes, bindaddr=0.0.0.0, bindport=8088, tlsenable=yes, tlsbindaddr=0.0.0.0:8089, tlscertfile / tlsprivatekey — те же, что у transport-wss.
external_media_address=asterisk / external_signaling_address=asterisk резолвятся в публичный IP из браузера клиента, не только из вашей сети. Проверка nslookup asterisk с домашнего Wi-Fi, не с сервера. Не резолвится — WebRTC не поднимет медиа, и вы будете чинить jsSIP.
STUN обязателен: icesupport=yes на endpoint-е + публичный STUN (stun.l.google.com:19302 для MVP). Без него звонок из-за NAT (любой домашний/офисный роутер) оборвётся через 30 сек.
6.3. Приёмка WebRTC (п.3)

Открыть консоль в Chrome без расширений, без VPN → REGISTER → pjsip show registrations — Registered → звонок на внутренний (2001) и на городской (через транк). Входящий не обрывается 60 сек. Оборвался — чинится rtcpMuxPolicy / direct_media=no, не "перезвони".

7. Экраны консоли — 4, не 30 (неделя 4)

Все фильтры — WHERE tenant_id = :session_tenant на бэкенде, не в JS. Каждая ручка API — единственное место проверки tenant_id.

Экран 1 — "Мои номера"

Таблица tenant_extensions (tenant_id, exten, password, callerid, webrtc_enabled).

"Добавить" → INSERT в ps_endpoints / ps_auths / ps_aors по шаблону tenant-base.
"Удалить" → DELETE.
Ни одного поля конфига на экране.
Список — WHERE tenant_id = :session.
Экран 2 — "Входящий звонок" (одна форма, не диалплан)

Три поля; клиент не знает слова "экстеншен":

приветствие — загрузка wav/mp3 → app_signup кладёт в /var/lib/asterisk/sounds/tenant/<tenant_id>/, имя файла — в БД;
куда — выпадающий список его номеров из tenant_extensions (чужих не видит — WHERE tenant_id = :session);
таймаут 30 / 60 / 120 → голосовая почта.

Из формы app_signup делает одну строку в realtime extensions (не две): s,1 → Playback(tenant/acme/greeting), s,2 → Queue(acme-queue). Два приоритета одной строки, не две строки.

Очередь — шаблон при регистрации (acme-queue, члены — из tenant_extensions). Клиент очередь наполняет, не создаёт. Создание очереди — ваша операция при регистрации, не его. (Если "создаёт" — см. п.10, это не MVP.)

Экран 3 — "Транки" (самый узкий экран — 4 поля, не форма конфига)

Провайдер (выпадающий — ваш справочник, не клиентский), логин, пароль, городской номер.

app_signup делает один INSERT в ps_endpoints (endpoint транка с context=acme-inbound) / ps_auths / ps_aors + DID-строку в extensions. Провайдера нет в списке → заявка вам, не "добавить свой". Клиент не пишет pjsip.conf руками — ни при каких условиях.

После INSERT — не reload, а проверка: pjsip show endpoint mango-acme → Context: acme-inbound; pjsip show registrations → Registered. Не Registered — это ваша проблема в мониторинге (п.4.4), не его консоли.

Экран 4 — "История и аналитика" (не новый сервис)

4 запроса по tenant_id из сессии, не BI:

звонков за день;
пропущенных;
средняя длительность;
доля проблемных (по категории из п.8).

График рисует фронтенд. Очереди analytics нет. Данные уже в calls.

8. Транскрибация и суммаризация — воркеры, не функции (неделя 5)

Не внутрь консоли, не внутрь app_db, не внутрь app_rcv_trns. Три отдельных воркера, у каждого свой retry, один не ломает другой.

Воркер	Есть/новый	Что делает	Добавка
app_snd_trns	есть	запись → Yandex Speech → transcription_id	фильтр "транскрибировать ли" — 3 строки по плану tenant (free — нет, pro — все, premium — только category='problem'). Не сервис, не настройка в консоли
app_rcv_trns	есть	опрос статуса → в call_transcriptions, не в calls	calls хранит только transcription_id + transcription_status
app_summary	новый	читает из очереди calls строки с transcription_status='done' и summary IS NULL, вызывает LLM/локальную модель, пишет summary в call_transcriptions	один под на 50 компаний, не по поду на компанию; свой retry, не трогает app_rcv_trns

Таблица call_transcriptions (call_id, tenant_id, text, summary, created_at) — отдельная, не в calls. Текст транскрибации 10–50 КБ на звонок в calls → через полгода история грузится 3 секунды. Миграция — сейчас, не когда там 2 млн строк.

Почему не в консоли по запросу. Клиент жмёт "сделать summary" → UPDATE calls SET summary_requested = 1 (или INSERT в summary_jobs), воркер забирает. HTTP-вызов из браузера в Yandex/LLM = 50 клиентов жмут одновременно → консоль висит. Воркер — один под, не 50.

Приёмка (п.7): app_summary обработал 100 готовых транскрибаций → в call_transcriptions 100 summary; app_rcv_trns не перезапускался; app_db не трогал очередь calls.

9. Привязка звонка к клиенту + справочник (неделя 5)
Таблица tenant_contacts (tenant_id, phone, name, email, tags). К Asterisk отношения не имеет. Asterisk не знает про CRM — и не должен.
Момент привязки — app_new_call (уже есть событие с caller): SELECT * FROM tenant_contacts WHERE tenant_id = :tenant_id AND phone = :caller. Нашли → contact_name в WebSocket + contact_id в calls. Не нашли → "незнакомый", клиент жмёт "это новый клиент" → INSERT.
Загрузка справочника — CSV в консоли → парсер → INSERT пачкой по 500 строк, не по строке на запрос (10 000 контактов не делают 10 000 INSERT), дедупликация по телефону ON DUPLICATE KEY UPDATE.
Приёмка (п.6): CSV 10 000 контактов → загрузка < 30 сек, ровно 10 000 строк, дубли схлопнуты. Звонок с номера из CSV — в истории имя клиента, не "незнакомый".
10. Вопрос, от которого зависит объём (ответить до кода — одно слово)

Клиент сам создаёт очереди и группы, или только наполняет готовые?

"Наполняет" (достаточно 90% кейсов мини-АТС) — realtime extensions не нужен вообще. Неделя 2: из 10 строк extconfig.conf уходит extensions => odbc и таблица extensions, остаётся 6 строк (PJSIP + queues / queue_members / voicemail). Экран 2 — 2 поля (файл + очередь), не строка в dialplan. Недели 3–4 — 2 дня, не 5. Стек — 10 сервисов, не 12 (app_signup без диалплан-части).
"Создаёт" (свой dialplan: "сначала 2001, потом все, потом голосовая почта с моим текстом") — realtime extensions + валидатор диалплана в app_signup (клиент не пишет Asterisk-синтаксис — только "если → то"). +1 неделя, не MVP.

Ответ "наполняет" → пересчитанный состав: extconfig.conf 6 строк, queues.conf пустой [general], экран 2 без слова "экстеншен", стек 10 сервисов.

11. Полный список приёмки (12 пунктов — без любого не сдаём)
Две компании, звонок у одной — вторая не видит ни события, ни строки в calls, ни файла записи. SQL-запросом, не взглядом.
Регистрация → 30 сек → pjsip show endpoint acme-2000 Context: acme-inbound (не пусто), pjsip show aors max_contacts ≥ 1, pjsip show registrations Registered. Ни одного reload в core show reloads.
Chrome без расширений / VPN → REGISTER → звонок на внутренний и городской; входящий не обрывается 60 сек (обрыв → rtcpMuxPolicy / direct_media=no, не "перезвони").
Клиент загрузил приветствие 800 КБ → через 10 сек звонок на его DID играет его файл; файл в /var/lib/asterisk/sounds/tenant/<tenant_id>/.
Клиент подключил транк → pjsip show endpoint mango-acme Context: acme-inbound; входящий с городского пришёл в его очередь, не в общий from-pstn.
CSV 10 000 контактов → < 30 сек, ровно 10 000 строк, дубли схлопнуты; звонок с номера из CSV — имя в истории.
app_summary обработал 100 транскрибаций → 100 summary в call_transcriptions; app_rcv_trns не перезапускался; app_db не трогал очередь.
calls за месяц (150 000 строк) — SELECT ... WHERE tenant_id = :t ORDER BY call_start DESC LIMIT 50 < 200 мс. Нет — индекс / партиция не сделаны.
docker compose down && docker compose up -d — все 12 (или 10 при "наполняет") healthy за < 90 сек.
docker compose kill app_ami → compose поднял за < 60 сек и /health показывает app_ami: "degraded", не "ok". ok — healthcheck врёт (процесс, не AMI) — не принимаем.
service_control.py отсутствует в репозитории (git ls-files | grep service_control — пусто). Файл есть — не принимаем: мёртвый груз возвращается.
5 операций (регистрация, +номер, +приветствие, +транк, +номер в очередь) → asterisk -rx "core show reloads" за 60 сек — пусто. Один reload = не сдали.
12. Риски — что проверить до кода, не "важно отметить"
Realtime читает БД при звонке, не при старте. MariaDB недоступна 10 сек (рестарт, failover) — Asterisk не найдёт endpoint / очередь / экстеншен, звонок упадёт. app_pm это не закрывал (сам бы упал). Закрывается не утилитой, а healthcheck-ом MariaDB (mysqladmin ping, не SELECT 1) + depends_on у всех 12 сервисов. Проверка до кода: compose down && compose up -d — в логах app_ami ни одной попытки подключения к AMI до того, как mariadb стал healthy. Есть — depends_on не у app_ami, первый звонок после каждого деплоя теряется.
external_media_address=asterisk резолвится в публичный IP из браузера клиента, не из вашей сети. nslookup asterisk с домашнего Wi-Fi. Не резолвится — WebRTC не поднимет медиа, чинить будете jsSIP.
Самоподписанный сертификат на 8089 — браузер не подключится. Let's Encrypt до первого теста.
5000 строк/день в calls — партиционирование при создании таблицы, не после первой жалобы. ALTER на 2 млн в проде = час простоя, а у вас звонки.
app_ami берёт tenant_id из Context, не из Channel. Первые 5 событий Newchannel — Context не пустой. Пустой = endpoint без context= → изоляция из недели 1 сломана молча. Проверка до регистрации первой компании.
Один Asterisk — один диск. Записи 50 компаний — единственный ресурс, не масштабируемый "добавить под". /var/spool/asterisk/recordings на NFS / S3 до первой регистрации. app_snd_trns уже умеет в Yandex Object Storage — используйте его, не пишите второй загрузчик. Переносить 2 ТБ задним числом — не задача на пятницу.
queues.conf — пустой [general], ноль очередей. Хоть одна очередь в файле → используется файл, не БД → клиент не может изменить её через консоль → возвращается queue reload → возвращается утилита. Это не мелочь, это возврат reload-а.
13. Что не меняется (не перепутать)
WebRTC-транспорт и сертификат — файлом, не Realtime (п.6.2).
app_summary — отдельный воркер; healthcheck — чтение очереди calls, не "процесс жив".
Записи — S3 / NFS до первой регистрации. Compose не переносит файлы.
app_ami — tenant_id из Context, не из Channel.
Ни одного pjsip reload / dialplan reload / queue reload — ни в signup, ни в консоли, ни в cron. Единственное исключение — добавление провайдера (ваша операция, раз в квартал, руками, не из утилиты — утилиты нет).


---

## Приложение. Решения по трём открытым пунктам (зафиксировано при реализации, неделя 1)

### 1. Пункт 2 приёмки: `Context: acme-inbound` -> принят как `tenant-internal`

ТЗ требует `pjsip show endpoint acme-2000` с `Context: acme-inbound`. При
варианте «наполняет» контекста на компанию нет вовсе: один общий
`tenant-internal`, принадлежность определяется по каналу
(`${TENANT_BY_ENDPOINT(${CHANNEL(endpoint)})}` -> `tenant_extensions`).

Смысл требования приёмки — «Context непустой», потому что пустой Context =
endpoint без `context=` = `app_ami` не сможет определить tenant, и изоляция
недели 1 ломается молча. Этот смысл сохранён и проверяется
(`scripts/acceptance.sh`, пункт 2). Требование к ИМЕНИ контекста снято как
следствие ответа «наполняет»: 50 копий одного диалплана вместо одной ветки и
50 строк в `tenant_context_map` вместо одной.

Если понадобится буквальный `acme-inbound` — это правка `ps_endpoints.context`
и добавление строк в `tenant_context_map`; диалплан менять не нужно, он уже
работает от данных.

### 2. `app_call/app.py` меняется, вопреки формулировке ТЗ п.2

ТЗ п.2 говорит про цепочку AMI-событий, но `tenant_id` в неё попадает именно
через `app_call`: `app_ami` ставит его в событие, `app_call` собирает из
события `call`-словарь в Redis и пересылает в очередь `calls`, `app_db` читает
его только из сообщения очереди. Без строки `'tenant_id': tenant_id` в
`dial_begin()` (`services/app_call/app.py:58-72`) `app_db` отклоняет 100%
звонков в `calls_dlq`. Изменение минимально и прозрачно: поле переносится, не
придумывается.

### 3. Партиционирование: `RANGE COLUMNS(call_start)` по месяцам, не LIST по tenant_id

`LIST (tenant_id)` требует, чтобы `tenant_id` входил в каждую уникальную
клавишу, то есть PK стал бы `(tenant_id, id)`. Это ломает весь существующий
код обращения к звонку по id:

- `services/app_rcv_trns/app.py` — `UPDATE calls ... WHERE transcription_id = %s`
- `services/app/pages/call_log.py` — выборка записи по `id`
- `services/app_snd_trns/app.py` — `UPDATE calls SET transcription_id = %s WHERE id = %s`
- `session.get(Call, id)` в консоли (заменён на явный фильтр, составной PK)

При `RANGE COLUMNS(call_start)` PK `(id, call_start)`: выборки по `id` остаются
валидны, а требование п.8 («`calls` за месяц») получает partition pruning —
читается один месяц, а не таблица. Фильтр компании покрывается
`INDEX(tenant_id, call_start)`. Подписание месяцев вперёд делает событие
`scc_calls_partitions` (initdb/04), а не утилита.

Скажите "наполняет" — и пункты 5.1, 5.3, 6.1, экран 2 пересчитываются на 6 строк extconfig.conf, без таблицы extensions, стек 10 сервисов, недели 3–4 — 2 дня. Это единственное слово, которое меняет объём; всё остальное в ТЗ от него не зависит.

---

## Приложение 2. Зафиксировано при реализации недели 2–3

### 4. Резолв tenant в `app_ami`: не по `Context`, а DID -> endpoint -> context

Пункт 3 п.12 («`app_ami` берёт tenant_id из Context, не из Channel») был
реализован буквально на неделе 1 и оказался неверным при второй компании.
Следствие ответа «наполняет»: контекст один на все компании (`tenant-internal`),
поэтому `Context -> tenant_id` перестаёт быть функцией — все компании
складывались бы в журнал первой, молча, без ошибки. Это ровно тот риск, который
п.12 запрещает.

Принято: порядок DID (`from-pstn` + `Exten`) -> endpoint из имени канала ->
`Context`, тот же, что в `func_odbc.conf`, чтобы Asterisk и AMI не расходились.
`tenant_context_map` остаётся и используется для общих/legacy контекстов.
Регрессия — `make test`, кейсы `internal by endpoint` и `other tenant same
context`.

### 5. Экраны 2 и 3 живут в консоли, а не в `app_signup`

П.6.1 и п.7 местами называют `app_signup` исполнителем загрузки приветствия и
INSERT-ов транка. Но все эти действия требуют сессию (`WHERE tenant_id =
:session`, п.7), а `app_signup` — публичный сервис без входа, и заводить в нём
вторую систему аутентификации значит удвоить поверхность.

Принято: `app_signup` делает регистрацию (в том числе первую строку
`tenant_inbound_config` и очередь), а изменение настроек — экраны 2 и 3
консоли. Оба пишут те же таблицы, поэтому проверка «ни одного reload»
(п.12) распространяется на оба и проверяется grep-ом по способу вызвать
Asterisk, а не по слову в комментариях.

### 6. «Куда» на экране 2 — чекбоксы номеров, а не один `<select>`

П.7 формулирует поле как «выпадающий список его номеров». Один выбор означал бы
очередь из одного члена, то есть мини-АТС без возможности «звонит всем».
Принято: список его же номеров (`WHERE tenant_id = :session`), несколько
отметок; состав очереди синхронизируется с `queuemember_table`. Слово
«экстеншен» по-прежнему не звучит, и диалплан клиент не пишет.

### 7. `users.is_admin`, и публичный `/register` консоли удалён

Меню «Конфигурация» открывалось условием `username == 'admin'`. Администратор
компании из `app_signup` входит по email, поэтому не увидел бы ни одного
настраиваемого экрана. Принято: колонка `users.is_admin` + декоратор
`@admin_required` на бэкенде (в меню роль только рисует ссылку).

Попутно удалён `/register` самой консоли: он создавал пользователя без
`tenant_id`, а `tenant_filter` при пустом tenant не накладывал фильтр вовсе —
то есть такой пользователь видел звонки всех компаний. Теперь отсутствие
компании = пустая выборка, а доступ «всем» возможен только явно
(`PLATFORM_ADMIN_ALL_TENANTS`).

### 8. `users` переехал в initdb

Единственная таблица, которую создавал `init_db()`, а не initdb. После того как
в регистрацию вошли два сервиса, порядок старта начал иметь значение. В initdb
она теперь `CREATE TABLE IF NOT EXISTS`, `init_db()` сохраняет её только для
запуска вне Docker; `scripts/check_schema.py` больше не делает для `users`
исключения.

### 9. Справка провайдеров — таблица `trunk_providers`

П.7 требует «выпадающий список — ваш справочник, не клиентский». Без таблицы
выборка была бы захардкожена в шаблоне и правилась бы релизом. Заводится
оператором площадки; клиент выбирает из неё, своего провайдера не добавляет —
это по-прежнему `pjsip.conf` + identify по домену.

### 10. TLS для WebRTC не включён молча

`transport-wss` без сертификата не стартует, а самоподписанный браузер
отклоняет без ошибки в логе SIP (п.6.2 предупреждает об этом). Поэтому
`http.conf` остаётся без `tlsenable`, а `make certs` генерирует dev-сертификат
и печатает точные строки для раскомментирования. В проде — Let's Encrypt.
Веб-телефон при этом сам проверяет `WSS_URL` на резолв и показывает
предупреждение, если тот указывает на внутреннее docker-имя.

### 11. Что не проверено в этой среде

Docker-демон поднят на неделе 3, но вытягивание образов шло на ~10 КБ/с, и
полный стек (`make up`) так и не был поднят: сборка не дошла до `app_*`.
Поэтому проверено на живой MariaDB (контейнер `mariadb:11` с примонтированным
`initdb/` — см. `make check-sql`, `make test-signup-db`): исполнение initdb,
исполнение миграции дважды, `CALL scc_ensure_calls_partitions(3)`, и реальные
INSERT-ы `app_signup.provision()` с последующим чтением. Это вскрыло 4 дефекта —
см. приложение 3; ни один не виделся статическими проверками.

По-прежнему НЕ проверено: Asterisk (диалплан, func_odbc, realtime-чтение,
`pjsip show endpoints`), RabbitMQ, Redis, веб-консоль под Flask, браузерный
WebRTC. Пункты 3, 5 и 12 приёмки требуют живого стека; пункты 1, 2 и 4 теперь
проверяемы без него.

---

## Приложение 3. Что нашла проверка на живой MariaDB

До этого пункта всё проверялось статически. Первый же запуск реальной MariaDB с
`initdb/` показал, что стек **не поднимался бы вообще**: база инициализируется с
ошибкой, а `app_signup` не пишет ни одной строки. Ниже — что именно сломано,
почему статика это не видит и чем это закрыто теперь.

### 12. `initdb/01`: колонка `match` без кавычек — база не создаётся

`psendpointid_ips.match` — зарезервированное слово MariaDB (`MATCH ... AGAINST`).
`CREATE TABLE` падал с `ERROR 1064` на строке 168, `docker-entrypoint-initdb.sh`
обрывался, и база оставалась пустой. Молча: контейнер mariadb при этом может
выглядеть запущенным, а `depends_on: service_healthy` не спасает — healthcheck
проходит по `mariadb-admin ping`, который отвечает и на пустой базе.

Имя колонки переименовать нельзя — его требует sorcery. Закрыто обратными
кавычками, как в эталонном `pjsip_config_mysql.sql`.

### 13. `migrations/2026-12-11`: три дефекта, обрывающие миграцию на середине

Миграция — единственный путь для уже поднятой недельной базы, и она падала
трижды подряд (дальше по файлу ошибки не видны, пока не уйдут предыдущие):

* `tenant_inbound_config` была обрезана на `recording TINYINT(1) ... ,` — без
  `PRIMARY KEY`, без закрывающей скобки и без `;`. Клиент склеивал её со
  следующим `CREATE TABLE` → `ERROR 1064`.
* `INSERT INTO tenant_contacts ... FROM contacts` — легаси-таблицы `contacts` в
  текущей схеме нет вовсе (`ERROR 1146`). На чистой базе миграция вставала и не
  доходила до `users`/`calls`.
* `SELECT c.transcription, c.dialog FROM calls` — этих колонок в свежей схеме нет,
  они были только в одно-tenant версии (`ERROR 1054`). Обрыв происходил **до**
  перестроения PK и `PARTITION BY`, то есть `calls` оставалась непартиционированной.

Переносы `contacts` и `transcription` нужны только на старой базе, поэтому оба
обёрнуты в проверку `information_schema` — тем же приёмом, что и остальные шаги
этого файла. Хвост-дубликат `tenant_inbound_config` в конце файла удалён.

Проверено: миграция прогоняется дважды подряд без ошибок на уже инициализированной
базе (идемпотентность).

### 14. `app_signup`: `with conn:` в PyMySQL 1.1+ закрывает соединение, а не коммитит

Главный дефект недели. В PyMySQL 1.4.6:

```python
def __exit__(self, exc_info, *exce_info):
    del exc_info
    self.close()          # <-- НЕ commit()
```

В `register()` стояло `with conn:` вокруг `provision()` с `conn.commit()` после
блока. Последовательность: `provision()` выполняет INSERT-ы в незакрытой
транзакции → выход из `with` **закрывает** соединение → сервер откатывает всё →
`conn.commit()` бросает `InterfaceError(0, '')` → он ловится как
`pymysql.MySQLError` → ответ **500 «Не удалось завершить регистрацию»**.

То есть регистрация не работала никогда, при этом компания не создавалась — а
повторная попытка на следующем запросе могла показать `SlugTaken` лишь в том
случае, если бы строки остались (не остаются). Симптом для клиента: «сервис
временнно недоступен» на валидной форме.

Статически не видно ничем: код корректен синтаксически, `check_schema` и
`test_logic` к БД не подключаются, `compileall` проходил. Поймано только
исполнением `provision()` против живой базы: `SELECT` внутри транзакции видит
строку, `SELECT` из нового соединения — `0`.

Закрыто явным ведением транзакции (`commit` после `provision`, `rollback` в
`except`, `close` в `finally`). Других `with conn:` в репозитории нет.

### 15. Что теперь проверяется автоматически

Два новых дешёвых гейта, не требующих сборки стека:

* `make check-sql` — поднимает `mariadb:11` с примонтированным `initdb/`, ждёт
  завершения entrypoint, печатает ошибки и состояние схемы (таблицы, партиции,
  событие, `users.is_admin`, `tenant_extensions.provider_id`, строки
  `trunk_providers`), затем прогоняет миграцию дважды.
* `make test-signup-db` — вызывает настоящий `app_signup.provision()` против
  живой схемы и читает результат новым соединением (то есть проверяется именно
  COMMIT, а не видимость внутри собственной транзакции): 24 проверки, включая
  кириллицу в `tenants.name`, `is_admin`, непустую очередь, привязку DID,
  уникальность `endpoint_id` между компаниями и откат при конфликте slug.

### 16. Подозрение, которое не подтвердилось (чтобы не «починили» потом)

`extconfig.conf` объявляет семьи `psdomainaliases` и `psendpointid_ips` — без
подчёркиваний, в отличие от `ps_aors`/`ps_auths` из документации Asterisk.
Выглядит как опечатка, из-за которой domain alias и identify по IP не читались бы
из БД. Проверено: `res_pjsip_config_realtime` (модуль, который эти имена
захардкоживает) в репозитории не используется — связка задана в `sorcery.conf`
(`domain_alias=realtime,psdomainaliases`, `identify=realtime,psendpointid_ips`),
а `extconfig.conf` переводит имя семьи в имя таблицы. Имена самосогласованы во
всех трёх местах, расхождения нет.


