-- ТЗ задача 3: аудит-лог панели администратора площадки (п.27 приёмки).
-- Idempotent: CREATE TABLE IF NOT EXISTS + KEYs + ALTER существующей живой
-- таблицы к контракту ТЗ (120/40/DATETIME) + DROP TRIGGER перед CREATE.
-- initdb не трогаем (только миграция, как extensions/call_categories.slug).
-- Применяется на живом томе:
-- docker exec -i scc-mariadb mariadb ... < services/mariadb/migrations/...
CREATE TABLE IF NOT EXISTS admin_audit (
    id          BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
    admin_email VARCHAR(120)    NOT NULL,
    action      VARCHAR(40)     NOT NULL,
    tenant_id   VARCHAR(32)     DEFAULT NULL,
    detail      TEXT            DEFAULT NULL,
    created_at  DATETIME        DEFAULT CURRENT_TIMESTAMP,
    PRIMARY KEY (id),
    KEY idx_admin_audit_email (admin_email),
    KEY idx_admin_audit_created (created_at)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

-- Выравнивание существующей живой таблицы (старой initdb-схемы 255/64/TIMESTAMP,
-- id INT) к контракту ТЗ. MODIFY на уже-правильном типе — no-op, повторный накат безопасен.
ALTER TABLE admin_audit MODIFY COLUMN id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
    MODIFY COLUMN admin_email VARCHAR(120) NOT NULL,
    MODIFY COLUMN action VARCHAR(40) NOT NULL,
    MODIFY COLUMN created_at DATETIME DEFAULT CURRENT_TIMESTAMP;
ALTER TABLE admin_audit ADD KEY IF NOT EXISTS idx_admin_audit_email (admin_email),
    ADD KEY IF NOT EXISTS idx_admin_audit_created (created_at);

-- Задача 3 п.27: общий журнал аудита (куда триггер дублирует записи панели).
CREATE TABLE IF NOT EXISTS audit_log (
    id          BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
    admin_id    INT,
    email       VARCHAR(120),
    action      VARCHAR(40),
    detail      TEXT,
    created_at  DATETIME DEFAULT CURRENT_TIMESTAMP,
    PRIMARY KEY (id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

-- Задача 3 п.27: дублирование записи аудита панели в общий audit_log (контракт ТЗ: admin_email VARCHAR(120), action VARCHAR(40), created_at DATETIME).
DROP TRIGGER IF EXISTS trg_admin_audit_to_audit_log;;
DELIMITER ;;
CREATE TRIGGER trg_admin_audit_to_audit_log AFTER INSERT ON admin_audit
FOR EACH ROW
BEGIN
    INSERT INTO audit_log (admin_id, email, action, detail, created_at)
    VALUES (NULL, NEW.admin_email, NEW.action, NEW.detail, NEW.created_at);
END;;
DELIMITER ;
