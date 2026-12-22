-- ============================================================================
-- ps_contacts приведена к схеме, которую пишет Asterisk 22.
--
-- Причина не в гигиене: в initdb таблица была описана по старой схеме
-- (contact/expiration/tags), а registrar этой сборки исполняет
--   INSERT INTO ps_contacts (id, via_addr, qualify_timeout, qualify_2xx_only,
--     call_id, reg_server, prune_on_boot, path, endpoint, via_port,
--     authenticate_qualify, uri, qualify_frequency, user_agent,
--     expiration_time, outbound_proxy) VALUES (...)
-- из этих 16 колонок в таблице не было ДЕВЯТИ. res_config_odbc отвечал
-- «SQL Prepare failed!», а res_pjsip_registrar — «Unable to bind contact ...
-- to AOR ...» (оба сообщения видны в messages.log на живом стенде).
--
-- Следствие: REGISTER проходил авторизацию и получал 200 OK, но контакт не
-- связывался ни у одного клиента. Веб-телефон и софтфон были нерабочими не из-за
-- сертификата и не из-за ICE — endpoint был недостижим, потому что его адрес
-- некуда было положить. Проверка «страница /webphone отвечает 200» этого видеть
-- не могла в принципе.
--
--   docker exec -i scc-mariadb mariadb -uroot -p call_center \
--       < services/mariadb/migrations/2026-12-18-ps-contacts-columns.sql
--
-- Только ADD, идемпотентно через information_schema, ни одного DROP: старые
-- колонки (contact, expiration, tags) остаются — sorcery читает SELECT * и
-- лишние поля просто игнорирует.
-- ============================================================================

SET NAMES utf8mb4;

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

-- MODIFY идемпотентен иначе, чем ADD: колонка уже есть всегда, поэтому сверяется
-- её тип. Без этого повторный прогон падал бы на «Duplicate», а с «выполнять
-- всегда» — перестраивал бы таблицу на каждом запуске.
DROP PROCEDURE IF EXISTS scc_modify_column $$
CREATE PROCEDURE scc_modify_column(IN p_table VARCHAR(64), IN p_def LONGTEXT)
BEGIN
    DECLARE v_col VARCHAR(64);
    DECLARE v_type VARCHAR(64);
    SET v_col = SUBSTRING_INDEX(TRIM(p_def), ' ', 1);
    SET v_type = TRIM(SUBSTRING(TRIM(p_def), LENGTH(v_col) + 1));
    IF EXISTS (SELECT 1 FROM information_schema.COLUMNS
               WHERE TABLE_SCHEMA = DATABASE()
                 AND TABLE_NAME = p_table
                 AND COLUMN_NAME = v_col
                 AND COLUMN_TYPE <> LOWER(SUBSTRING_INDEX(v_type, ' ', 1))) THEN
        SET @scc_sql = CONCAT('ALTER TABLE ', p_table,
                              ' MODIFY COLUMN ', p_def);
        PREPARE st FROM @scc_sql; EXECUTE st; DEALLOCATE PREPARE st;
    END IF;
END $$

-- Таблица обязана существовать: её создаёт initdb/01. Если том старый и её нет,
-- молча добавлять колонки нельзя — CREATE делает ровно ту же схему, что initdb.
CREATE TABLE IF NOT EXISTS ps_contacts (
    id                VARCHAR(40)  NOT NULL,
    contact           VARCHAR(256) DEFAULT NULL,
    uri               VARCHAR(256) DEFAULT NULL,
    expiration        BIGINT       DEFAULT NULL,
    qualify_frequency INT          DEFAULT NULL,
    qualify_timeout   DOUBLE       DEFAULT NULL,
    roundtrip_usec    DOUBLE       DEFAULT NULL,
    user_agent        VARCHAR(256) DEFAULT NULL,
    via_addr          VARCHAR(60)  DEFAULT NULL,
    via_port          INT          DEFAULT NULL,
    tags              VARCHAR(80)  DEFAULT NULL,
    PRIMARY KEY (id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

-- Колонки этого Asterisk (порядок — как в INSERT из messages.log)
CALL scc_add_column('ps_contacts', 'expiration_time     BIGINT       DEFAULT NULL');
CALL scc_add_column('ps_contacts', 'endpoint            VARCHAR(256) DEFAULT NULL');
CALL scc_add_column('ps_contacts', 'call_id             VARCHAR(256) DEFAULT NULL');
CALL scc_add_column('ps_contacts', 'reg_server          VARCHAR(256) DEFAULT NULL');
CALL scc_add_column('ps_contacts', 'outbound_proxy      VARCHAR(256) DEFAULT NULL');
CALL scc_add_column('ps_contacts', 'path                VARCHAR(256) DEFAULT NULL');

-- Флаги — VARCHAR, не TINYINT: sorcery передаёт их словами, и на TINYINT
-- MariaDB отвечает «22007 Incorrect integer value: 'false' for column
-- qualify_2xx_only» (проверено на живом стенде).
CALL scc_add_column('ps_contacts', 'prune_on_boot        VARCHAR(10) DEFAULT NULL');
CALL scc_add_column('ps_contacts', 'authenticate_qualify VARCHAR(10) DEFAULT NULL');
CALL scc_add_column('ps_contacts', 'qualify_2xx_only     VARCHAR(10) DEFAULT NULL');

-- id = 40 символов мало: sorcery пишет составной ключ вида
-- «<aor>^3B@<hash>» (45+ символов), и на VARCHAR(40) регистрация падала с
-- «22001 Data too long for column 'id'» — то есть контакт не связывался даже
-- после появления всех остальных колонок.
CALL scc_modify_column('ps_contacts', 'id VARCHAR(256) NOT NULL');

-- Чистка протухших контактов идёт как
--   SELECT * FROM ps_contacts WHERE expiration_time <= ?
-- без индекса это полный обход на каждом таймере.
CALL scc_add_index('ps_contacts', 'idx_ps_contacts_expiration', 'expiration_time');

DROP PROCEDURE IF EXISTS scc_add_column;
DROP PROCEDURE IF EXISTS scc_add_index;
DROP PROCEDURE IF EXISTS scc_modify_column;
