-- ============================================================================
-- Миграация под ТЗ v3.0 (Правки А, Е, Г): типы контактов, API-токен, webhook.
--
-- Чистый запуск этого НЕ требует: services/mariadb/initdb/02-saas.sql делает всё
-- то же самое при создании тома. Скрипт нужен ровно для одного случая — у вас
-- уже есть том с данными, и initdb для него не выполнится никогда.
--
--   docker exec -i scc-mariadb mariadb -uroot -p call_center \
--       < services/mariadb/migrations/2026-12-12-tz-v3-contacts-webhook-jwt.sql
--
-- Все изменения ADD-овые и идемпотентные: колонки и индексы проверяются через
-- information_schema перед ALTER, таблица создаётся IF NOT EXISTS. Повторный
-- прогон безопасен. Ни одного DROP, ни одной перестройки партиционированной
-- таблицы: calls здесь не трогается.
-- ============================================================================

SET NAMES utf8mb4;

-- 1. tenants: выпуск API-токена (Правка Е, ТЗ п.3/п.6.1) ------------------
-- Имя колонки — ПЕРВЫЙ токен p_def (p_def = "<col> <определение>"). Здесь была
-- ловушка: прошлая редакция брала второй токен и получала 'CHAR(64)'. Проверка
-- "колонки нет" срабатывала всегда, поэтому первый прогон проходил (ALTER и так
-- начинался с верного имени), а второй падал на Duplicate column — то есть
-- идемпотентность была только написана, но не работала.
DELIMITER $$
DROP PROCEDURE IF EXISTS scc_add_column $$
CREATE PROCEDURE scc_add_column(IN p_table VARCHAR(64), IN p_def LONGTEXT)
BEGIN
    DECLARE v_col VARCHAR(64);
    SET v_col = SUBSTRING_INDEX(TRIM(p_def), ' ', 1);
    IF NOT EXISTS (SELECT 1 FROM information_schema.COLUMNS
                    WHERE TABLE_SCHEMA = DATABASE()
                      AND TABLE_NAME = p_table
                      AND COLUMN_NAME = v_col) THEN
        SET @scc_sql = CONCAT('ALTER TABLE ', p_table, ' ADD COLUMN ', p_def);
        PREPARE st FROM @scc_sql; EXECUTE st; DEALLOCATE PREPARE st;
    END IF;
END $$

DROP PROCEDURE IF EXISTS scc_add_index $$
CREATE PROCEDURE scc_add_index(IN p_table VARCHAR(64), IN p_name VARCHAR(64),
                               IN p_cols VARCHAR(255))
BEGIN
    IF NOT EXISTS (SELECT 1 FROM information_schema.STATISTICS
                    WHERE TABLE_SCHEMA = DATABASE()
                      AND TABLE_NAME = p_table
                      AND INDEX_NAME = p_name) THEN
        SET @scc_sql = CONCAT('ALTER TABLE ', p_table,
                              ' ADD KEY ', p_name, ' (', p_cols, ')');
        PREPARE st FROM @scc_sql; EXECUTE st; DEALLOCATE PREPARE st;
    END IF;
END $$
DELIMITER ;

CALL scc_add_column('tenants', 'api_token_hash CHAR(64) DEFAULT NULL');
CALL scc_add_column('tenants', 'api_token_created_at DATETIME DEFAULT NULL');

-- 2. tenant_contacts: тип, ответственный, источник (Правка А, ТЗ п.9.1) ----
CALL scc_add_column('tenant_contacts',
    'contact_type ENUM(''lead'',''contact'',''counterparty'') NOT NULL DEFAULT ''contact''');
CALL scc_add_column('tenant_contacts',
    'owner_user_id BIGINT UNSIGNED DEFAULT NULL');
CALL scc_add_column('tenant_contacts',
    'source ENUM(''csv'',''manual'',''auto'') NOT NULL DEFAULT ''manual''');

-- Существующие строки — это загруженный ранее CSV, а не авто-лиды.
UPDATE tenant_contacts SET source = 'csv' WHERE source = 'manual';

CALL scc_add_index('tenant_contacts', 'idx_tc_tenant_type', 'tenant_id, contact_type');
CALL scc_add_index('tenant_contacts', 'idx_tc_owner', 'tenant_id, owner_user_id');

-- 3. Исходящий webhook (Правка Г, ТЗ п.9.4) --------------------------------
CREATE TABLE IF NOT EXISTS tenant_webhook (
    tenant_id   VARCHAR(32)  NOT NULL,
    url         VARCHAR(500) NOT NULL DEFAULT '',
    ev_start    TINYINT(1)   NOT NULL DEFAULT 1,
    ev_end      TINYINT(1)   NOT NULL DEFAULT 1,
    ev_missed   TINYINT(1)   NOT NULL DEFAULT 1,
    ev_lead     TINYINT(1)   NOT NULL DEFAULT 1,
    created_at  DATETIME     NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at  DATETIME     NOT NULL DEFAULT CURRENT_TIMESTAMP
                             ON UPDATE CURRENT_TIMESTAMP,
    PRIMARY KEY (tenant_id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

DROP PROCEDURE IF EXISTS scc_add_column;
DROP PROCEDURE IF EXISTS scc_add_index;

-- 4. Проверка результата ----------------------------------------------------
SELECT TABLE_NAME, COLUMN_NAME, COLUMN_TYPE
  FROM information_schema.COLUMNS
 WHERE TABLE_SCHEMA = DATABASE()
   AND ((TABLE_NAME = 'tenants'          AND COLUMN_NAME LIKE 'api_token%')
     OR (TABLE_NAME = 'tenant_contacts'  AND COLUMN_NAME IN
         ('contact_type', 'owner_user_id', 'source')))
 ORDER BY TABLE_NAME, COLUMN_NAME;

SELECT COUNT(*) AS tenant_webhook_exists FROM information_schema.TABLES
 WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME = 'tenant_webhook';
