-- ============================================================================
-- 02-saas.sql — таблицы SaaS-слоя (наши, не Asterisk).
--
-- variant "наполняет" (ТЗ п.10): таблицы extensions НЕТ. Входящий звонок
-- маршрутизируется статическим generic-диалпланом, который читает эти таблицы
-- через func_odbc в момент звонка. dialplan reload не нужен.
-- ============================================================================

SET NAMES utf8mb4;

-- ------------------------------------------------------------ trunk_providers
-- Справочник операторов связи (ТЗ п.7, экран 3): «выпадающий список — ваш,
-- не клиентский». Клиент выбирает провайдера из готового списка; своего
-- добавить не может — это означает правку pjsip.conf (identify по домену),
-- а она остаётся операцией оператора площадки.
CREATE TABLE trunk_providers (
    id         INT          NOT NULL AUTO_INCREMENT,
    name       VARCHAR(100) NOT NULL,
    host       VARCHAR(200) NOT NULL,          -- sip.mango-office.ru
    port       INT          NOT NULL DEFAULT 5060,
    scheme     VARCHAR(10)  NOT NULL DEFAULT 'sip',
    allow      VARCHAR(100) NOT NULL DEFAULT 'alaw,ulaw',
    description VARCHAR(255) NULL,
    active     TINYINT(1)   NOT NULL DEFAULT 1,
    created_at DATETIME     NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at DATETIME     NOT NULL DEFAULT CURRENT_TIMESTAMP
                           ON UPDATE CURRENT_TIMESTAMP,
    PRIMARY KEY (id),
    UNIQUE KEY uq_tp_name (name)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

-- Демо-запись, чтобы выпадающий список на экране 3 был не пустым до того,
-- как площадка внесёт своих провайдеров. Реальные данные — правкой таблицы.
INSERT INTO trunk_providers (name, host, port, scheme, allow)
VALUES ('Mango Office', 'sip.mango-office.ru', 5060, 'sip', 'alaw,ulaw'),
       ('SIP Club', 'sip.sipclub.ru', 5060, 'sip', 'alaw,ulaw,g729'),
       ('Local test trunk', 'asterisk', 5060, 'sip', 'alaw,ulaw,opus')
ON DUPLICATE KEY UPDATE host = VALUES(host);

-- ---------------------------------------------------------------------- users
-- Раньше таблицу создавал init_db() из app_client через create_all. Теперь она
-- здесь: в регистрации компании участвуют ДВА сервиса (app_signup пишет
-- учётку администратора компании, app_client — операторов), и второй не должен
-- зависеть от того, успел ли первый поднять схему. init_db() оставил
-- CREATE TABLE IF NOT EXISTS только для запуска вне Docker.
CREATE TABLE IF NOT EXISTS users (
    id              INT          NOT NULL AUTO_INCREMENT,
    tenant_id       VARCHAR(32)  DEFAULT NULL,   -- NULL = технический админ
    username        VARCHAR(50)  NOT NULL,
    fio             VARCHAR(200) NOT NULL DEFAULT '',
    phone           VARCHAR(11)  NOT NULL DEFAULT '',
    password_hash   VARCHAR(256) NOT NULL,
    -- Роль отдельным полем, а не сравнением username == 'admin': администратор
    -- компании, созданный при регистрации, входит по email, и проверка по имени
    -- навсегда закрыла бы ему доступ к собственным номерам и транкам.
    is_admin        TINYINT(1)   NOT NULL DEFAULT 0,
    updated_at      DATETIME     NOT NULL DEFAULT CURRENT_TIMESTAMP
                                 ON UPDATE CURRENT_TIMESTAMP,
    PRIMARY KEY (id),
    UNIQUE KEY uq_users_username (username),
    KEY idx_users_tenant_id (tenant_id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

-- ------------------------------------------------------------- call_categories
-- Справочник категорий звонков (был создан SQLAlchemy-ом, теперь здесь:
-- на него ссылается calls.category_id и на нём считается доля проблемных).
CREATE TABLE call_categories (
    id   INT          NOT NULL AUTO_INCREMENT,
    name VARCHAR(100) NOT NULL,
    slug VARCHAR(32) DEFAULT NULL,
    -- updated_at есть: модель CallCategory наследует Base, который её добавляет.
    updated_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP
                         ON UPDATE CURRENT_TIMESTAMP,
    PRIMARY KEY (id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

INSERT INTO call_categories (id, name, slug)
VALUES (1, 'Продажа', NULL), (2, 'Претензия', NULL), (3, 'Техническая поддержка', NULL),
       (4, 'Консультация', NULL), (9001, 'Проблема', 'problem')
ON DUPLICATE KEY UPDATE name = VALUES(name), slug = VALUES(slug);

-- ------------------------------------------------------------------- tenants
CREATE TABLE tenants (
    id                 VARCHAR(32)  NOT NULL,            -- slug: acme
    name               VARCHAR(200) NOT NULL,
    plan               ENUM('free','pro','premium') NOT NULL DEFAULT 'free',
    status             ENUM('trial','active','suspended') NOT NULL DEFAULT 'trial',
    max_extensions     INT          NOT NULL DEFAULT 5,
    max_trunks         INT          NOT NULL DEFAULT 1,
    monthly_call_limit INT          NOT NULL DEFAULT 100,
    email              VARCHAR(200) DEFAULT NULL,
    -- Правка Е (ТЗ п.3/п.6.1): JWT выпускает app_signup, в БД лежит только
    -- хэш. Показывается один раз при выпуске — поэтому восстановить токен
    -- нельзя, можно только перевыпустить. Ротация = перезапись хэша, старый
    -- JWT сразу перестаёт проходить проверку (приёмка п.20).
    api_token_hash        CHAR(64)     DEFAULT NULL,   -- sha256 hex
    api_token_created_at  DATETIME     DEFAULT NULL,
    created_at         DATETIME     NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at         DATETIME     NOT NULL DEFAULT CURRENT_TIMESTAMP
                                     ON UPDATE CURRENT_TIMESTAMP,
    PRIMARY KEY (id),
    KEY idx_tenants_status (status)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

-- ---------------------------------------------------------- tenant_context_map
-- ДВЕ КОЛОНКИ (ТЗ п.3): context -> tenant_id. Заполняется при регистрации.
-- app_ami берёт Context из события Newchannel и по этой таблице ставит
-- tenant_id. Если контекста нет в карте — событие уходит без tenant_id и
-- app_db его ОТКЛОНЯЕТ (не пишет молча в 'system').
CREATE TABLE tenant_context_map (
    context   VARCHAR(80) NOT NULL,
    tenant_id VARCHAR(32) NOT NULL,
    PRIMARY KEY (context),
    KEY idx_tcm_tenant_id (tenant_id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

-- -------------------------------------------------------------- tenant_did_map
-- Городской номер (DID) -> tenant. Читается диалпланом через func_odbc.
CREATE TABLE tenant_did_map (
    did       VARCHAR(24) NOT NULL,
    tenant_id VARCHAR(32) NOT NULL,
    trunk_endpoint VARCHAR(80) DEFAULT NULL,
    created_at DATETIME   NOT NULL DEFAULT CURRENT_TIMESTAMP,
    PRIMARY KEY (did),
    KEY idx_tdm_tenant_id (tenant_id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

-- ---------------------------------------------------------- tenant_extensions
-- Справочник внутренних номеров tenant-а. endpoint_id = "<tenant>-<exten>",
-- поэтому endpoint-ы разных tenant-ов не конфликтуют в ps_endpoints.
--
-- fio/department держатся ЗДЕСЬ, а не в ps_endpoints: у sorcery нет таких
-- полей endpoint-а, и колонка в ps_endpoints — это либо «Could not find
-- option suitable for category», либо молча игнорируемый мусор.
-- ps_endpoints остаётся таблицей Asterisk, человекочитаемые поля — наши.
CREATE TABLE tenant_extensions (
    tenant_id      VARCHAR(32) NOT NULL,
    exten          VARCHAR(5)  NOT NULL,
    endpoint_id    VARCHAR(80) NOT NULL,
    username       VARCHAR(80) NOT NULL,
    password       VARCHAR(16) NOT NULL,
    callerid       VARCHAR(80) NOT NULL,
    fio            VARCHAR(200) NOT NULL DEFAULT '',
    department     VARCHAR(100) NOT NULL DEFAULT '',
    webrtc_enabled TINYINT(1)  NOT NULL DEFAULT 1,
    is_trunk       TINYINT(1)  NOT NULL DEFAULT 0,
    -- Только для is_trunk=1: ссылка на справочник площадки. Держим её здесь,
    -- а не в ps_endpoints: у sorcery нет поля «провайдер», а экрану «Транки»
    -- нужно показывать имя провайдера рядом с номером.
    provider_id    INT         DEFAULT NULL,
    -- Связь с аккаунтом консоли (users.id): один сотрудник = один человек.
    -- Nullable — номер без аккаунта и аккаунт без номера допустимы.
    user_id        INT         DEFAULT NULL,
    created_at     DATETIME    NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at     DATETIME    NOT NULL DEFAULT CURRENT_TIMESTAMP
                              ON UPDATE CURRENT_TIMESTAMP,
    PRIMARY KEY (tenant_id, exten),
    UNIQUE KEY uq_te_endpoint_id (endpoint_id),
    KEY idx_te_tenant_id (tenant_id),
    KEY idx_te_department (tenant_id, department),
    KEY idx_te_user_id (user_id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

-- ------------------------------------------------------- tenant_inbound_config
-- ЗАМЕНА «строки в realtime extensions» (ТЗ п.6.1/экран 2) для варианта
-- «наполняет»: одна строка на tenant, читается диалпланом в момент звонка.
-- greeting_file — путь без префикса sounds/ и без расширения,
-- например "tenant/acme/greeting".
CREATE TABLE tenant_inbound_config (
    tenant_id       VARCHAR(32)  NOT NULL,
    queue_name      VARCHAR(128) NOT NULL,
    greeting_file   VARCHAR(255) NOT NULL,
    timeout_seconds INT          NOT NULL DEFAULT 60,
    voicemail_exten VARCHAR(24)  DEFAULT NULL,
    recording       TINYINT(1)   NOT NULL DEFAULT 1,
    updated_at      DATETIME     NOT NULL DEFAULT CURRENT_TIMESTAMP
                                 ON UPDATE CURRENT_TIMESTAMP,
    PRIMARY KEY (tenant_id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

-- ----------------------------------------------------------- tenant_contacts
-- Справочник клиентов tenant-а (ТЗ п.9). Дедупликация по (tenant_id, phone).
--
-- Правка А: contact_type — ТЕГ в строке контакта, а не лид-сущность. Воронки,
-- стадий, сделок и «преобразования лида» здесь нет и не будет (ТЗ п.13).
--
-- source: ТЗ п.9.1 перечисляет (csv/manual/webhook_out), но приёмка п.14 требует
-- INSERT с source='auto' для авто-лида, а «webhook_out» в тексте больше не
-- встречается ни разу (входящий webhook вычеркнут п.13). Взят набор
-- csv/manual/auto: без 'auto' требование приёмки невыполнимо в принципе.
CREATE TABLE tenant_contacts (
    id         BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
    tenant_id  VARCHAR(32)     NOT NULL,
    phone      VARCHAR(24)     NOT NULL,
    name       VARCHAR(200)    NOT NULL,
    email      VARCHAR(200)    DEFAULT NULL,
    tags       VARCHAR(255)    DEFAULT NULL,
    contact_type ENUM('lead','contact','counterparty') NOT NULL DEFAULT 'contact',
    -- Разрыв 2: «маршрутизация на ответственного». Одна колонка и один Goto в
    -- диалплане, не задача и не воронка.
    owner_user_id BIGINT UNSIGNED DEFAULT NULL,
    source     ENUM('csv','manual','auto') NOT NULL DEFAULT 'manual',
    created_at DATETIME        NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at DATETIME        NOT NULL DEFAULT CURRENT_TIMESTAMP
                              ON UPDATE CURRENT_TIMESTAMP,
    PRIMARY KEY (id),
    UNIQUE KEY uq_tc_tenant_phone (tenant_id, phone),
    KEY idx_tc_tenant_id (tenant_id),
    -- Экран «Контакты» фильтрует по типу внутри компании; без этого индекса
    -- выгрузка 50 компаний x 10 000 контактов сканирует всё (ТЗ п.5.3).
    KEY idx_tc_tenant_type (tenant_id, contact_type),
    KEY idx_tc_owner (tenant_id, owner_user_id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

-- ------------------------------------------------------------- tenant_webhook
-- Исходящий webhook (Правка Г, ТЗ п.9.4): ОДИН на компанию, URL + четыре
-- галочки событий. Настрока живёт отдельно от tenants, чтобы не раздувать
-- таблицу, которую читает каждый звонок.
--
-- url = '' означает «отключено»: ни одного POST, не 404 в логах (ТЗ п.9.4).
-- Счётчики отправленных/упавших запросов — в heartbeat app_new_call, не здесь:
-- это состояние процесса, а не настройка клиента.
CREATE TABLE tenant_webhook (
    tenant_id   VARCHAR(32)  NOT NULL,
    url         VARCHAR(500) NOT NULL DEFAULT '',
    ev_start    TINYINT(1)   NOT NULL DEFAULT 1,   -- начало звонка
    ev_end      TINYINT(1)   NOT NULL DEFAULT 1,   -- конец звонка
    ev_missed   TINYINT(1)   NOT NULL DEFAULT 1,   -- пропущенный
    ev_lead     TINYINT(1)   NOT NULL DEFAULT 1,   -- новый лид
    created_at  DATETIME     NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at  DATETIME     NOT NULL DEFAULT CURRENT_TIMESTAMP
                             ON UPDATE CURRENT_TIMESTAMP,
    PRIMARY KEY (tenant_id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

-- ------------------------------------------------------- call_transcriptions
-- Текст транскрибации НЕ в calls (ТЗ п.8): 10-50 КБ на звонок.
CREATE TABLE call_transcriptions (
    call_id        BIGINT UNSIGNED NOT NULL,
    tenant_id      VARCHAR(32)     NOT NULL,
    text           MEDIUMTEXT      DEFAULT NULL,
    dialog         MEDIUMTEXT      DEFAULT NULL,
    summary        MEDIUMTEXT      DEFAULT NULL,
    summary_requested TINYINT(1)   NOT NULL DEFAULT 0,
    summary_status TINYINT         NOT NULL DEFAULT 0,   -- 0 ждёт, 1 готово, -1 ошибка
    -- Счётчик неудач: без него звонок, на который LLM отвечает ошибкой,
    -- будет перебираться воркером бесконечно и вытеснит остальные.
    attempts       TINYINT         NOT NULL DEFAULT 0,
    created_at     DATETIME        NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at     DATETIME        NOT NULL DEFAULT CURRENT_TIMESTAMP
                                   ON UPDATE CURRENT_TIMESTAMP,
    PRIMARY KEY (call_id),
    KEY idx_ct_tenant_id (tenant_id),
    KEY idx_ct_pending (summary_status, call_id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

-- ТЗ п.5.1/6.1: диалплан в realtime (таблица extensions, читается при звонке, reload не нужен).
-- Строки пишет signup (1 строка на компанию) и экран «Входящий звонок». Свежий том initdb без этой
-- таблицы роняет app_signup /register (1146) — потому здесь, а не только в миграции.
CREATE TABLE IF NOT EXISTS extensions (
    id            BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
    tenant_id     VARCHAR(32)     NOT NULL,
    context       VARCHAR(64)     NOT NULL,
    exten         VARCHAR(16)     NOT NULL,
    priority      SMALLINT        NOT NULL,
    app           VARCHAR(64)     NOT NULL,
    appdata       VARCHAR(255)    DEFAULT NULL,
    PRIMARY KEY (id),
    UNIQUE KEY uq_extensions_ctx_exten_prio (context, exten, priority),
    KEY idx_extensions_tenant (tenant_id),
    KEY idx_extensions_context (context)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

-- Задача 3 п.27: аудит-лог панели администратора площадки (применяется на свежем томе initdb). Контракт ТЗ: admin_email VARCHAR(120), action VARCHAR(40), created_at DATETIME.
CREATE TABLE IF NOT EXISTS admin_audit (
    id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
    admin_email VARCHAR(120) NOT NULL,
    action VARCHAR(40) NOT NULL,
    tenant_id VARCHAR(32),
    detail TEXT,
    created_at DATETIME DEFAULT CURRENT_TIMESTAMP,
    PRIMARY KEY (id),
    KEY idx_admin_audit_email (admin_email),
    KEY idx_admin_audit_created (created_at)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

-- Задача 3 п.27: общий журнал аудита (куда триггер дублирует записи панели).
CREATE TABLE IF NOT EXISTS audit_log (
    id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
    admin_id INT,
    email VARCHAR(120),
    action VARCHAR(40),
    detail TEXT,
    created_at DATETIME DEFAULT CURRENT_TIMESTAMP,
    PRIMARY KEY (id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

-- Задача 3 п.27: дублирование записи аудита панели в общий audit_log (матчит контракт ТЗ: admin_email VARCHAR(120), action VARCHAR(40), created_at DATETIME).
DELIMITER ;;
CREATE TRIGGER trg_admin_audit_to_audit_log AFTER INSERT ON admin_audit
FOR EACH ROW
BEGIN
    INSERT INTO audit_log (admin_id, email, action, detail, created_at)
    VALUES (NULL, NEW.admin_email, NEW.action, NEW.detail, NEW.created_at);
END;;
DELIMITER ;
