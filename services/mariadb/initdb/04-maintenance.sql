-- ============================================================================
-- 04-maintenance.sql — обслуживание партиций calls.
--
-- app_pm удалён, поэтому подписание таблицы вперёд живёт в самой БД
-- (хранимая процедура + событие), а не в утилите. Требует
-- event_scheduler=ON — включается командой сервиса mariadb в compose.yaml.
-- ============================================================================

SET NAMES utf8mb4;

DELIMITER $$

DROP PROCEDURE IF EXISTS scc_ensure_calls_partitions $$
CREATE PROCEDURE scc_ensure_calls_partitions(IN months_ahead INT)
BEGIN
    DECLARE v_boundary DATE;
    DECLARE v_target   DATE;
    DECLARE v_next     DATE;
    DECLARE v_name     VARCHAR(16);
    DECLARE v_sql      LONGTEXT;

    -- Граница последнего реального партиционирования (pmax не учитываем).
    -- Для RANGE COLUMNS MariaDB возвращает PARTITION_DESCRIPTION в кавычках.
    SELECT REPLACE(MAX(PARTITION_DESCRIPTION), '''', '')
      INTO v_boundary
      FROM information_schema.PARTITIONS
     WHERE TABLE_SCHEMA = DATABASE()
       AND TABLE_NAME = 'calls'
       AND PARTITION_NAME IS NOT NULL
       AND PARTITION_NAME <> 'pmax';

    IF v_boundary IS NULL OR v_boundary = '' THEN
        SET v_boundary = DATE_FORMAT(CURDATE(), '%Y-%m-01');
    END IF;

    SET v_target = DATE_ADD(DATE_FORMAT(CURDATE(), '%Y-%m-01'),
                            INTERVAL months_ahead MONTH);

    WHILE v_boundary < v_target DO
        SET v_next = DATE_ADD(v_boundary, INTERVAL 1 MONTH);
        SET v_name = CONCAT('p', DATE_FORMAT(v_boundary, '%Y%m'));
        SET v_sql = CONCAT(
            'ALTER TABLE calls REORGANIZE PARTITION pmax INTO (',
            'PARTITION ', v_name, ' VALUES LESS THAN (''', v_next, '''), ',
            'PARTITION pmax VALUES LESS THAN (MAXVALUE))');
        SET @scc_sql = v_sql;
        PREPARE stmt FROM @scc_sql;
        EXECUTE stmt;
        DEALLOCATE PREPARE stmt;
        SET v_boundary = v_next;
    END WHILE;
END $$

DELIMITER ;

-- Раз в неделю подводим на 3 месяца вперёд.
CREATE EVENT IF NOT EXISTS scc_calls_partitions
    ON SCHEDULE EVERY 1 WEEK
    STARTS CURRENT_TIMESTAMP
    ON COMPLETION PRESERVE
    ENABLE
    COMMENT 'Подписание calls вперёд (замена функциональности app_pm)'
DO
    CALL scc_ensure_calls_partitions(3);

-- Legacy-контексты текущей одиночной АТС, чтобы существующие звонки
-- не падали в DLQ сразу после включения изоляции.
INSERT INTO tenant_context_map (context, tenant_id)
VALUES ('internal', 'system'), ('from-pstn', 'system')
ON DUPLICATE KEY UPDATE tenant_id = VALUES(tenant_id);
