-- trunk_providers: описание провайдера (VARCHAR(255), NULL).
-- Идемпотентно: повторный накат не падает (ADD COLUMN IF NOT EXISTS, MariaDB 10.6+).
ALTER TABLE trunk_providers ADD COLUMN IF NOT EXISTS description VARCHAR(255) NULL;