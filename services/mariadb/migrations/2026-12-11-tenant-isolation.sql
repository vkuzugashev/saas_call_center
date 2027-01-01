-- ============================================================================
-- Миграация существующей базы разработки под изоляцию (неделя 1).
--
-- Чистый запуск этого НЕ требует: services/mariadb/initdb/* делает всё то же
-- самое при создании тома. Скрипт нужен ровно для одного случая — у вас уже
-- есть var/mariadb с данными, и initdb для него не выполнится никогда
-- (Docker запускает initdb только на пустом каталоге данных).
--
-- Порядок: резервная копия -> миграция -> проверка -> только потом апать образы.
--
--   docker compose -f services/compose.yaml up -d mariadb
--   docker exec -i scc-mariadb mariadb -uroot -p call_center \
--       < services/mariadb/migrations/2026-12-11-tenant-isolation.sql
--
-- ВАЖНО про партиционирование: ALTER TABLE ... PARTITION BY на непустой
-- таблице перестраивает таблицу целиком. На проде это делается окном
-- обслуживания, а не «когда заметили».
-- ============================================================================

SET NAMES utf8mb4;

-- 1. Компании и всё, что на них ссылается -------------------------------
CREATE TABLE IF NOT EXISTS tenants (
    id                 VARCHAR(32)  NOT NULL,
    name               VARCHAR(200) NOT NULL,
    plan               ENUM('free','pro','premium') NOT NULL DEFAULT 'free',
    status             ENUM('trial','active','suspended') NOT NULL DEFAULT 'trial',
    max_extensions     INT          NOT NULL DEFAULT 5,
    max_trunks         INT          NOT NULL DEFAULT 1,
    monthly_call_limit INT          NOT NULL DEFAULT 100,
    email              VARCHAR(200) DEFAULT NULL,
    created_at         DATETIME     NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at         DATETIME     NOT NULL DEFAULT CURRENT_TIMESTAMP
                                     ON UPDATE CURRENT_TIMESTAMP,
    PRIMARY KEY (id),
    KEY idx_tenants_status (status)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

CREATE TABLE IF NOT EXISTS tenant_context_map (
    context   VARCHAR(80) NOT NULL,
    tenant_id VARCHAR(32) NOT NULL,
    PRIMARY KEY (context),
    KEY idx_tcm_tenant_id (tenant_id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

CREATE TABLE IF NOT EXISTS tenant_did_map (
    did VARCHAR(24) NOT NULL,
    tenant_id VARCHAR(32) NOT NULL,
    trunk_endpoint VARCHAR(80) DEFAULT NULL,
    created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
    PRIMARY KEY (did),
    KEY idx_tdm_tenant_id (tenant_id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

CREATE TABLE IF NOT EXISTS tenant_extensions (
    tenant_id VARCHAR(32) NOT NULL,
    exten VARCHAR(5) NOT NULL,
    endpoint_id VARCHAR(80) NOT NULL,
    username VARCHAR(80) NOT NULL,
    password VARCHAR(16) NOT NULL,
    callerid VARCHAR(80) NOT NULL,
    fio VARCHAR(200) NOT NULL DEFAULT '',
    department VARCHAR(100) NOT NULL DEFAULT '',
    webrtc_enabled TINYINT(1) NOT NULL DEFAULT 1,
    is_trunk TINYINT(1) NOT NULL DEFAULT 0,
    user_id INT NULL,
    created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP
                           ON UPDATE CURRENT_TIMESTAMP,
    PRIMARY KEY (tenant_id, exten),
    UNIQUE KEY uq_te_endpoint_id (endpoint_id),
    KEY idx_te_tenant_id (tenant_id),
    KEY idx_te_department (tenant_id, department),
    KEY idx_te_user_id (user_id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

CREATE TABLE IF NOT EXISTS tenant_inbound_config (
    tenant_id VARCHAR(32) NOT NULL,
    queue_name VARCHAR(128) NOT NULL,
    greeting_file VARCHAR(255) NOT NULL,
    timeout_seconds INT NOT NULL DEFAULT 60,
    voicemail_exten VARCHAR(24) DEFAULT NULL,
    recording TINYINT(1) NOT NULL DEFAULT 1,
    updated_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP
                           ON UPDATE CURRENT_TIMESTAMP,
    PRIMARY KEY (tenant_id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

CREATE TABLE IF NOT EXISTS tenant_contacts (
    id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
    tenant_id VARCHAR(32) NOT NULL,
    phone VARCHAR(24) NOT NULL,
    name VARCHAR(200) NOT NULL,
    email VARCHAR(200) DEFAULT NULL,
    tags VARCHAR(255) DEFAULT NULL,
    created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP
                          ON UPDATE CURRENT_TIMESTAMP,
    PRIMARY KEY (id),
    UNIQUE KEY uq_tc_tenant_phone (tenant_id, phone),
    KEY idx_tc_tenant_id (tenant_id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

CREATE TABLE IF NOT EXISTS call_transcriptions (
    call_id BIGINT UNSIGNED NOT NULL,
    tenant_id VARCHAR(32) NOT NULL,
    text MEDIUMTEXT DEFAULT NULL,
    dialog MEDIUMTEXT DEFAULT NULL,
    summary MEDIUMTEXT DEFAULT NULL,
    summary_requested TINYINT(1) NOT NULL DEFAULT 0,
    summary_status TINYINT NOT NULL DEFAULT 0,
    attempts TINYINT NOT NULL DEFAULT 0,
    created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP
                               ON UPDATE CURRENT_TIMESTAMP,
    PRIMARY KEY (call_id),
    KEY idx_ct_tenant_id (tenant_id),
    KEY idx_ct_pending (summary_status, call_id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

CREATE TABLE IF NOT EXISTS calls_dlq (
    id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
    reason VARCHAR(255) NOT NULL,
    body MEDIUMTEXT NOT NULL,
    created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
    PRIMARY KEY (id),
    KEY idx_dlq_created (created_at)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

-- 2. Перенос существующих контактов в tenant-таблицу ---------------------
-- Легаси-таблица contacts создавалась до разделения по компаниям и в текущей
-- схеме её нет (initdb её не создаёт вовсе). Без проверки существования
-- запрос падал с ERROR 1146 на ЧИСТОЙ базе и обрывал миграцию на середине —
-- то есть установка нового стека не доходила до users/calls.
SET @s = IF(EXISTS(SELECT 1 FROM information_schema.TABLES
                   WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME = 'contacts'),
            'INSERT INTO tenant_contacts (tenant_id, phone, name, created_at, updated_at)
             SELECT ''system'', c.phone, MIN(c.name), NOW(), NOW()
             FROM contacts c
             WHERE c.phone IS NOT NULL AND c.phone <> ''''
             GROUP BY c.phone
             ON DUPLICATE KEY UPDATE name = VALUES(name)',
            'SELECT ''contacts нет — перенос не требуется''');
PREPARE st FROM @s; EXECUTE st; DEALLOCATE PREPARE st;

-- 3. users.tenant_id -----------------------------------------------------
SET @s = IF((SELECT COUNT(*) FROM information_schema.COLUMNS
             WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME = 'users'
               AND COLUMN_NAME = 'tenant_id') = 0,
            'ALTER TABLE users ADD COLUMN tenant_id VARCHAR(32) NULL, ADD KEY idx_users_tenant (tenant_id)',
            'SELECT ''users.tenant_id уже есть''');
PREPARE st FROM @s; EXECUTE st; DEALLOCATE PREPARE st;

UPDATE users SET tenant_id = 'system' WHERE tenant_id IS NULL;

-- 3a. users.is_admin -------------------------------------------------------
-- Роль отдельным полем: проверка username == 'admin' в меню выключала
-- «Конфигурацию» для администратора компании, у которого логином стал email
-- из app_signup.
SET @s = IF((SELECT COUNT(*) FROM information_schema.COLUMNS
             WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME = 'users'
               AND COLUMN_NAME = 'is_admin') = 0,
            'ALTER TABLE users ADD COLUMN is_admin TINYINT(1) NOT NULL DEFAULT 0',
            'SELECT ''users.is_admin уже есть''');
PREPARE st FROM @s; EXECUTE st; DEALLOCATE PREPARE st;

-- Существующие пользователи legacy-базы — администраторы единственной АТС.
UPDATE users SET is_admin = 1 WHERE tenant_id = 'system';

-- 3b. tenant_extensions.provider_id + справочник провайдеров ---------------
SET @s = IF((SELECT COUNT(*) FROM information_schema.COLUMNS
             WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME = 'tenant_extensions'
               AND COLUMN_NAME = 'provider_id') = 0,
            'ALTER TABLE tenant_extensions ADD COLUMN provider_id INT NULL',
            'SELECT ''tenant_extensions.provider_id уже есть''');
PREPARE st FROM @s; EXECUTE st; DEALLOCATE PREPARE st;

CREATE TABLE IF NOT EXISTS trunk_providers (
    id         INT          NOT NULL AUTO_INCREMENT,
    name       VARCHAR(100) NOT NULL,
    host       VARCHAR(200) NOT NULL,
    port       INT          NOT NULL DEFAULT 5060,
    scheme     VARCHAR(10)  NOT NULL DEFAULT 'sip',
    allow      VARCHAR(100) NOT NULL DEFAULT 'alaw,ulaw',
    active     TINYINT(1)   NOT NULL DEFAULT 1,
    created_at DATETIME     NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at DATETIME     NOT NULL DEFAULT CURRENT_TIMESTAMP
                           ON UPDATE CURRENT_TIMESTAMP,
    PRIMARY KEY (id),
    UNIQUE KEY uq_tp_name (name)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

INSERT INTO trunk_providers (name, host, port, scheme, allow)
VALUES ('Mango Office', 'sip.mango-office.ru', 5060, 'sip', 'alaw,ulaw'),
       ('SIP Club', 'sip.sipclub.ru', 5060, 'sip', 'alaw,ulaw,g729'),
       ('Local test trunk', 'asterisk', 5060, 'sip', 'alaw,ulaw,opus')
ON DUPLICATE KEY UPDATE host = VALUES(host);

-- 4. calls: tenant_id ----------------------------------------------------
SET @s = IF((SELECT COUNT(*) FROM information_schema.COLUMNS
             WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME = 'calls'
               AND COLUMN_NAME = 'tenant_id') = 0,
            'ALTER TABLE calls ADD COLUMN tenant_id VARCHAR(32) NOT NULL DEFAULT ''system''',
            'SELECT ''calls.tenant_id уже есть''');
PREPARE st FROM @s; EXECUTE st; DEALLOCATE PREPARE st;

UPDATE calls SET tenant_id = 'system' WHERE tenant_id IS NULL OR tenant_id = '';

-- Текст транскрибации переезжает из calls в call_transcriptions.
-- Колонки calls.transcription / calls.dialog живут только в СТАРОЙ схеме:
-- в 03-calls.sql их нет (текст переехал в call_transcriptions сразу). На чистой
-- базе без проверки ERROR 1054 обрывал миграцию до партиционирования, то есть
-- calls оставалась непартиционированной и PK не перестраивался.
SET @s = IF((SELECT COUNT(*) FROM information_schema.COLUMNS
             WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME = 'calls'
               AND COLUMN_NAME IN ('transcription', 'dialog')) = 2,
            'INSERT INTO call_transcriptions (call_id, tenant_id, text, dialog, created_at)
             SELECT c.id, c.tenant_id, c.transcription, c.dialog, NOW()
             FROM calls c
             WHERE c.transcription_id IS NOT NULL
                OR (c.transcription IS NOT NULL AND c.transcription <> '''')
             ON DUPLICATE KEY UPDATE text = VALUES(text), dialog = VALUES(dialog)',
            'SELECT ''transcription/dialog в calls нет — перенос не требуется''');
PREPARE st FROM @s; EXECUTE st; DEALLOCATE PREPARE st;

-- calls.call_start обязан быть NOT NULL: это колонка партиционирования.
UPDATE calls SET call_start = CURRENT_TIMESTAMP WHERE call_start IS NULL;

-- Первичный ключ -> (id, call_start). Без этого PARTITION BY падает с
-- "A UNIQUE INDEX must include all columns in the table's partitioning
-- function" — именно на этом спотыкается миграция, сделанная задним числом.
SET @s = IF((SELECT COUNT(*) FROM information_schema.STATISTICS
             WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME = 'calls'
               AND INDEX_NAME = 'PRIMARY' AND COLUMN_NAME = 'call_start') = 0,
            'ALTER TABLE calls DROP PRIMARY KEY, ADD PRIMARY KEY (id, call_start)',
            'SELECT ''PK уже составной''');
PREPARE st FROM @s; EXECUTE st; DEALLOCATE PREPARE st;

-- Само партиционирование. На большой таблице перестраивает её целиком —
-- на проде это окно обслуживания, а не «когда заметили».
SET @boundary = DATE_ADD(DATE_FORMAT(CURDATE(), '%Y-%m-01'), INTERVAL 1 MONTH);
SET @s = IF((SELECT PARTITION_METHOD FROM information_schema.PARTITIONS
             WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME = 'calls'
             LIMIT 1) IS NULL,
            CONCAT('ALTER TABLE calls PARTITION BY RANGE COLUMNS (call_start) (',
                   'PARTITION p_init VALUES LESS THAN (''', @boundary, '''),',
                   'PARTITION pmax VALUES LESS THAN (MAXVALUE))'),
            'SELECT ''calls уже партиционирована''');
PREPARE st FROM @s; EXECUTE st; DEALLOCATE PREPARE st;

SET @s = IF((SELECT COUNT(*) FROM information_schema.STATISTICS
             WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME = 'calls'
               AND INDEX_NAME = 'idx_calls_tenant_start') = 0,
            'ALTER TABLE calls ADD KEY idx_calls_tenant_start (tenant_id, call_start)',
            'SELECT ''индекс уже есть''');
PREPARE st FROM @s; EXECUTE st; DEALLOCATE PREPARE st;

-- Старые колонки текста удаляем ОТДЕЛЬНЫМ шагом, убедившись, что перенос
-- отработал и воркеры переварены на новую схему. DROP необратим.
-- ALTER TABLE calls DROP COLUMN transcription, DROP COLUMN dialog;


-- 5. Событие обслуживания партиций --------------------------------------
-- Требуется event_scheduler=ON; в compose.yaml это задано командой сервиса
-- mariadb. Если ставить стек старым compose-файлом — события не пойдут, и
-- партиции кончатся через месяц.
DELIMITER $$
CREATE PROCEDURE IF NOT EXISTS scc_ensure_calls_partitions(IN months_ahead INT)
BEGIN
    DECLARE v_boundary DATE;
    DECLARE v_target   DATE;
    DECLARE v_next     DATE;
    DECLARE v_name     VARCHAR(16);
    DECLARE v_sql      LONGTEXT;

    SELECT REPLACE(MAX(PARTITION_DESCRIPTION), '''', '') INTO v_boundary
      FROM information_schema.PARTITIONS
     WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME = 'calls'
       AND PARTITION_NAME IS NOT NULL AND PARTITION_NAME <> 'pmax';

    IF v_boundary IS NULL OR v_boundary = '' THEN
        SET v_boundary = DATE_FORMAT(CURDATE(), '%Y-%m-01');
    END IF;
    SET v_target = DATE_ADD(DATE_FORMAT(CURDATE(), '%Y-%m-01'),
                            INTERVAL months_ahead MONTH);

    WHILE v_boundary < v_target DO
        SET v_next = DATE_ADD(v_boundary, INTERVAL 1 MONTH);
        SET v_name = CONCAT('p', DATE_FORMAT(v_boundary, '%Y%m'));
        SET v_sql = CONCAT('ALTER TABLE calls REORGANIZE PARTITION pmax INTO (',
                           'PARTITION ', v_name, ' VALUES LESS THAN (''', v_next, '''), ',
                           'PARTITION pmax VALUES LESS THAN (MAXVALUE))');
        SET @scc_sql = v_sql;
        PREPARE stmt FROM @scc_sql; EXECUTE stmt; DEALLOCATE PREPARE stmt;
        SET v_boundary = v_next;
    END WHILE;
END $$
DELIMITER ;

CREATE EVENT IF NOT EXISTS scc_calls_partitions
    ON SCHEDULE EVERY 1 WEEK ON COMPLETION PRESERVE ENABLE
DO CALL scc_ensure_calls_partitions(3);

-- 6. Legacy-контексты и системная компания -------------------------------
INSERT INTO tenants (id, name, plan, status)
VALUES ('system', 'Системная (миграция)', 'pro', 'active')
ON DUPLICATE KEY UPDATE name = VALUES(name);

INSERT INTO tenant_context_map (context, tenant_id)
VALUES ('internal', 'system'), ('from-pstn', 'system')
ON DUPLICATE KEY UPDATE tenant_id = VALUES(tenant_id);

-- 7. Проверка после миграции (запустить руками, вывод сверить) ----------
-- SELECT PARTITION_METHOD, COUNT(*) FROM information_schema.PARTITIONS
--   WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME = 'calls'
--   GROUP BY PARTITION_METHOD;
-- SELECT COUNT(*) FROM calls WHERE tenant_id IS NULL OR tenant_id = '';   -- должно быть 0
-- SELECT COUNT(*) FROM calls_dlq;                                         -- после первых звонков
-- SHOW VARIABLES LIKE 'event_scheduler';                                  -- должно быть ON
