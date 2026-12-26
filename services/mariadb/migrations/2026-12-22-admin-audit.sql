-- ТЗ задача 3: аудит-лог панели администратора площадки (п.27 приёмки).
-- Идеmpotent: CREATE TABLE IF NOT EXISTS + KEYs. initdb не трогаем (только
-- миграция, как extensions/call_categories.slug). Применяется на живом томе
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
