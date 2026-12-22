-- ============================================================================
-- 01-realtime-asterisk.sql
-- Realtime-таблицы Asterisk (PJSIP / queues / voicemail).
--
-- ИМЕНА КОЛОНОК СВЕРЕНЫ С ИСТОЧНИКАМИ ASTERISK 22 (не выдуманы):
--
--  * apps/app_queue.c:4188  ast_load_realtime("queues", "name", queuename, ...)
--        -> в таблице очередей колонка называется "name".
--  * apps/app_queue.c:4190  ast_load_realtime_multientry("queue_members",
--        "interface LIKE", "%", "queue_name", queuename, ...)
--        -> в таблице членов очереди колонки "queue_name" и "interface"
--           (НЕ interface_name).
--  * apps/app_queue.c:12276 ast_realtime_require_field("queue_members",
--        "paused", RQ_INTEGER1, 1, "uniqueid", RQ_UINTEGER2, 5,
--        "reason_paused", RQ_CHAR, 80, SENTINEL)
--        -> ЭТИ ТРИ ПОЛЯ ОБЯЗАТЕЛЬНЫ: без них app_queue отказывается грузить
--           realtime-очереди. Типы и размеры ниже соблюдены.
--  * apps/app_queue.c, комментарий к queue_set_param():
--        "The failunknown flag is set for config files (and static realtime)
--         ... It is cleared for dynamic realtime to allow extra fields in the
--         tables."
--        -> доп. колонка tenant_id в queues/queue_members разрешена и молча
--           игнорируется Asterisk.
--  * apps/app_queue.c, find_load_queue_rt_friendly(): имя колонки realtime
--        преобразуется '_' -> '-' перед сопоставлением с опцией. Поэтому для
--        опций с дефисом (announce-frequency) колонка = announce_frequency,
--        а для опций без дефиса (servicelevel, memberdelay,
--        penaltymemberslimit, wrapuptime, timeoutpriority) дефисы/подчёркивания
--        в имени колонки НЕЛЬЗЯ.
--  * res/res_pjsip/pjsip_configuration.c:2433
--        ast_sorcery_object_field_register(sorcery, "endpoint", "tenantid", ...)
--     contrib/ast-db-manage/config/versions/655054a68ad5_add_pjsip_tenantid.py
--        op.add_column('ps_endpoints', sa.Column('tenantid', sa.String(80)))
--        -> у endpoint есть ШТАТНОЕ поле tenantid: в ps_endpoints используется
--           оно, а не вымышленный tenant_id (иначе sorcery ругается).
--
-- Граница по ТЗ п.5.2: транспорты и identify по домену провайдера остаются
-- ФАЙЛОМ (pjsip.conf) — в БД их нет.
--
-- Отступление от ТЗ п.5.3 (осознанное, задокументировано): индекс по tenant
-- сделан в ps_endpoints (штатная колонка tenantid). В ps_auths / ps_aors /
-- ps_endpoint_id_ips колонка tenant_id НЕ добавлена: sorcery не знает такого
-- поля у auth/aor/identify, и на ~500 объектах это даёт поток предупреждений.
-- Привязка этих строк к tenant идёт через tenant_extensions.endpoint_id
-- (там INDEX(tenant_id) есть) — цель п.5.3 (нет полного сканирования) достигается.
-- ============================================================================

SET NAMES utf8mb4;

-- ---------------------------------------------------------------- ps_endpoints
CREATE TABLE ps_endpoints (
    id                            VARCHAR(80)  NOT NULL,
    transport                     VARCHAR(40)  DEFAULT NULL,
    aors                          VARCHAR(200) DEFAULT NULL,
    auth                          VARCHAR(40)  DEFAULT NULL,
    context                       VARCHAR(40)  DEFAULT NULL,
    description                   VARCHAR(255) DEFAULT NULL,
    setvar                        VARCHAR(256) DEFAULT NULL,
    disallow                      VARCHAR(200) DEFAULT NULL,
    allow                         VARCHAR(200) DEFAULT NULL,
    allow_subscribe               VARCHAR(20)  DEFAULT NULL,
    direct_media                  VARCHAR(20)  DEFAULT NULL,
    media_address                 VARCHAR(80)  DEFAULT NULL,
    named_callerid                VARCHAR(80)  DEFAULT NULL,
    callerid                      VARCHAR(256) DEFAULT NULL,
    callerid_privacy              VARCHAR(40)  DEFAULT NULL,
    callerid_tag                  VARCHAR(40)  DEFAULT NULL,
    record_on_feature             VARCHAR(50)  DEFAULT NULL,
    record_off_feature            VARCHAR(50)  DEFAULT NULL,
    language                      VARCHAR(40)  DEFAULT NULL,
    tos_audio                     INT          DEFAULT NULL,
    tos_video                     INT          DEFAULT NULL,
    rtp_ptime                     INT          DEFAULT NULL,
    rtp_symmetric                 VARCHAR(20)  DEFAULT NULL,
    rtp_ipv6                      VARCHAR(20)  DEFAULT NULL,
    rtp_engine                    VARCHAR(40)  DEFAULT NULL,
    force_rtp_codec               VARCHAR(20)  DEFAULT NULL,
    rewrite_contact               VARCHAR(20)  DEFAULT NULL,
    force_rewrite_contact_channel VARCHAR(20)  DEFAULT NULL,
    media_use_received_transport  VARCHAR(20)  DEFAULT NULL,
    sdp_owner                     VARCHAR(40)  DEFAULT NULL,
    sdp_session                   VARCHAR(40)  DEFAULT NULL,
    sip_cid_type                  VARCHAR(20)  DEFAULT NULL,
    dtls_auto_generate_cert       VARCHAR(20)  DEFAULT NULL,
    dtls_setup                    VARCHAR(40)  DEFAULT NULL,
    dtls_verify                   VARCHAR(40)  DEFAULT NULL,
    media_encryption              VARCHAR(40)  DEFAULT NULL,
    webrtc                        VARCHAR(20)  DEFAULT NULL,
    use_avpf                      VARCHAR(20)  DEFAULT NULL,
    rtcp_mux                      VARCHAR(20)  DEFAULT NULL,
    ice_support                   VARCHAR(20)  DEFAULT NULL,
    allow_overlap                 VARCHAR(20)  DEFAULT NULL,
    acl                           VARCHAR(40)  DEFAULT NULL,
    bind_rtp_to_media_address     VARCHAR(20)  DEFAULT NULL,
    allow_transfer                VARCHAR(40)  DEFAULT NULL,
    send_diversion                VARCHAR(20)  DEFAULT NULL,
    send_rpid                     VARCHAR(20)  DEFAULT NULL,
    send_pai                      VARCHAR(20)  DEFAULT NULL,
    trust_id_inbound              VARCHAR(20)  DEFAULT NULL,
    trust_id_outbound             VARCHAR(20)  DEFAULT NULL,
    preferred_codec_only          VARCHAR(20)  DEFAULT NULL,
    asymmetric_rtp_codec          VARCHAR(20)  DEFAULT NULL,
    respond_to_100rel             VARCHAR(20)  DEFAULT NULL,
    disable_transaction_check     VARCHAR(20)  DEFAULT NULL,
    timers                        VARCHAR(20)  DEFAULT NULL,
    dtmf_mode                     VARCHAR(20)  DEFAULT NULL,
    follow_early_media            VARCHAR(20)  DEFAULT NULL,
    use_callid                    VARCHAR(20)  DEFAULT NULL,
    ignore_uri_user_options       VARCHAR(20)  DEFAULT NULL,
    from_domain                   VARCHAR(80)  DEFAULT NULL,
    from_user                     VARCHAR(80)  DEFAULT NULL,
    user_eq_phone                 VARCHAR(20)  DEFAULT NULL,
    moh_suggest                   VARCHAR(80)  DEFAULT NULL,
    outbound_proxy                VARCHAR(80)  DEFAULT NULL,
    aggregate_mwi                 VARCHAR(20)  DEFAULT NULL,
    device_state                  VARCHAR(40)  DEFAULT NULL,
    disconnect_policy             VARCHAR(40)  DEFAULT NULL,
    t38_udptl                     VARCHAR(20)  DEFAULT NULL,
    tenantid                      VARCHAR(80)  DEFAULT NULL,
    PRIMARY KEY (id),
    KEY idx_ps_endpoints_tenantid (tenantid),
    KEY idx_ps_endpoints_context (context)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

-- -------------------------------------------------------------------- ps_auths
CREATE TABLE ps_auths (
    id        VARCHAR(80) NOT NULL,
    auth_type VARCHAR(20) DEFAULT NULL,
    nonce     VARCHAR(80) DEFAULT NULL,
    username  VARCHAR(80) DEFAULT NULL,
    password  VARCHAR(80) DEFAULT NULL,
    md5_cred  VARCHAR(80) DEFAULT NULL,
    realm     VARCHAR(80) DEFAULT NULL,
    PRIMARY KEY (id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

-- --------------------------------------------------------------------- ps_aors
CREATE TABLE ps_aors (
    id                       VARCHAR(80)  NOT NULL,
    contact                  VARCHAR(256) DEFAULT NULL,
    default_expiration       INT          DEFAULT NULL,
    mailboxes                VARCHAR(80)  DEFAULT NULL,
    max_contacts             INT          DEFAULT NULL,
    minimum_ttl              INT          DEFAULT NULL,
    maximum_ttl              INT          DEFAULT NULL,
    remove_existing          VARCHAR(20)  DEFAULT NULL,
    qualify_frequency        INT          DEFAULT NULL,
    qualify_timeout          DOUBLE       DEFAULT NULL,
    authenticate_qualify     VARCHAR(20)  DEFAULT NULL,
    contact_expiration_order VARCHAR(40)  DEFAULT NULL,
    PRIMARY KEY (id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

-- ----------------------------------------------------------- psdomainaliases
-- Имя таблицы = имя семьи в extconfig.conf (ТЗ п.5.1).
CREATE TABLE psdomainaliases (
    id         VARCHAR(40) NOT NULL,
    domain     VARCHAR(80) DEFAULT NULL,
    subdomains VARCHAR(80) DEFAULT NULL,
    PRIMARY KEY (id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

-- ---------------------------------------------------------- psendpointid_ips
-- identify по IP/домену провайдера. ЗАПОЛНЯЕМ МЫ (ТЗ п.5.2: добавление
-- провайдера — наша операция раз в квартал), но держать в БД нельзя —
-- при identify по домену нужен reload. Держим пустой таблицей-заготовкой:
-- фактические identify провайдеров остаются в pjsip.conf.
--
-- `match` в кавычках ОБЯЗАТЕЛЬНО: MATCH — зарезервированное слово MariaDB
-- (MATCH ... AGAINST), без кавычек CREATE TABLE падает с ERROR 1064 и весь
-- initdb обрывается, то есть база не поднимается вообще. Имя колонки не
-- переименовывается: его требует sorcery (res_pjsip), см. pjsip_config_mysql.sql.
CREATE TABLE psendpointid_ips (
    id          VARCHAR(40) NOT NULL,
    endpoint    VARCHAR(40) DEFAULT NULL,
    `match`     VARCHAR(80) DEFAULT NULL,
    prune       VARCHAR(40) DEFAULT NULL,
    srv_lookups VARCHAR(40) DEFAULT NULL,
    dns_lookups VARCHAR(16) DEFAULT NULL,
    PRIMARY KEY (id),
    KEY idx_ps_identify_endpoint (endpoint)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

-- ----------------------------------------------------------------- ps_contacts
-- Реалтайм-контакты (ТЗ п.5.1): id = имя AOR'а + хеш контакта.
--
-- Схема досталась от старой версии Asterisk и была нерабочей: registrar этой
-- сборки пишет 16 колонок, из которых здесь не было девяти, а id был VARCHAR(40) при ключе вида
-- «<aor>^3B@<hash>». Эффект — «SQL Prepare failed» / «Data too long for column
-- 'id'» / «Unable to bind contact ... to AOR ...»: REGISTER проходил авторизацию,
-- получал 200 OK, но контакт не связывался НИ У ОДНОГО клиента. Веб-телефон не
-- работал не из-за сертификата и не из-за ICE — endpoint было некуда звать.
-- Колонки и типы выверены по сообщениям живого Asterisk 22.8 (messages.log),
-- миграция для существующих томов:
-- services/mariadb/migrations/2026-12-18-ps-contacts-columns.sql
CREATE TABLE ps_contacts (
    id                 VARCHAR(256) NOT NULL,
    -- contact/tags/expiration — наследие старой схемы; sorcery читает SELECT *
    -- и лишние поля игнорирует, поэтому оставлены, а не удалены.
    contact            VARCHAR(256) DEFAULT NULL,
    tags               VARCHAR(80)  DEFAULT NULL,
    expiration         BIGINT       DEFAULT NULL,
    uri                VARCHAR(256) DEFAULT NULL,
    expiration_time    BIGINT       DEFAULT NULL,
    endpoint           VARCHAR(256) DEFAULT NULL,
    call_id            VARCHAR(256) DEFAULT NULL,
    reg_server         VARCHAR(256) DEFAULT NULL,
    outbound_proxy     VARCHAR(256) DEFAULT NULL,
    path               VARCHAR(256) DEFAULT NULL,
    -- Флаги — строки: sorcery передаёт 'true'/'false', на TINYINT MariaDB
    -- отвечает «Incorrect integer value: 'false'».
    prune_on_boot      VARCHAR(10)  DEFAULT NULL,
    authenticate_qualify VARCHAR(10) DEFAULT NULL,
    qualify_2xx_only   VARCHAR(10)  DEFAULT NULL,
    qualify_frequency  INT          DEFAULT NULL,
    qualify_timeout    DOUBLE       DEFAULT NULL,
    roundtrip_usec     DOUBLE       DEFAULT NULL,
    user_agent         VARCHAR(256) DEFAULT NULL,
    via_addr           VARCHAR(60)  DEFAULT NULL,
    via_port           INT          DEFAULT NULL,
    PRIMARY KEY (id),
    KEY idx_ps_contacts_expiration (expiration_time)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

-- ------------------------------------------------------------------- queue_table
-- Семья "queues" -> таблица queue_table (имя задаётся в extconfig.conf).
-- app_queue читает её как ast_load_realtime("queues", "name", queuename),
-- поэтому обязательная колонка — name. Имена опций: '_' в имени колонки
-- превращается в '-', значит дефисные опции пишутся через подчёркивание
-- (announce_frequency -> announce-frequency), а цельные — слитно
-- (servicelevel, memberdelay, penaltymemberslimit, wrapuptime,
--  timeoutpriority, joinempty, leavewhenempty, reportholdtime).
-- Лишние колонки (tenant_id) динамическим realtime разрешены явно.
--
-- ВАЖНО: eventmemberstatus / eventwhencalled — опции [general], а не очереди.
-- В исходном queue_operators.conf они стояли внутри очереди, и Asterisk писал
-- "Unknown keyword in queue 'operators'" (см. var/asterisk/log/messages).
-- Здесь их нет намеренно.
CREATE TABLE queue_table (
    name                        VARCHAR(128) NOT NULL,
    tenant_id                   VARCHAR(32)  DEFAULT NULL,
    context                     VARCHAR(80)  DEFAULT NULL,
    musicclass                  VARCHAR(80)  DEFAULT NULL,
    announce                    VARCHAR(255) DEFAULT NULL,
    timeout                     INT          DEFAULT NULL,
    strategy                    VARCHAR(16)  DEFAULT NULL,
    retry                       INT          DEFAULT NULL,
    wrapuptime                  INT          DEFAULT NULL,
    maxlen                      INT          DEFAULT NULL,
    servicelevel                INT          DEFAULT NULL,
    memberdelay                 INT          DEFAULT NULL,
    penaltymemberslimit         INT          DEFAULT NULL,
    weight                      INT          DEFAULT NULL,
    joinempty                   VARCHAR(255) DEFAULT NULL,
    leavewhenempty              VARCHAR(255) DEFAULT NULL,
    autofill                    VARCHAR(16)  DEFAULT NULL,
    autopause                   VARCHAR(16)  DEFAULT NULL,
    ringinuse                   VARCHAR(16)  DEFAULT NULL,
    reportholdtime              VARCHAR(16)  DEFAULT NULL,
    timeoutrestart              VARCHAR(16)  DEFAULT NULL,
    timeoutpriority             VARCHAR(16)  DEFAULT NULL,
    setinterfacevar             VARCHAR(16)  DEFAULT NULL,
    setqueuevar                 VARCHAR(16)  DEFAULT NULL,
    setqueueentryvar            VARCHAR(16)  DEFAULT NULL,
    membergosub                 VARCHAR(80)  DEFAULT NULL,
    monitor_type                VARCHAR(16)  DEFAULT NULL,
    monitor_format              VARCHAR(16)  DEFAULT NULL,
    announce_frequency          INT          DEFAULT NULL,
    announce_holdtime           VARCHAR(16)  DEFAULT NULL,
    announce_position           VARCHAR(16)  DEFAULT NULL,
    announce_position_limit     INT          DEFAULT NULL,
    announce_to_first_user      VARCHAR(16)  DEFAULT NULL,
    min_announce_frequency      INT          DEFAULT NULL,
    announce_round_seconds      INT          DEFAULT NULL,
    periodic_announce           VARCHAR(255) DEFAULT NULL,
    periodic_announce_frequency INT          DEFAULT NULL,
    queue_youarenext            VARCHAR(80)  DEFAULT NULL,
    queue_thereare              VARCHAR(80)  DEFAULT NULL,
    queue_callswaiting          VARCHAR(80)  DEFAULT NULL,
    queue_holdtime              VARCHAR(80)  DEFAULT NULL,
    queue_minutes               VARCHAR(80)  DEFAULT NULL,
    queue_seconds               VARCHAR(80)  DEFAULT NULL,
    queue_thankyou              VARCHAR(80)  DEFAULT NULL,
    queue_reporthold            VARCHAR(80)  DEFAULT NULL,
    description                 VARCHAR(255) DEFAULT NULL,
    PRIMARY KEY (name),
    KEY idx_queue_table_tenant_id (tenant_id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;


-- ----------------------------------------------------------- queuemember_table
-- Семья "queue_members" -> таблица queuemember_table.
-- Колонки именно такие (app_queue.c:4190 и :12276):
--   queue_name, interface, uniqueid, paused, reason_paused
--   (+ membername, state_interface, penalty, wrapuptime, ringinuse)
-- app_queue при загрузке модуля проверяет наличие paused / uniqueid /
-- reason_paused и отказывается работать с realtime-очередями без них.
-- Именно из-за "queue_name" здесь нельзя назвать колонку "name".
CREATE TABLE queuemember_table (
    uniqueid        INT UNSIGNED NOT NULL AUTO_INCREMENT,
    queue_name      VARCHAR(128) NOT NULL,
    tenant_id       VARCHAR(32)  DEFAULT NULL,
    interface       VARCHAR(128) NOT NULL,
    membername      VARCHAR(128) DEFAULT NULL,
    state_interface VARCHAR(128) DEFAULT NULL,
    paused          TINYINT      NOT NULL DEFAULT 0,
    penalty         INT          DEFAULT NULL,
    wrapuptime      INT          DEFAULT NULL,
    ringinuse       VARCHAR(16)  DEFAULT NULL,
    reason_paused   VARCHAR(80)  DEFAULT NULL,
    PRIMARY KEY (uniqueid),
    KEY idx_qm_queue_name (queue_name),
    KEY idx_qm_tenant_id (tenant_id),
    KEY idx_qm_interface (interface)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

-- ------------------------------------------------------------------- voicemail
-- Семья "voicemail". Поля соответствуют шаблону app_voicemail (realtime).
CREATE TABLE voicemail (
    id              INT UNSIGNED NOT NULL AUTO_INCREMENT,
    tenant_id       VARCHAR(32)  DEFAULT NULL,
    context         VARCHAR(80)  NOT NULL,
    mailbox         VARCHAR(80)  NOT NULL,
    password        VARCHAR(80)  NOT NULL,
    fullname        VARCHAR(80)  DEFAULT NULL,
    alias           VARCHAR(80)  DEFAULT NULL,
    email           VARCHAR(80)  DEFAULT NULL,
    pager           VARCHAR(80)  DEFAULT NULL,
    tz              VARCHAR(80)  DEFAULT NULL,
    attach          VARCHAR(80)  DEFAULT NULL,
    saycid          VARCHAR(80)  DEFAULT NULL,
    cidname         VARCHAR(80)  DEFAULT NULL,
    dst             VARCHAR(80)  DEFAULT NULL,
    filefmt         VARCHAR(80)  DEFAULT NULL,
    language        VARCHAR(80)  DEFAULT NULL,
    deletevoicemail VARCHAR(80)  DEFAULT NULL,
    volgain         VARCHAR(80)  DEFAULT NULL,
    sayduration     INT          DEFAULT NULL,
    duration        INT          DEFAULT NULL,
    review          VARCHAR(80)  DEFAULT NULL,
    tmpgreeting     VARCHAR(80)  DEFAULT NULL,
    opergreeting    VARCHAR(80)  DEFAULT NULL,
    envelope        VARCHAR(80)  DEFAULT NULL,
    fromstring      VARCHAR(80)  DEFAULT NULL,
    callback        VARCHAR(80)  DEFAULT NULL,
    flag            VARCHAR(80)  DEFAULT NULL,
    dialout         VARCHAR(80)  DEFAULT NULL,
    maxmsgs         INT          DEFAULT NULL,
    PRIMARY KEY (id),
    UNIQUE KEY uq_vm_context_mailbox (context, mailbox),
    KEY idx_vm_tenant_id (tenant_id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;


